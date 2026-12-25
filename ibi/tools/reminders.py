"""Reminder tools backed by SQLite, with lightweight natural-language due-date parsing."""

from __future__ import annotations

import datetime as _dt
import re
from typing import Any

from ..core.tools import ToolContext, ToolRegistry, ToolSpec


class ReminderError(RuntimeError):
    """A reminder operation failed."""


_TIME_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?\b", re.I)
_IN_RE = re.compile(r"\bin\s+(\d+)\s*(minutes?|mins?|hours?|hrs?|days?)\b", re.I)
_DAY_WORDS = (("tomorrow", 1, 9), ("tonight", 0, 20), ("today", 0, 9))


def _parse_clock(text: str, *, allow_bare: bool) -> tuple[int, int] | None:
    for match in _TIME_RE.finditer(text):
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        suffix = (match.group(3) or "").lower().replace(".", "")
        if minute > 59:
            continue
        if suffix:
            if not 1 <= hour <= 12:
                continue
            if suffix == "pm" and hour != 12:
                hour += 12
            if suffix == "am" and hour == 12:
                hour = 0
            return hour, minute
        if match.group(2) is not None:
            if hour <= 23:
                return hour, minute
            continue
        if allow_bare and 0 <= hour <= 23:
            return hour, 0
    return None


def parse_due(text: str, now: _dt.datetime | None = None) -> str | None:
    """Parse a due expression into an ISO-8601 UTC timestamp, or None if not understood.

    Supports ISO dates/times, "in 10 minutes", "in 2 hours", "tomorrow 9am",
    "today at 18:30", "tonight", "noon", "midnight", "at 7pm", "2026-12-31 14:00".
    """
    raw = re.sub(r"\s+", " ", str(text or "")).strip()
    if not raw:
        return None
    local_tz = (now.tzinfo if now is not None and now.tzinfo is not None else None) or _dt.datetime.now().astimezone().tzinfo
    base = now.astimezone(local_tz) if now is not None else _dt.datetime.now(local_tz)
    utc = _dt.timezone.utc

    for candidate in (raw, raw.replace("Z", "+00:00")):
        try:
            dt = _dt.datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=local_tz)
        return dt.astimezone(utc).isoformat(timespec="seconds")
    try:
        date_only = _dt.date.fromisoformat(raw)
        dt = _dt.datetime(date_only.year, date_only.month, date_only.day, 9, 0, tzinfo=local_tz)
        return dt.astimezone(utc).isoformat(timespec="seconds")
    except ValueError:
        pass

    low = raw.lower()
    rel = _IN_RE.search(low)
    if rel:
        amount = int(rel.group(1))
        unit = rel.group(2)
        if unit.startswith("min"):
            delta = _dt.timedelta(minutes=amount)
        elif unit.startswith("h"):
            delta = _dt.timedelta(hours=amount)
        else:
            delta = _dt.timedelta(days=amount)
        return (base + delta).astimezone(utc).isoformat(timespec="seconds")

    rest = low
    day: _dt.date | None = None
    default_hour = 9
    for word, offset, hour in _DAY_WORDS:
        if re.search(rf"\b{word}\b", rest):
            day = base.date() + _dt.timedelta(days=offset)
            default_hour = hour
            rest = re.sub(rf"\b{word}\b", " ", rest)
            break

    hour: int | None = None
    minute = 0
    if re.search(r"\b(?:noon|midday)\b", rest):
        hour = 12
        rest = re.sub(r"\b(?:noon|midday)\b", " ", rest)
    elif re.search(r"\bmidnight\b", rest):
        hour, minute = 0, 0
        rest = re.sub(r"\bmidnight\b", " ", rest)
    else:
        clock = _parse_clock(rest, allow_bare=day is not None)
        if clock is not None:
            hour, minute = clock
        elif day is not None:
            hour = default_hour

    if hour is None:
        return None
    target_day = day or base.date()
    dt = _dt.datetime(target_day.year, target_day.month, target_day.day, hour, minute, tzinfo=local_tz)
    if day is None and dt <= base:
        dt += _dt.timedelta(days=1)
    return dt.astimezone(utc).isoformat(timespec="seconds")


def format_due(due_at: str | None, fallback: str = "") -> str:
    if not due_at:
        return fallback
    try:
        dt = _dt.datetime.fromisoformat(due_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        return dt.astimezone().strftime("%a %d %b %Y, %H:%M")
    except ValueError:
        return fallback or due_at


def _add(args: dict[str, Any], ctx: ToolContext) -> str:
    text = str(args.get("text") or "").strip()
    if not text:
        raise ReminderError("Reminder text is required.")
    due_text = str(args.get("due") or "").strip()
    due_at = parse_due(due_text) if due_text else None
    reminder = ctx.db.add_reminder(text, due_at, due_text=due_text if due_at is None else "")
    when = format_due(due_at, due_text) if (due_at or due_text) else ""
    suffix = f" (due {when})" if when else ""
    return f"Reminder #{reminder['id']} saved: {text}{suffix}"


def _list(args: dict[str, Any], ctx: ToolContext) -> str:
    include_done = bool(args.get("include_done"))
    rows = ctx.db.list_reminders(include_done=include_done)
    if not rows:
        return "No reminders."
    lines = []
    for row in rows:
        status = "done" if row["done"] else "open"
        when = format_due(row["due_at"], row["due_text"]) if (row["due_at"] or row["due_text"]) else "no due date"
        lines.append(f"#{row['id']} [{status}] {row['text']} — {when}")
    return "\n".join(lines)


def _complete(args: dict[str, Any], ctx: ToolContext) -> str:
    reminder_id = args.get("id")
    if not isinstance(reminder_id, int):
        raise ReminderError("A numeric reminder id is required.")
    row = ctx.db.complete_reminder(reminder_id)
    if not row:
        raise ReminderError(f"Reminder #{reminder_id} was not found.")
    saved = ctx.db.get_reminder(reminder_id) or {}
    return f"Reminder #{reminder_id} marked as done: {saved.get('text', '')}"


def register(registry: ToolRegistry) -> None:
    registry.register(
        ToolSpec(
            name="reminders_add",
            description="Save a reminder. 'due' accepts ISO dates/times or phrases like 'tomorrow 9am', 'in 30 minutes', 'tonight'.",
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "maxLength": 500},
                    "due": {"type": "string", "maxLength": 120},
                },
                "required": ["text"],
            },
            handler=_add,
            category="reminders",
            risk="safe",
            keywords=("remind", "reminder", "remember", "alert", "todo", "task", "later", "schedule"),
        )
    )
    registry.register(
        ToolSpec(
            name="reminders_list",
            description="List saved reminders, optionally including completed ones.",
            parameters={
                "type": "object",
                "properties": {"include_done": {"type": "boolean"}},
            },
            handler=_list,
            category="reminders",
            risk="safe",
            keywords=("reminders", "list", "todos", "tasks", "upcoming"),
        )
    )
    registry.register(
        ToolSpec(
            name="reminders_complete",
            description="Mark a reminder as done by its numeric id.",
            parameters={
                "type": "object",
                "properties": {"id": {"type": "integer", "minimum": 1}},
                "required": ["id"],
            },
            handler=_complete,
            category="reminders",
            risk="safe",
            keywords=("complete", "done", "finish", "reminder", "remove", "tick"),
        )
    )
