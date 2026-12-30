from core.handle.sendAudioHandle import send_stt_message
from core.handle.intentHandler import handle_user_intent
from core.utils.output_counter import check_device_output_limit
from core.handle.abortHandle import handleAbortMessage
import threading
import time
import asyncio
import json
from core.handle.sendAudioHandle import SentenceType
from core.utils.util import audio_to_data

TAG = __name__


async def handleAudioMessage(conn, audio):
    # 当前片段是否有人说话
    have_voice = conn.vad.is_vad(conn, audio)
    # 如果设备刚刚被唤醒，短暂忽略VAD检测
    if have_voice and hasattr(conn, "just_woken_up") and conn.just_woken_up:
        have_voice = False
        # 设置一个短暂延迟后恢复VAD检测
        conn.asr_audio.clear()
        if not hasattr(conn, "vad_resume_task") or conn.vad_resume_task.done():
            conn.vad_resume_task = asyncio.create_task(resume_vad_detection(conn))
        return

    if have_voice:
        if conn.client_is_speaking:
            await handleAbortMessage(conn)
    # 设备长时间空闲检测，用于say goodbye
    await no_voice_close_connect(conn, have_voice)
    # 接收音频
    await conn.asr.receive_audio(conn, audio, have_voice)


async def resume_vad_detection(conn):
    # 等待2秒后恢复VAD检测
    await asyncio.sleep(1)
    conn.just_woken_up = False


async def startToChat(conn, text):
    # 检查输入是否是JSON格式（包含说话人信息）
    speaker_name = None
    actual_text = text
    
    try:
        # 尝试解析JSON格式的输入
        if text.strip().startswith('{') and text.strip().endswith('}'):
            data = json.loads(text)
            if 'speaker' in data and 'content' in data:
                speaker_name = data['speaker']
                actual_text = data['content']
                conn.logger.bind(tag=TAG).info(f"解析到说话人信息: {speaker_name}")
                
                # 直接使用JSON格式的文本，不解析
                actual_text = text
    except (json.JSONDecodeError, KeyError):
        # 如果解析失败，继续使用原始文本
        pass
    
    # 保存说话人信息到连接对象
    if speaker_name:
        conn.current_speaker = speaker_name
    else:
        conn.current_speaker = None

    if conn.need_bind:
        await check_bind_device(conn)
        return

    conn.cc_last_revel_action = None

    # 如果当日的输出字数大于限定的字数
    if conn.max_output_size > 0:
        if check_device_output_limit(
            conn.headers.get("device-id"), conn.max_output_size
        ):
            await max_out_size(conn)
            return
    if conn.client_is_speaking:
        await handleAbortMessage(conn)

    from core.handle.portal_speech_turn import begin_new_speech_turn, speech_turn_cancelled

    # New-turn boundary: a previous interrupted conversation must not silence
    # this utterance. Cancellation of this turn will set client_abort again.
    speech_generation = begin_new_speech_turn(conn)

    from core.revel_wake import strip_wake_prefix, utterance_from_asr_text

    utterance = utterance_from_asr_text(actual_text)
    prefix_hit, remainder = strip_wake_prefix(
        utterance, getattr(conn, "cc_bot_name", None)
    )
    chat_text = actual_text
    if prefix_hit and remainder:
        command = None
        try:
            from config.careconnect_db import post_revel_command

            command = post_revel_command(
                getattr(conn, "cc_agent_id", None) or "",
                utterance,
                remainder,
            )
        except Exception as exc:
            conn.logger.bind(tag=TAG).debug(f"revel command lookup failed: {exc}")
            command = None
        if command and command.get("matched"):
            conn.cc_last_revel_action = {
                "tag": command.get("revelTag"),
                "source": "keyword",
                "executed": bool(command.get("executed")),
                "reason": command.get("reason"),
                "intent": command.get("intent"),
            }
            conn.logger.bind(tag=TAG).info(
                "revel command matched intent=%s execute=%s",
                command.get("intent"),
                command.get("executed"),
            )
            await send_stt_message(conn, utterance)
            if speech_turn_cancelled(conn, speech_generation):
                from core.handle.portal_speech_turn import complete_user_reply_wait

                complete_user_reply_wait(conn, speech_generation)
                return
            speak = getattr(conn, "_cc_speak_now", None)
            if callable(speak):
                try:
                    speak(
                        "That display command isn't available yet.",
                        log_turn=False,
                        generation=speech_generation,
                    )
                except Exception:
                    pass
            from core.handle.portal_speech_turn import complete_user_reply_wait

            complete_user_reply_wait(conn, speech_generation)
            return
        # Wake prefix hit, no enabled Revel phrase: Qwen gets the remainder.
        chat_text = remainder
    # Empty remainder ("Bob" / "Bob!") keeps the original conversation path.

    # Deterministic command triggers run after ASR and before the LLM.
    # AI-intent triggers stay on the existing function-call path.
    trigger = None
    acknowledgement_spoken = False
    checking_speech = "Let me check your recorded readings."
    portal_turn_id = None
    stt_started = False
    portal_wait_status = "done"
    try:
        from config.careconnect_db import lookup_agent_id, post_command_trigger
        from core.handle.portal_speech_turn import (
            EXPIRED_SPEECH,
            PORTAL_ACK_DELAY_S,
            PORTAL_EVALUATE_WAIT_S,
            new_portal_turn_id,
            start_delayed_portal_acknowledgement,
            wait_for_portal_worker,
        )

        agent_id = getattr(conn, "cc_agent_id", None) or lookup_agent_id(conn.device_id or "")
        preview = await asyncio.to_thread(
            post_command_trigger,
            agent_id or "",
            chat_text,
            getattr(conn, "device_id", None),
            session_id=getattr(conn, "session_id", None),
            session_connected=True,
            preview_only=True,
        )
        if speech_turn_cancelled(conn, speech_generation):
            from core.handle.portal_speech_turn import complete_user_reply_wait

            complete_user_reply_wait(conn, speech_generation)
            return
        preview_conversational = bool(preview and preview.get("matched") and preview.get("conversationalPortal"))
        result_box: dict = {}

        def _evaluate() -> None:
            result_box["trigger"] = post_command_trigger(
                agent_id or "",
                chat_text,
                getattr(conn, "device_id", None),
                session_id=getattr(conn, "session_id", None),
                session_connected=True,
            )

        worker = threading.Thread(target=_evaluate, daemon=True)
        worker.start()
        wait_started = time.monotonic()
        portal_wait_status = await wait_for_portal_worker(
            conn, worker, PORTAL_ACK_DELAY_S, speech_generation
        )
        if (
            portal_wait_status != "cancelled"
            and worker.is_alive()
            and preview_conversational
            and not acknowledgement_spoken
            and not speech_turn_cancelled(conn, speech_generation)
        ):
            pending_turn_id = new_portal_turn_id()
            try:
                acknowledgement_spoken = await start_delayed_portal_acknowledgement(
                    conn,
                    chat_text,
                    pending_turn_id,
                    send_stt_message,
                    generation=speech_generation,
                )
                if acknowledgement_spoken:
                    portal_turn_id = pending_turn_id
                    stt_started = True
            except Exception:
                acknowledgement_spoken = False
        remaining = PORTAL_EVALUATE_WAIT_S - (time.monotonic() - wait_started)
        if worker.is_alive() and remaining > 0 and portal_wait_status != "cancelled":
            portal_wait_status = await wait_for_portal_worker(
                conn, worker, remaining, speech_generation
            )
        if speech_turn_cancelled(conn, speech_generation) or portal_wait_status == "cancelled":
            trigger = None
            portal_wait_status = "cancelled"
        elif worker.is_alive():
            # Shared evaluate window expired. Discard a late worker result.
            trigger = None
            portal_wait_status = "timeout"
        else:
            trigger = result_box.get("trigger")
    except Exception as exc:
        conn.logger.bind(tag=TAG).debug(f"command trigger lookup failed: {exc}")
        trigger = None
    if portal_wait_status == "cancelled" and not portal_turn_id:
        from core.handle.portal_speech_turn import complete_user_reply_wait

        complete_user_reply_wait(conn, speech_generation)
        return
    if portal_turn_id:
        from core.handle.portal_speech_turn import (
            EXPIRED_SPEECH,
            finish_pending_portal_turn,
            session_can_speak,
        )

        if speech_turn_cancelled(conn, speech_generation) or (
            not getattr(conn, "cc_portal_pending", False) and not session_can_speak(conn)
        ):
            await finish_pending_portal_turn(
                conn,
                portal_turn_id,
                None,
                acknowledgement_spoken,
                speech_generation,
            )
            from core.handle.portal_speech_turn import complete_user_reply_wait

            complete_user_reply_wait(conn, speech_generation)
            return

        if trigger and trigger.get("handled"):
            conn.cc_last_revel_action = {
                "tag": (trigger.get("trigger") or {}).get("name"),
                "source": "command_trigger",
                "executed": bool(trigger.get("executed")),
                "reason": trigger.get("reason"),
                "intent": trigger.get("command"),
            }
            conn.logger.bind(tag=TAG).info(
                "command trigger handled method=%s command=%s apiAccepted=%s playerExecuted=%s",
                trigger.get("matchingMethod"),
                trigger.get("command"),
                trigger.get("apiAccepted"),
                trigger.get("playerExecuted"),
            )
        pending_trigger = trigger if trigger and trigger.get("handled") else None
        if pending_trigger is None and portal_wait_status == "timeout":
            pending_trigger = {"handled": True, "spokenResponse": EXPIRED_SPEECH}
        await finish_pending_portal_turn(
            conn,
            portal_turn_id,
            pending_trigger,
            acknowledgement_spoken,
            speech_generation,
        )
        from core.handle.portal_speech_turn import complete_user_reply_wait

        complete_user_reply_wait(conn, speech_generation)
        return
    if speech_turn_cancelled(conn, speech_generation):
        from core.handle.portal_speech_turn import complete_user_reply_wait

        complete_user_reply_wait(conn, speech_generation)
        return
    if trigger and trigger.get("handled"):
        conn.cc_last_revel_action = {
            "tag": (trigger.get("trigger") or {}).get("name"),
            "source": "command_trigger",
            "executed": bool(trigger.get("executed")),
            "reason": trigger.get("reason"),
            "intent": trigger.get("command"),
        }
        conn.logger.bind(tag=TAG).info(
            "command trigger handled method=%s command=%s apiAccepted=%s playerExecuted=%s",
            trigger.get("matchingMethod"),
            trigger.get("command"),
            trigger.get("apiAccepted"),
            trigger.get("playerExecuted"),
        )
        from core.handle.portal_speech_turn import speak_completed_trigger

        await speak_completed_trigger(
            conn,
            chat_text,
            trigger,
            send_stt_message,
            acknowledgement_spoken=acknowledgement_spoken,
            generation=speech_generation,
        )
        from core.handle.portal_speech_turn import complete_user_reply_wait

        complete_user_reply_wait(conn, speech_generation)
        return

    # 首先进行意图分析，使用实际文本内容
    intent_handled = await handle_user_intent(
        conn, chat_text, generation=speech_generation
    )
    if speech_turn_cancelled(conn, speech_generation):
        from core.handle.portal_speech_turn import complete_user_reply_wait

        complete_user_reply_wait(conn, speech_generation)
        return

    if intent_handled:
        # 如果意图已被处理，不再进行聊天
        from core.handle.portal_speech_turn import (
            complete_user_reply_wait,
            intent_reply_pending,
        )

        if intent_reply_pending(conn, speech_generation):
            return
        complete_user_reply_wait(conn, speech_generation)
        return

    # 意图未被处理，继续常规聊天流程，使用实际文本内容
    await send_stt_message(conn, chat_text)
    if speech_turn_cancelled(conn, speech_generation):
        from core.handle.portal_speech_turn import complete_user_reply_wait

        complete_user_reply_wait(conn, speech_generation)
        return
    conn.cc_chat_generation = speech_generation
    conn.executor.submit(
        conn.chat,
        chat_text,
        generation=speech_generation,
        session_id=getattr(conn, "session_id", None),
    )


async def no_voice_close_connect(conn, have_voice):
    if have_voice:
        conn.last_activity_time = time.time() * 1000
        return
    # Screen Off + listen: keep the live WS so reminders and wake listening
    # still work. Do not treat this as a conversation timeout.
    if getattr(conn, "cc_keep_listening", False):
        return
    # 只有在已经初始化过时间戳的情况下才进行超时检查
    if conn.last_activity_time > 0.0:
        no_voice_time = time.time() * 1000 - conn.last_activity_time
        close_connection_no_voice_time = int(
            conn.config.get("close_connection_no_voice_time", 120)
        )
        if (
            not conn.close_after_chat
            and no_voice_time > 1000 * close_connection_no_voice_time
        ):
            conn.close_after_chat = True
            conn.client_abort = False
            end_prompt = conn.config.get("end_prompt", {})
            if end_prompt and end_prompt.get("enable", True) is False:
                conn.logger.bind(tag=TAG).info("结束对话，无需发送结束提示语")
                await conn.close()
                return
            prompt = end_prompt.get("prompt")
            if not prompt:
                prompt = "请你以```时间过得真快```未来头，用富有感情、依依不舍的话来结束这场对话吧。！"
            await startToChat(conn, prompt)


async def max_out_size(conn):
    text = "不好意思，我现在有点事情要忙，明天这个时候我们再聊，约好了哦！明天不见不散，拜拜！"
    await send_stt_message(conn, text)
    file_path = "config/assets/max_output_size.wav"
    opus_packets, _ = audio_to_data(file_path)
    from core.handle.portal_speech_turn import current_speech_generation, enqueue_tts_audio

    enqueue_tts_audio(
        conn.tts,
        SentenceType.LAST,
        opus_packets,
        text,
        current_speech_generation(conn),
    )
    conn.close_after_chat = True


async def check_bind_device(conn):
    if conn.bind_code:
        # 确保bind_code是6位数字
        if len(conn.bind_code) != 6:
            conn.logger.bind(tag=TAG).error(f"无效的绑定码格式: {conn.bind_code}")
            text = "绑定码格式错误，请检查配置。"
            await send_stt_message(conn, text)
            return

        text = f"请登录控制面板，输入{conn.bind_code}，绑定设备。"
        await send_stt_message(conn, text)

        # 播放提示音
        music_path = "config/assets/bind_code.wav"
        opus_packets, _ = audio_to_data(music_path)
        from core.handle.portal_speech_turn import current_speech_generation, enqueue_tts_audio

        bind_generation = current_speech_generation(conn)
        enqueue_tts_audio(conn.tts, SentenceType.FIRST, opus_packets, text, bind_generation)

        # 逐个播放数字
        for i in range(6):  # 确保只播放6位数字
            try:
                digit = conn.bind_code[i]
                num_path = f"config/assets/bind_code/{digit}.wav"
                num_packets, _ = audio_to_data(num_path)
                enqueue_tts_audio(conn.tts, SentenceType.MIDDLE, num_packets, None, bind_generation)
            except Exception as e:
                conn.logger.bind(tag=TAG).error(f"播放数字音频失败: {e}")
                continue
        enqueue_tts_audio(conn.tts, SentenceType.LAST, [], None, bind_generation)
    else:
        text = f"没有找到该设备的版本信息，请正确配置 OTA地址，然后重新编译固件。"
        await send_stt_message(conn, text)
        music_path = "config/assets/bind_not_found.wav"
        opus_packets, _ = audio_to_data(music_path)
        from core.handle.portal_speech_turn import current_speech_generation, enqueue_tts_audio

        enqueue_tts_audio(
            conn.tts,
            SentenceType.LAST,
            opus_packets,
            text,
            current_speech_generation(conn),
        )
