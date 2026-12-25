"""SQLite persistence layer."""

from __future__ import annotations

import pytest

from ibi.db import Database


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "ibi.db"))
    yield database
    database.close()


def test_conversations_and_messages(db):
    conv = db.create_conversation()
    assert conv["title"] == "New chat"
    cid = conv["id"]
    first = db.add_message(cid, "user", "How do I center a div in CSS?\nPlease explain.")
    assert first["id"] >= 1
    # The first user message becomes the conversation title.
    conv = db.get_conversation(cid)
    assert conv["title"] == "How do I center a div in CSS? Please explain."
    db.add_message(cid, "assistant", "Use flexbox.", meta={"kind": "llm", "used_tools": []})
    messages = db.list_messages(cid)
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[1]["meta"]["kind"] == "llm"
    assert len(db.list_messages(cid, limit=1)) == 1
    assert db.list_messages(cid, limit=1)[0]["role"] == "assistant"

    assert db.rename_conversation(cid, "   Flexbox help   ") is True
    assert db.get_conversation(cid)["title"] == "Flexbox help"
    assert db.rename_conversation("missing", "Nope") is False

    listed = db.list_conversations()
    assert listed[0]["id"] == cid
    assert listed[0]["message_count"] == 2
    assert listed[0]["last_message"] == "Use flexbox."

    assert db.ensure_conversation(cid)["id"] == cid
    other = db.ensure_conversation("c_custom-id_1")
    assert other["id"] == "c_custom-id_1"
    assert db.get_conversation("c_custom-id_1") is not None

    assert db.delete_conversation(cid) is True
    assert db.get_conversation(cid) is None
    assert db.list_messages(cid) == []
    assert db.delete_conversation(cid) is False


def test_tasks_lifecycle_queries(db):
    t1 = db.create_task("terminal_run", {"command": "echo hi"}, status="awaiting_approval", description="terminal_run(command=echo hi)")
    assert t1["id"].startswith("t_")
    assert t1["args"] == {"command": "echo hi"}
    assert t1["status"] == "awaiting_approval"

    t2 = db.create_task("time_now", {}, status="queued")
    t3 = db.create_task("time_now", {}, status="queued")
    (nxt,) = [db.next_queued_task()]
    assert nxt is not None and nxt["id"] in {t2["id"], t3["id"]}

    db.update_task(t1["id"], status="done", result="ok", error="", finished_at="2026-01-01T00:00:00+00:00", not_a_column="ignored")
    updated = db.get_task(t1["id"])
    assert updated["status"] == "done" and updated["result"] == "ok"
    assert "not_a_column" not in updated

    assert {t["id"] for t in db.list_tasks(status="queued")} == {t2["id"], t3["id"]}
    assert len(db.list_tasks(limit=2)) == 2
    assert db.get_task("missing") is None
    db.update_task("missing", status="done")  # no-op, must not raise


def test_recover_interrupted_tasks(db):
    running = db.create_task("terminal_run", {}, status="running")
    queued = db.create_task("terminal_run", {}, status="queued")
    assert db.recover_interrupted_tasks() == 1
    assert db.get_task(running["id"])["status"] == "failed"
    assert "Interrupted" in db.get_task(running["id"])["error"]
    assert db.get_task(queued["id"])["status"] == "queued"


def test_executions(db):
    eid = db.add_execution("time_now", "ok", 12, task_id="t_1", args_summary="{}", error="")
    assert eid > 0
    db.add_execution("terminal_run", "denied", 0, error="x" * 900)
    rows = db.list_executions()
    assert len(rows) == 2
    assert rows[0]["tool"] == "terminal_run"
    assert len(rows[0]["error"]) == 500
    assert rows[1]["tool"] == "time_now" and rows[1]["status"] == "ok"


def test_reminders(db):
    r1 = db.add_reminder("Call the dentist", due_at="2026-01-01T09:00:00+00:00")
    r2 = db.add_reminder("Buy milk")
    assert db.due_reminders("2025-12-31T00:00:00+00:00") == []
    due = db.due_reminders("2026-01-02T00:00:00+00:00")
    assert [r["id"] for r in due] == [r1["id"]]
    db.mark_reminder_notified(r1["id"])
    assert db.due_reminders("2026-01-02T00:00:00+00:00") == []
    assert db.complete_reminder(r2["id"]) is True
    assert db.complete_reminder(99999) is False
    assert [r["id"] for r in db.list_reminders()] == [r1["id"]]
    assert {r["id"] for r in db.list_reminders(include_done=True)} == {r1["id"], r2["id"]}
    assert db.delete_reminder(r1["id"]) is True
    assert db.get_reminder(r1["id"]) is None


def test_settings_key_value(db):
    assert db.get_setting("missing", "fallback") == "fallback"
    db.set_setting("welcome", {"seen": True, "count": 2})
    assert db.get_setting("welcome") == {"seen": True, "count": 2}
    db.set_setting("welcome", {"seen": False})
    assert db.get_setting("welcome") == {"seen": False}
    db.execute("INSERT INTO settings (key, value) VALUES ('raw', 'not-json')")
    assert db.get_setting("raw") == "not-json"


def test_database_persists_across_reopen(tmp_path):
    path = str(tmp_path / "persist.db")
    first = Database(path)
    conv = first.create_conversation(title="Persisted")
    first.add_message(conv["id"], "user", "hello")
    first.close()
    second = Database(path)
    try:
        assert second.get_conversation(conv["id"])["title"] == "Persisted"
        assert [m["content"] for m in second.list_messages(conv["id"])] == ["hello"]
    finally:
        second.close()
