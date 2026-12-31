import json

TAG = __name__


async def handleAbortMessage(conn):
    conn.logger.bind(tag=TAG).info("Abort message received")
    # 设置成打断状态，会自动打断llm、tts任务
    from core.handle.portal_speech_turn import cancel_speech_turn

    cancel_speech_turn(conn)
    conn.clear_queues()
    # 打断客户端说话状态
    message = {"type": "tts", "state": "stop", "session_id": conn.session_id}
    from core.handle.delivery_ack import attach_tts_fields, delivery_ack_negotiated

    if delivery_ack_negotiated(conn):
        attach_tts_fields(conn, message, "stop", stream_end_reason="cancelled")
    await conn.websocket.send(json.dumps(message))
    conn.clearSpeakStatus()
    conn.logger.bind(tag=TAG).info("Abort message received-end")
