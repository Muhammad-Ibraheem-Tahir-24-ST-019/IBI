"""Agent orchestration (router fast path, LLM tool loop, RAG context) and the persistent task queue."""

from __future__ import annotations

import queue

import pytest


def text_reply(content: str, **extra):
    return {"model": "qwen2.5:1.5b", "message": {"role": "assistant", "content": content}, "eval_count": 7, **extra}


def tool_reply(*calls):
    return {
        "model": "qwen2.5:1.5b",
        "message": {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {"id": cid, "function": {"name": name, "arguments": args}} for cid, name, args in calls
            ],
        },
    }


def last_payload(fake_ollama):
    chats = [r for r in fake_ollama.requests if r["path"] == "/api/chat"]
    assert chats, "expected at least one /api/chat call"
    return chats[-1]["payload"]


def drain(q):
    events = []
    while True:
        try:
            events.append(q.get_nowait())
        except queue.Empty:
            return events


# --------------------------------------------------------------------------
# Task queue
# --------------------------------------------------------------------------
def test_approval_approve_runs_tool_and_reports_in_conversation(services):
    conv = services.db.create_conversation()
    task = services.tasks.create_approval("time_now", {}, conversation_id=conv["id"], description="time_now()")
    assert task["status"] == "awaiting_approval"
    blocked = services.registry.execute("terminal_run", {"command": "echo hi"}, _ctx(services))
    assert blocked.decision == "approval_required"

    running = services.tasks.approve(task["id"])
    assert running["status"] == "queued"
    done = services.tasks.wait(task["id"], timeout=10)
    assert done is not None and done["status"] == "done", done
    assert done["result"].startswith("It's ")
    assert done["started_at"] and done["finished_at"]
    messages = services.db.list_messages(conv["id"])
    assert messages[-1]["role"] == "assistant" and messages[-1]["content"].startswith("It's ")
    assert messages[-1]["meta"]["kind"] == "task_result" and messages[-1]["meta"]["task_id"] == task["id"]

    with pytest.raises(ValueError):
        services.tasks.approve(task["id"])  # no longer awaiting approval
    with pytest.raises(KeyError):
        services.tasks.approve("t_missing")


def test_approval_deny_and_cancel(services, bus_events):
    conv = services.db.create_conversation()
    t1 = services.tasks.create_approval("desktop_screenshot", {}, conversation_id=conv["id"], description="desktop_screenshot()")
    denied = services.tasks.deny(t1["id"], reason="Not now.")
    assert denied["status"] == "denied" and denied["error"] == "Not now."
    messages = services.db.list_messages(conv["id"])
    assert "was not approved" in messages[-1]["content"]
    assert messages[-1]["meta"]["kind"] == "approval_denied"
    with pytest.raises(ValueError):
        services.tasks.deny(t1["id"])

    t2 = services.tasks.create_approval("desktop_screenshot", {}, conversation_id=conv["id"], description="shot")
    cancelled = services.tasks.cancel(t2["id"])
    assert cancelled["status"] == "cancelled"
    events = drain(bus_events)
    assert any(e["type"] == "task.updated" and e["data"]["task"]["id"] == t1["id"] for e in events)
    assert any(e["type"] == "task.updated" and e["data"]["task"]["status"] == "cancelled" for e in events)

    with pytest.raises(KeyError):
        services.tasks.cancel("t_missing")
    with pytest.raises(KeyError):
        services.tasks.deny("t_missing")


def test_enqueue_runs_in_background(services):
    conv = services.db.create_conversation()
    task = services.tasks.enqueue("time_now", {}, conversation_id=conv["id"], description="clock")
    assert task["status"] == "queued"
    done = services.tasks.wait(task["id"], timeout=10)
    assert done["status"] == "done" and done["result"].startswith("It's ")
    assert services.db.list_messages(conv["id"])[-1]["meta"]["kind"] == "task_result"
    stats = services.tasks.stats()
    assert stats["by_status"].get("done") == 1
    assert stats["executions"] >= 1
    assert services.tasks.get(task["id"])["status"] == "done"
    assert any(t["id"] == task["id"] for t in services.tasks.list(limit=10))
    assert services.tasks.history(limit=5)[0]["tool"] == "time_now"


def test_task_result_is_in_conversation_when_status_turns_terminal(services, monkeypatch):
    conv = services.db.create_conversation()
    original_update = services.db.update_task
    seen: dict = {}

    def spy(task_id, **fields):
        if fields.get("status") in ("done", "failed") and "messages" not in seen:
            seen["messages"] = services.db.list_messages(conv["id"])
        return original_update(task_id, **fields)

    monkeypatch.setattr(services.db, "update_task", spy)
    task = services.tasks.enqueue("time_now", {}, conversation_id=conv["id"], description="clock")
    done = services.tasks.wait(task["id"], timeout=10)
    assert done["status"] == "done"
    # A caller that waits for the task sees the thread message already present, not a moment later.
    assert seen["messages"][-1]["meta"]["kind"] == "task_result"


def test_failed_task_is_recorded(services):
    services.registry.register(
        _failing_spec("demo_fail")
    )
    conv = services.db.create_conversation()
    task = services.tasks.enqueue("demo_fail", {}, conversation_id=conv["id"], description="demo_fail()")
    done = services.tasks.wait(task["id"], timeout=10)
    assert done["status"] == "failed" and "intentional failure" in done["error"]
    assert services.db.list_messages(conv["id"])[-1]["content"].startswith("Action failed:")


def test_queued_task_without_conversation_does_not_create_messages(services):
    task = services.tasks.enqueue("time_now", {})
    done = services.tasks.wait(task["id"], timeout=10)
    assert done["status"] == "done"
    assert services.db.list_conversations() == []


# --------------------------------------------------------------------------
# Agent: router fast path
# --------------------------------------------------------------------------
def test_time_question_is_answered_without_llm(services, fake_ollama, bus_events):
    response = services.agent.handle(None, "what time is it?")
    assert response.used_router is True
    assert response.provider == "router" and response.model == ""
    assert response.used_tools == ["time_now"]
    assert ":" in response.message["content"]
    assert response.message["meta"]["kind"] == "router" and response.message["meta"]["ok"] is True
    assert [r for r in fake_ollama.requests if r["path"] == "/api/chat"] == []
    messages = services.db.list_messages(response.conversation_id)
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert services.db.get_conversation(response.conversation_id)["title"] == "what time is it?"
    assert any(e["type"] == "message.created" for e in drain(bus_events))


def test_router_reminder_and_docs_commands(services, fake_ollama):
    response = services.agent.handle(None, "remind me to call mom at 7pm")
    assert response.used_router and response.used_tools == ["reminders_add"]
    assert "Reminder #" in response.message["content"]
    reminder = services.db.list_reminders()[0]
    assert reminder["text"] == "call mom" and reminder["due_at"] is not None

    services.paths.docs_dir.joinpath("handbook.md").write_text(
        "# Handbook\n\n## Vacation\n\nEmployees receive 25 vacation days.\n", encoding="utf-8"
    )
    services.rag.index_roots()
    found = services.agent.handle(None, "search my documents for vacation days")
    assert found.used_router and found.used_tools == ["docs_search"]
    assert "25 vacation days" in found.message["content"]
    assert found.message["meta"]["ok"] is True
    assert [r for r in fake_ollama.requests if r["path"] == "/api/chat"] == []


def test_router_screenshot_creates_approval_instead_of_running(services):
    response = services.agent.handle(None, "take a screenshot")
    assert response.used_router is True
    assert response.used_tools == ["desktop_screenshot"]
    assert response.approval is not None
    task = response.approval
    assert task["status"] == "awaiting_approval"
    assert task["tool"] == "desktop_screenshot"
    assert task["conversation_id"] == response.conversation_id
    assert "desktop_screenshot" in task["description"]
    assert response.message["meta"]["kind"] == "approval"
    assert "Approval needed" in response.message["content"]
    assert services.bus is not None
    assert list(services.paths.screenshots_dir.iterdir()) == []

    denied = services.tasks.deny(task["id"])
    assert denied["status"] == "denied"
    assert "was not approved" in services.db.list_messages(response.conversation_id)[-1]["content"]


def test_agent_rejects_empty_and_huge_messages(services):
    with pytest.raises(ValueError):
        services.agent.handle(None, "   ")
    with pytest.raises(ValueError):
        services.agent.handle(None, "x" * 20_001)


def test_router_disabled_falls_back_to_llm(services, fake_ollama):
    fake_ollama.chat_replies.append(text_reply("It is tea time."))
    response = services.agent.handle(None, "what time is it?", use_router=False)
    assert response.used_router is False and response.message["content"] == "It is tea time."


# --------------------------------------------------------------------------
# Agent: LLM path
# --------------------------------------------------------------------------
def test_llm_direct_answer_records_meta_and_usage(services, fake_ollama):
    fake_ollama.chat_replies.append(text_reply("  Paris is the capital of France.  ", prompt_eval_count=42))
    response = services.agent.handle(None, "What is the capital of France?")
    assert response.used_router is False and response.used_tools == []
    assert response.provider == "ollama" and response.model == "qwen2.5:1.5b"
    assert response.message["content"] == "Paris is the capital of France."
    meta = response.message["meta"]
    assert meta["kind"] == "llm" and meta["error"] is False
    assert meta["provider"] == "ollama" and meta["model"] == "qwen2.5:1.5b"
    assert meta["usage"]["eval_count"] == 7 and meta["usage"]["prompt_eval_count"] == 42
    assert meta["sources"] == []
    assert response.duration_ms >= 0
    assert response.to_dict()["message"]["content"] == "Paris is the capital of France."

    payload = last_payload(fake_ollama)
    assert payload["model"] == "qwen2.5:1.5b"
    assert payload["options"]["num_ctx"] == 4096 and payload["options"]["num_predict"] == 384
    assert payload["messages"][0]["role"] == "system" and "IBI" in payload["messages"][0]["content"]
    assert payload["messages"][-1] == {"role": "user", "content": "What is the capital of France?"}
    # Tool definitions are only attached when the message looks tool-relevant.
    assert "tools" not in payload


def test_llm_conversation_history_is_reused(services, fake_ollama):
    fake_ollama.chat_replies.append(text_reply("First answer."))
    first = services.agent.handle(None, "First question about planets")
    fake_ollama.chat_replies.append(text_reply("Second answer."))
    second = services.agent.handle(first.conversation_id, "Follow-up question about moons")
    assert second.conversation_id == first.conversation_id
    sent = last_payload(fake_ollama)["messages"]
    roles = [m["role"] for m in sent]
    assert roles[0] == "system"
    tail = [(m["role"], m["content"]) for m in sent[1:]]
    assert tail == [
        ("user", "First question about planets"),
        ("assistant", "First answer."),
        ("user", "Follow-up question about moons"),
    ]
    assert len(services.db.list_messages(first.conversation_id)) == 4


def test_llm_tool_loop_executes_selected_tool_and_returns_final_answer(services, fake_ollama):
    fake_ollama.chat_replies.append(tool_reply(("call_1", "time_now", {})))
    fake_ollama.chat_replies.append(text_reply("It is currently clock o'clock."))
    response = services.agent.handle(None, "what time is it in tokyo right now")
    assert response.used_tools == ["time_now"]
    assert response.message["content"] == "It is currently clock o'clock."
    assert response.message["meta"]["used_tools"] == ["time_now"]

    chats = [r["payload"] for r in fake_ollama.requests if r["path"] == "/api/chat"]
    assert len(chats) == 2
    second = chats[1]["messages"]
    tool_msgs = [m for m in second if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["tool_name"] == "time_now"
    assert tool_msgs[0]["content"].startswith("It's ")
    assistant_turn = [m for m in second if m["role"] == "assistant"][-1]
    assert assistant_turn["tool_calls"][0]["function"]["name"] == "time_now"


def test_llm_rejects_tools_outside_the_offered_subset(services, fake_ollama):
    fake_ollama.chat_replies.append(tool_reply(("call_x", "hack_the_planet", {"x": 1})))
    fake_ollama.chat_replies.append(text_reply("I cannot do that."))
    response = services.agent.handle(None, "tell me the time now please")
    assert response.used_tools == []
    assert response.message["content"] == "I cannot do that."
    tool_msgs = [m for m in last_payload(fake_ollama)["messages"] if m["role"] == "tool"]
    assert tool_msgs[0]["content"] == "Error: tool 'hack_the_planet' is not available."


def test_llm_limits_tool_calls_per_step(services, fake_ollama):
    fake_ollama.chat_replies.append(
        tool_reply(("c1", "time_now", {}), ("c2", "time_now", {}), ("c3", "time_now", {}))
    )
    fake_ollama.chat_replies.append(text_reply("Done."))
    response = services.agent.handle(None, "tell me the time now please")
    assert response.used_tools == ["time_now", "time_now"]  # at most two calls per step
    assert response.message["content"] == "Done."


def test_llm_tool_that_needs_approval_parks_task(services, fake_ollama):
    fake_ollama.chat_replies.append(tool_reply(("call_t", "terminal_run", {"command": "echo ibi-approved"})))
    response = services.agent.handle(None, "run a terminal command to print hello")
    assert response.approval is not None
    task = response.approval
    assert task["status"] == "awaiting_approval"
    assert task["tool"] == "terminal_run" and task["args"] == {"command": "echo ibi-approved"}
    assert "terminal_run(command=echo ibi-approved)" in task["description"]
    assert response.used_tools == ["terminal_run"]
    assert response.message["meta"]["kind"] == "approval"
    assert "Approval needed before I can run" in response.message["content"]
    assert len([r for r in fake_ollama.requests if r["path"] == "/api/chat"]) == 1  # loop stopped for approval

    services.tasks.approve(task["id"])
    done = services.tasks.wait(task["id"], timeout=15)
    assert done["status"] == "done", done
    assert "ibi-approved" in done["result"]
    final = services.db.list_messages(response.conversation_id)[-1]
    assert final["meta"]["kind"] == "task_result"
    assert "ibi-approved" in final["content"]


def test_llm_tool_approval_denied_flow(services, fake_ollama):
    fake_ollama.chat_replies.append(tool_reply(("call_t", "terminal_run", {"command": "echo never"})))
    response = services.agent.handle(None, "run a terminal command please")
    task = response.approval
    assert task is not None
    services.tasks.deny(task["id"])
    final = services.db.list_messages(response.conversation_id)[-1]
    assert "was not approved" in final["content"]
    assert "never" not in "".join(e["error"] for e in services.db.list_executions())


def test_llm_handles_provider_errors_and_empty_replies(services, fake_ollama):
    fake_ollama.chat_replies.append((500, {"error": "kaboom"}))
    failed = services.agent.handle(None, "hello there friend")
    assert "I couldn't get a response from the model" in failed.message["content"]
    assert "HTTP 500" in failed.message["content"]
    assert failed.message["meta"]["error"] is True

    fake_ollama.chat_replies.append(text_reply("   "))
    empty = services.agent.handle(None, "hello again friend")
    assert "empty response" in empty.message["content"]
    assert empty.message["meta"]["error"] is True


def test_llm_stops_at_max_tool_steps(services, fake_ollama):
    services.config.model.max_tool_steps = 0
    fake_ollama.chat_replies.append(tool_reply(("c1", "time_now", {})))
    response = services.agent.handle(None, "tell me the time now please")
    assert response.used_tools == []
    assert "tool-call limit" in response.message["content"]


def test_rag_auto_context_is_injected_and_cited(services, fake_ollama):
    services.paths.docs_dir.joinpath("apollo.md").write_text(
        "# Apollo Handbook\n\n## Onboarding\n\nThe Apollo onboarding checklist starts with a laptop and a badge.\n",
        encoding="utf-8",
    )
    services.rag.index_roots()
    fake_ollama.chat_replies.append(text_reply("Bring a laptop and a badge [1]."))
    response = services.agent.handle(None, "What does the Apollo onboarding checklist start with?")
    sent = last_payload(fake_ollama)["messages"]
    assert sent[0]["role"] == "system" and "IBI" in sent[0]["content"]
    assert sent[1]["role"] == "system"
    assert "Relevant passages" in sent[1]["content"]
    assert "Apollo onboarding checklist" in sent[1]["content"]
    assert "[1] (apollo — Onboarding)" in sent[1]["content"]
    sources = response.message["meta"]["sources"]
    assert sources == [{"n": 1, "title": "apollo", "source": str(services.paths.docs_dir / "apollo.md"), "heading": "Onboarding"}]

    # RAG can be skipped per request.
    fake_ollama.chat_replies.append(text_reply("No context used."))
    skipped = services.agent.handle(None, "What does the Apollo onboarding checklist start with?", use_rag=False)
    sent = last_payload(fake_ollama)["messages"]
    assert [m["role"] for m in sent].count("system") == 1
    assert skipped.message["meta"]["sources"] == []


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _ctx(services):
    from ibi.core.tools import ToolContext

    return ToolContext(
        config=services.config, db=services.db, permissions=services.permissions, bus=services.bus, services=services
    )


def _failing_spec(name: str):
    from ibi.core.tools import ToolSpec

    def handler(args, ctx):
        raise RuntimeError("intentional failure")

    return ToolSpec(name=name, description="fails", parameters={"type": "object", "properties": {}}, handler=handler)


@pytest.fixture
def bus_events(services):
    q = services.bus.subscribe()
    yield q
    services.bus.unsubscribe(q)
