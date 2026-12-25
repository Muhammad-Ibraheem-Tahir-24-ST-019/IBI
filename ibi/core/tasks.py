"""Persistent task queue: approvals, background execution and history."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from ..config import Config
from ..db import Database, utcnow
from ..events import EventBus
from ..security.permissions import PermissionManager
from .tools import ToolContext, ToolRegistry

TERMINAL_STATUSES = ("done", "failed", "denied", "cancelled")


class TaskQueue:
    def __init__(
        self,
        db: Database,
        registry: ToolRegistry,
        config: Config,
        permissions: PermissionManager,
        bus: EventBus,
        services: Any,
        logger: logging.Logger | None = None,
    ):
        self.db = db
        self.registry = registry
        self.config = config
        self.permissions = permissions
        self.bus = bus
        self.services = services
        self.log = logger or logging.getLogger("ibi.tasks")
        self._stop = threading.Event()
        self._wake = threading.Condition()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._running: dict[str, threading.Event] = {}

    # ----------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        recovered = self.db.recover_interrupted_tasks()
        if recovered:
            self.log.warning("Marked %d interrupted task(s) as failed after restart.", recovered)
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, name="ibi-task-worker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        with self._wake:
            self._wake.notify_all()
        with self._lock:
            events = list(self._running.values())
        for ev in events:
            ev.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def _notify(self) -> None:
        with self._wake:
            self._wake.notify_all()

    def _publish(self, task: dict[str, Any] | None) -> None:
        if task is not None:
            self.bus.publish("task.updated", {"task": task})

    # ------------------------------------------------------------- creator API
    def create_approval(
        self,
        tool: str,
        args: dict[str, Any],
        *,
        conversation_id: str | None = None,
        description: str = "",
        permission: str = "ask",
    ) -> dict[str, Any]:
        task = self.db.create_task(
            tool,
            args,
            status="awaiting_approval",
            conversation_id=conversation_id,
            description=description or tool,
            permission=permission,
        )
        self.log.info("Approval requested for task %s (%s)", task["id"], tool)
        self._publish(task)
        return task

    def enqueue(self, tool: str, args: dict[str, Any], *, conversation_id: str | None = None, description: str = "") -> dict[str, Any]:
        task = self.db.create_task(
            tool,
            args,
            status="queued",
            conversation_id=conversation_id,
            description=description or tool,
            permission="queued",
        )
        self._publish(task)
        self._notify()
        return task

    def approve(self, task_id: str) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        if task["status"] != "awaiting_approval":
            raise ValueError(f"Task is not awaiting approval (status: {task['status']}).")
        self.db.update_task(task_id, status="queued")
        task = self.get(task_id)
        self._publish(task)
        self._notify()
        return task  # type: ignore[return-value]

    def deny(self, task_id: str, reason: str = "Denied by user.") -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        if task["status"] != "awaiting_approval":
            raise ValueError(f"Task is not awaiting approval (status: {task['status']}).")
        self.db.update_task(task_id, status="denied", error=reason, finished_at=utcnow())
        task = self.get(task_id)
        self._append_conversation_message(
            task,
            f"Cancelled — {task.get('description') or task.get('tool')} was not approved.",
            {"task_id": task_id, "kind": "approval_denied", "tool": task.get("tool", "")},
        )
        self._publish(task)
        return task  # type: ignore[return-value]

    def cancel(self, task_id: str) -> dict[str, Any]:
        task = self.db.get_task(task_id)
        if task is None:
            raise KeyError(task_id)
        status = task["status"]
        if status in ("awaiting_approval", "queued"):
            self.db.update_task(task_id, status="cancelled", error="Cancelled by user.", finished_at=utcnow())
            task = self.get(task_id)
        elif status == "running":
            with self._lock:
                ev = self._running.get(task_id)
            if ev is not None:
                ev.set()
            task = self.get(task_id)
        self._publish(task)
        return task  # type: ignore[return-value]

    def get(self, task_id: str) -> dict[str, Any] | None:
        return self.db.get_task(task_id)

    def list(self, limit: int = 50, status: str | None = None) -> list[dict[str, Any]]:
        return self.db.list_tasks(status=status, limit=limit)

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.db.list_executions(limit)

    def stats(self) -> dict[str, Any]:
        rows = self.db.query("SELECT status, COUNT(*) AS n FROM tasks GROUP BY status")
        counts = {r["status"]: r["n"] for r in rows}
        todo = self.db.query_one("SELECT COUNT(*) AS n FROM executions")
        return {"by_status": counts, "executions": int(todo["n"]) if todo else 0}

    def wait(self, task_id: str, timeout: float = 30.0) -> dict[str, Any] | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            task = self.db.get_task(task_id)
            if task is None or task["status"] in TERMINAL_STATUSES:
                return task
            time.sleep(0.05)
        return self.db.get_task(task_id)

    # ---------------------------------------------------------------- worker
    def _worker(self) -> None:
        while not self._stop.is_set():
            task = None
            try:
                task = self.db.next_queued_task()
            except Exception as exc:  # keep the worker alive on transient DB errors
                self.log.error("Task worker DB error: %s", exc)
            if task is None:
                with self._wake:
                    if self._stop.is_set():
                        break
                    self._wake.wait(timeout=1.0)
                continue
            try:
                self._run_task(task)
            except Exception as exc:
                self.log.exception("Unexpected error while running task %s: %s", task.get("id"), exc)
                self.db.update_task(task["id"], status="failed", error=f"Internal error: {exc}", finished_at=utcnow())
                self._publish(self.get(task["id"]))

    def _run_task(self, task: dict[str, Any]) -> None:
        tid = task["id"]
        self.db.update_task(tid, status="running", started_at=utcnow(), error="")
        task = self.db.get_task(tid) or task
        self._publish(task)
        cancel_event = threading.Event()
        with self._lock:
            self._running[tid] = cancel_event
        ctx = ToolContext(
            config=self.config,
            db=self.db,
            permissions=self.permissions,
            bus=self.bus,
            services=self.services,
            conversation_id=task.get("conversation_id"),
            task_id=tid,
            approved=True,
            cancel_event=cancel_event,
            logger=logging.getLogger("ibi.tasks"),
        )
        try:
            result = self.registry.execute(task["tool"], task["args"], ctx, approved=True)
            if cancel_event.is_set():
                status, stored_output, error = "cancelled", "", "Cancelled by user."
            elif result.ok:
                status, stored_output, error = "done", result.text(8000), ""
            else:
                status, stored_output, error = "failed", result.output[:4000], (result.error or "failed")[:1000]
            # The thread message is written before the terminal status, so anyone who
            # waits for the task to finish already sees the message in the conversation.
            if status == "done":
                self._append_conversation_message(
                    task,
                    (result.output or "Done.")[:4000],
                    {"task_id": tid, "kind": "task_result", "tool": task["tool"]},
                )
            elif status == "failed":
                self._append_conversation_message(
                    task,
                    f"Action failed: {error}",
                    {"task_id": tid, "kind": "task_result", "tool": task["tool"], "error": True},
                )
            self.db.update_task(tid, status=status, result=stored_output, error=error, finished_at=utcnow())
            task = self.db.get_task(tid) or task
            self._publish(task)
        finally:
            with self._lock:
                self._running.pop(tid, None)

    def _append_conversation_message(self, task: dict[str, Any], content: str, meta: dict[str, Any]) -> None:
        conv_id = task.get("conversation_id")
        if not conv_id:
            return
        if self.db.get_conversation(conv_id) is None:
            return
        self.db.add_message(conv_id, "assistant", content, meta=meta)
