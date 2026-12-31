import json
import asyncio
import time
import struct
from core.providers.tts.dto.dto import SentenceType
from core.utils import textUtils

# careconnect: direct chat-history persistence (bypasses the upstream
# enqueue/worker chain which has multiple gating conditions tied to
# manager-api integration we don't have).
from config.careconnect_db import report as _careconnect_report

TAG = __name__


def _careconnect_persist(conn, chat_type: int, text: str) -> None:
    """Fire-and-forget chat row write. Failure is logged not raised."""
    if not text or not text.strip():
        return
    try:
        _careconnect_report(
            mac_address=getattr(conn, "device_id", "") or "",
            session_id=getattr(conn, "session_id", "") or "",
            chat_type=chat_type,
            content=text.strip(),
        )
    except Exception as e:  # pragma: no cover — best-effort
        try:
            conn.logger.bind(tag=TAG).debug(f"careconnect persist failed: {e}")
        except Exception:
            pass


async def sendAudioMessage(conn, sentenceType, audios, text, speech_generation=None):
    from core.handle.portal_speech_turn import (
        claim_owned_transmission,
        mark_owned_transmission_completed,
        tts_message_owns,
    )

    if not claim_owned_transmission(conn, speech_generation):
        return

    from core.handle.delivery_ack import delivery_ack_negotiated, open_speech_delivery

    # Reminder, internal, and wakeup speech can start without tts start.
    # Negotiated ACK still needs a registered delivery before sentence audio.
    if delivery_ack_negotiated(conn) and open_speech_delivery(conn) is None:
        await send_tts_message(conn, "start")

    # 发送句子开始消息
    conn.logger.bind(tag=TAG).info(f"发送音频消息: {sentenceType}, {text}")

    pre_buffer = False
    if conn.tts.tts_audio_first_sentence:
        conn.logger.bind(tag=TAG).info(f"发送第一段语音: {text}")
        conn.tts.tts_audio_first_sentence = False
        pre_buffer = True

    tx_delivery_id = None
    if delivery_ack_negotiated(conn):
        from core.handle.delivery_ack import unfinished_speech_delivery

        unfinished = unfinished_speech_delivery(conn)
        if unfinished is not None:
            tx_delivery_id = unfinished.get("speech_delivery_id")

    sentence_start = await send_tts_message(
        conn, "sentence_start", text, speech_delivery_id=tx_delivery_id
    )
    tx_text_id = None
    if isinstance(sentence_start, dict):
        tx_delivery_id = sentence_start.get("speech_delivery_id") or tx_delivery_id
        tx_text_id = sentence_start.get("text_message_id")

    await sendAudio(conn, audios, pre_buffer, speech_delivery_id=tx_delivery_id)

    await send_tts_message(
        conn,
        "sentence_end",
        text,
        speech_delivery_id=tx_delivery_id,
        text_message_id=tx_text_id,
    )

    if delivery_ack_negotiated(conn) and tx_delivery_id:
        from core.handle.delivery_ack import schedule_superseded_delivery_timeout

        schedule_superseded_delivery_timeout(conn, str(tx_delivery_id))

    # careconnect: assistant-turn persistence is now owned by the upstream
    # report queue worker exclusively (Bug 1 fix). Calling _careconnect_persist
    # here AND letting the worker fire produced duplicate rows + duplicate WS
    # notifies. See feedback_xiaozhi_mqtt_gateway.md.
    # _careconnect_persist(conn, 2, text)  # disabled — queue worker handles it

    # 发送结束消息（如果是最后一个文本）
    if conn.llm_finish_task and sentenceType == SentenceType.LAST:
        if not tts_message_owns(conn, speech_generation):
            return
        await send_tts_message(conn, "stop", None)
        conn.client_is_speaking = False
        mark_owned_transmission_completed(conn, speech_generation)
        if conn.close_after_chat:
            await conn.close()


# 播放音频
def _frame_audio_for_conn(conn, opus_packet, timestamp_ms):
    """careconnect: when the connection is the xiaozhi-mqtt-gateway, wrap each
    opus frame in the 16-byte header the gateway expects (timestamp@8,
    opus_len@12, opus@16; big-endian). Sending raw opus to the gateway garbles
    audio on the real device. Direct WS clients (emulator) get raw opus."""
    if getattr(conn, "conn_from_mqtt_gateway", False):
        header = bytearray(16)
        struct.pack_into(">I", header, 8, int(timestamp_ms) & 0xFFFFFFFF)
        struct.pack_into(">I", header, 12, len(opus_packet))
        return bytes(header) + opus_packet
    return opus_packet


async def sendAudio(conn, audios, pre_buffer=True, speech_delivery_id=None):
    if audios is None or len(audios) == 0:
        return
    # 流控参数优化
    frame_duration = 60  # 帧时长（毫秒），匹配 Opus 编码
    start_time = time.perf_counter()
    play_position = 0

    # 仅当第一句话时执行预缓冲
    if pre_buffer:
        pre_buffer_frames = min(3, len(audios))
        for i in range(pre_buffer_frames):
            await conn.websocket.send(
                _frame_audio_for_conn(conn, audios[i], i * frame_duration)
            )
            from core.handle.delivery_ack import note_audio_frame_sent

            note_audio_frame_sent(conn, speech_delivery_id)
        remaining_audios = audios[pre_buffer_frames:]
    else:
        remaining_audios = audios

    # 播放剩余音频帧
    for opus_packet in remaining_audios:
        if conn.client_abort:
            break

        # 重置没有声音的状态
        conn.last_activity_time = time.time() * 1000

        # 计算预期发送时间
        expected_time = start_time + (play_position / 1000)
        current_time = time.perf_counter()
        delay = expected_time - current_time
        if delay > 0:
            await asyncio.sleep(delay)

        await conn.websocket.send(
            _frame_audio_for_conn(conn, opus_packet, play_position)
        )
        from core.handle.delivery_ack import note_audio_frame_sent

        note_audio_frame_sent(conn, speech_delivery_id)

        play_position += frame_duration


async def send_tts_message(
    conn,
    state,
    text=None,
    stream_end_reason=None,
    speech_delivery_id=None,
    text_message_id=None,
):
    """发送 TTS 状态消息"""
    from core.handle.delivery_ack import attach_tts_fields, delivery_ack_negotiated

    checked_text = textUtils.check_emoji(text) if text is not None else None
    message = {"type": "tts", "state": state, "session_id": conn.session_id}
    if checked_text is not None:
        message["text"] = checked_text
    # TTS播放结束. Notify audio is transmitted before stop, so negotiated
    # frame counts include those frames and stop fields are attached after.
    if state == "stop":
        # 播放提示音
        tts_notify = conn.config.get("enable_stop_tts_notify", False)
        if tts_notify:
            stop_tts_notify_voice = conn.config.get(
                "stop_tts_notify_voice", "config/assets/tts_notify.mp3"
            )
            audios, _ = conn.tts.audio_to_opus_data(stop_tts_notify_voice)
            previous_count = getattr(conn, "cc_count_delivery_frames", True)
            if not delivery_ack_negotiated(conn):
                conn.cc_count_delivery_frames = False
            notify_delivery_id = None
            if delivery_ack_negotiated(conn):
                from core.handle.delivery_ack import unfinished_speech_delivery

                unfinished = unfinished_speech_delivery(conn)
                if unfinished is not None:
                    notify_delivery_id = unfinished.get("speech_delivery_id")
            try:
                await sendAudio(conn, audios, speech_delivery_id=notify_delivery_id)
            finally:
                conn.cc_count_delivery_frames = previous_count
        # 清除服务端讲话状态
        conn.clearSpeakStatus()

    if delivery_ack_negotiated(conn):
        attach_tts_fields(
            conn,
            message,
            state,
            text=checked_text,
            stream_end_reason=stream_end_reason,
            speech_delivery_id=speech_delivery_id,
            text_message_id=text_message_id,
        )

    # 发送消息到客户端
    await conn.websocket.send(json.dumps(message))
    return message


async def send_stt_message(conn, text):
    end_prompt_str = conn.config.get("end_prompt", {}).get("prompt")
    if end_prompt_str and end_prompt_str == text:
        await send_tts_message(conn, "start")
        return

    """发送 STT 状态消息"""
    
    # 解析JSON格式，提取实际的用户说话内容
    display_text = text
    try:
        # 尝试解析JSON格式
        if text.strip().startswith('{') and text.strip().endswith('}'):
            parsed_data = json.loads(text)
            if isinstance(parsed_data, dict) and "content" in parsed_data:
                # 如果是包含说话人信息的JSON格式，只显示content部分
                display_text = parsed_data["content"]
                # 保存说话人信息到conn对象
                if "speaker" in parsed_data:
                    conn.current_speaker = parsed_data["speaker"]
    except (json.JSONDecodeError, TypeError):
        # 如果不是JSON格式，直接使用原始文本
        display_text = text
    stt_text = textUtils.get_string_no_punctuation_or_emoji(display_text)
    stt_message = {"type": "stt", "text": stt_text, "session_id": conn.session_id}
    from core.handle.delivery_ack import attach_stt_fields

    attach_stt_fields(conn, stt_message, stt_text)
    await conn.websocket.send(json.dumps(stt_message))
    conn.client_is_speaking = True
    await send_tts_message(conn, "start")

    # careconnect: user-turn persistence is now owned by the upstream report
    # queue worker exclusively (Bug 1 fix). See sendAudioMessage above.
    # _careconnect_persist(conn, 1, stt_text or display_text)  # disabled
