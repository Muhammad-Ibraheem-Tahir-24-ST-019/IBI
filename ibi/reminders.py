"""Background reminder scheduler: publishes due reminders on the event bus."""

from __future__ import annotations

import logging
import threading
from typing import Any

from .db import Database, utcnow
from .events import EventBus


class ReminderScheduler:
    def __init__(self, db: Database, bus: EventBus, interval: float = 5.0, logger: logging.Logger | None = None):
        self.db = db
        self.bus = bus
        self.interval = interval
        self.log = logger or logging.getLogger("ibi.reminders")
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="ibi-reminders", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.check_once()
            except Exception as exc:  # keep the scheduler alive
                self.log.error("Reminder check failed: %s", exc)

    def check_once(self) -> list[dict[str, Any]]:
        due = self.db.due_reminders(utcnow())
        for reminder in due:
            self.db.mark_reminder_notified(int(reminder["id"]))
            self.bus.publish("reminder.due", {"reminder": reminder})
            self.log.info("Reminder due: #%s %s", reminder["id"], reminder["text"])
        return due
