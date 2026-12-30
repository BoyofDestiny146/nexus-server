"""Voice path evaluates command triggers after ASR and before chat."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_start_to_chat_runs_triggers_before_llm():
    src = (ROOT / "core" / "handle" / "receiveAudioHandle.py").read_text()
    start = src.split("async def startToChat(conn, text):", 1)[1]
    start = start.split("\nasync def ", 1)[0]
    assert "post_revel_command" in start
    assert "post_command_trigger" in start
    assert start.index("post_revel_command") < start.index("post_command_trigger")
    assert start.index("post_command_trigger") < start.index("conn.chat")
    assert "trigger.get(\"handled\")" in start
    assert "return" in start.split("trigger.get(\"handled\")", 1)[1].split("handle_user_intent", 1)[0]


def test_existing_revel_tools_remain():
    src = (ROOT / "config" / "revel_agent_tools.py").read_text()
    assert "revel_show_ashely_video" in src
    assert "function_call" in src
