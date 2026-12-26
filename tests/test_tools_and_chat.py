import asyncio
import time

import pytest
from langchain_core.messages import AIMessage, ToolMessage

import chat_handler
from content_watcher import CHUNK_OVERLAP, CHUNK_SIZE, _chunk_text
from memory import _worth_extracting
from tools.general import calculate


# --- calculator ---

@pytest.mark.parametrize("expr,expected", [
    ("2+2", "4"), ("2^10", "1024"), ("sqrt(16)", "4.0"), ("round(pi, 2)", "3.14"),
])
async def test_calculate_basic(expr, expected):
    assert (await calculate.ainvoke({"expression": expr})).endswith(expected)


@pytest.mark.parametrize("expr", [
    "9**9**9**9", "10**100000", "2**5000", "__import__('os')", "'a'*10", "x" * 300,
])
async def test_calculate_rejects_dangerous_input_quickly(expr):
    start = time.perf_counter()
    out = await calculate.ainvoke({"expression": expr})
    assert time.perf_counter() - start < 0.5
    assert "=" not in out or "Could not" in out or "too long" in out


# --- helpers ---

def test_chunker_no_redundant_tail():
    assert _chunk_text("a" * 1400) == ["a" * 1400]
    chunks = _chunk_text("x" * 3000)
    assert all(len(c) <= CHUNK_SIZE for c in chunks)
    assert len(chunks) == 3  # 0-1500, 1300-2800, 2600-3000
    assert _chunk_text("") == []
    assert CHUNK_OVERLAP < CHUNK_SIZE


def test_memory_prefilter():
    assert not _worth_extracting("hey")
    assert not _worth_extracting("what's the weather in Paris today")
    assert _worth_extracting("my sister lives in Toronto now")
    assert _worth_extracting("I am allergic to peanuts by the way")


def test_rate_limiter():
    rl = chat_handler.RateLimiter(max_requests=2, window_seconds=60)
    assert rl.allow("u") and rl.allow("u")
    assert not rl.allow("u")
    assert rl.allow("other")


# --- chat loop with a fake LLM ---

class FakeLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def ainvoke(self, messages):
        self.calls.append(list(messages))
        return self.responses.pop(0)


@pytest.fixture
def patched_chat(monkeypatch):
    async def no_memories(user_id, text):
        return ["User's name is Owen"]

    monkeypatch.setattr(chat_handler, "retrieve_memories", no_memories)
    monkeypatch.setattr(chat_handler, "spawn", lambda coro, name=None: coro.close())
    chat_handler.sessions.clear()
    chat_handler.rate_limiter.requests.clear()
    return monkeypatch


async def _collect(gen):
    return [item async for item in gen]


async def test_multi_round_tools_and_emotion(patched_chat):
    fake = FakeLLM([
        AIMessage(content="", tool_calls=[{"name": "calculate", "args": {"expression": "6*7"}, "id": "c1"}]),
        AIMessage(content="", tool_calls=[
            {"name": "calculate", "args": {"expression": "42+1"}, "id": "c2"},
            {"name": "no_such_tool", "args": {}, "id": "c3"},
        ]),
        AIMessage(content="It's 43, babe.\n[EMOTION:happy]"),
    ])
    patched_chat.setattr(chat_handler, "llm_with_tools", fake)

    out = await _collect(chat_handler.process_chat("s1", "u1", "what is 6*7 plus one?"))

    assert {"type": "emotion", "value": "happy"} in out
    assert {"reply": "It's 43, babe.", "memories_used": 1} in out
    assert sum(1 for o in out if o.get("status") == "processing_tool") == 2

    # Every tool call got a ToolMessage with the matching id (regression: failed tools used id "error")
    final_messages = fake.calls[-1]
    tool_ids = [m.tool_call_id for m in final_messages if isinstance(m, ToolMessage)]
    assert tool_ids == ["c1", "c2", "c3"]
    assert "Unknown tool" in final_messages[-1].content

    history = chat_handler.sessions["s1"]["conversation_history"]
    assert [m.content for m in history] == ["what is 6*7 plus one?", "It's 43, babe."]


async def test_user_id_is_injected_not_trusted_from_llm(patched_chat):
    seen = {}

    class FakeTool:
        async def ainvoke(self, args):
            seen.update(args)
            return "ok"

    patched_chat.setitem(chat_handler.tool_map, "set_reminder", FakeTool())
    msg = await chat_handler._execute_tool(
        {"name": "set_reminder", "args": {"message": "hi", "delay_minutes": 5, "user_id": "attacker"}, "id": "x"},
        user_id="real_user",
    )
    assert seen["user_id"] == "real_user"
    assert msg.tool_call_id == "x"


async def test_validation_and_rate_limit(patched_chat):
    patched_chat.setattr(chat_handler, "llm_with_tools", FakeLLM([AIMessage(content="hi")] * 30))
    assert (await _collect(chat_handler.process_chat("s", "", "hi")))[0]["error"]
    assert "too long" in (await _collect(chat_handler.process_chat("s", "u", "x" * 2001)))[0]["error"]
    results = [await _collect(chat_handler.process_chat("s", "rl", "hi")) for _ in range(21)]
    assert results[-1][0].get("error", "").startswith("Rate limit")


async def test_session_turns_are_serialized(patched_chat):
    order = []

    class SlowLLM:
        async def ainvoke(self, messages):
            order.append(("start", messages[-1].content))
            await asyncio.sleep(0.05)
            order.append(("end", messages[-1].content))
            return AIMessage(content="ok")

    patched_chat.setattr(chat_handler, "llm_with_tools", SlowLLM())
    await asyncio.gather(
        _collect(chat_handler.process_chat("same", "u", "first")),
        _collect(chat_handler.process_chat("same", "u", "second")),
    )
    assert order[0][0] == "start" and order[1][0] == "end"  # no interleaving
