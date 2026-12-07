from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
import json
from pathlib import Path
import sqlite3
from threading import RLock
from uuid import uuid4
from zoneinfo import ZoneInfo


def typed_date(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(value, pattern).date().isoformat()
        except ValueError:
            pass
    raise ValueError("Enter a valid date as MM/DD/YYYY or YYYY-MM-DD")


def typed_time(value: str) -> str:
    value = " ".join(value.strip().upper().split())
    if not value:
        return ""
    for pattern in ("%H:%M", "%I:%M %p", "%I:%M%p", "%I %p", "%I%p"):
        try:
            return datetime.strptime(value, pattern).strftime("%H:%M")
        except ValueError:
            pass
    raise ValueError("Enter a valid time such as 2:30 PM or 14:30")


def typed_deadline(raw_date: str, raw_time: str = "") -> str:
    day, clock = typed_date(raw_date), typed_time(raw_time)
    if clock and not day:
        raise ValueError("Add a date before entering a time")
    return f"{day}T{clock}" if clock else day


@dataclass(frozen=True, slots=True)
class PersonalTodo:
    todo_id: str
    title: str
    due_at: str = ""
    notes: str = ""
    completed: bool = False
    reminder_choice: str = "none"
    reminder_at: str = ""
    reminder_revision: str = ""
    reminder_sent_at: str = ""
    reminder_claim: str = ""
    reminder_claim_until: str = ""

    @property
    def due_date_input(self) -> str:
        return self.due_at[:10]

    @property
    def due_time_input(self) -> str:
        return self.due_at[11:16]

class PersonalTodoStore:
    """Small atomic JSON store for user-managed dashboard priorities."""

    def __init__(self, path: Path, timezone_name: str = "UTC") -> None:
        self.path = path
        self.timezone = ZoneInfo(timezone_name)
        self._lock = RLock()

    @contextmanager
    def _transaction(self):
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Portable cross-process lock shared by the dashboard and Discord bot.
            with closing(sqlite3.connect(str(self.path) + ".lock.sqlite", timeout=15)) as connection:
                with connection:
                    connection.execute("BEGIN IMMEDIATE")
                    yield

    def list(self) -> tuple[PersonalTodo, ...]:
        with self._transaction():
            items = self._read()
        return tuple(sorted(items, key=self._sort_key))

    def create(self, title: str, *, due_at: str = "", notes: str = "",
               reminder_choice: str = "none", reminder_at: str = "") -> PersonalTodo:
        due = self._due(due_at)
        reminder = self._reminder(due, reminder_choice, reminder_at)
        item = PersonalTodo(uuid4().hex, self._title(title), due, notes.strip(),
                            reminder_choice=reminder_choice, reminder_at=reminder,
                            reminder_revision=uuid4().hex if reminder else "")
        with self._transaction():
            items = self._read()
            items.append(item)
            self._write(items)
        return item

    def update(self, todo_id: str, *, title: str, due_at: str = "", notes: str = "",
               reminder_choice: str = "none", reminder_at: str = "") -> None:
        due = self._due(due_at)
        reminder = self._reminder(due, reminder_choice, reminder_at)
        with self._transaction():
            items = self._read()
            index = self._find(items, todo_id)
            current = items[index]
            changed = (due, reminder) != (current.due_at, current.reminder_at)
            items[index] = replace(
                current, title=self._title(title), due_at=due, notes=notes.strip(),
                reminder_choice=reminder_choice, reminder_at=reminder,
                reminder_revision=uuid4().hex if changed else current.reminder_revision,
                reminder_sent_at="" if changed else current.reminder_sent_at,
                reminder_claim="" if changed else current.reminder_claim,
                reminder_claim_until="" if changed else current.reminder_claim_until,
            )
            self._write(items)

    def toggle(self, todo_id: str) -> None:
        with self._transaction():
            items = self._read()
            index = self._find(items, todo_id)
            current = items[index]
            items[index] = replace(current, completed=not current.completed)
            self._write(items)

    def delete(self, todo_id: str) -> None:
        with self._transaction():
            items = self._read()
            del items[self._find(items, todo_id)]
            self._write(items)

    def claim_due_reminders(self, now: datetime) -> tuple[PersonalTodo, ...]:
        """Claim pending reminders; catch up after an offline period."""
        claimed = []
        with self._transaction():
            items = self._read()
            for index, item in enumerate(items):
                if item.completed or not item.reminder_at or item.reminder_sent_at:
                    continue
                if self._local(item.reminder_at).astimezone(UTC) > now.astimezone(UTC):
                    continue
                if item.reminder_claim_until and datetime.fromisoformat(item.reminder_claim_until) > now:
                    continue
                item = replace(item, reminder_claim=uuid4().hex,
                               reminder_claim_until=(now.astimezone(UTC) + timedelta(minutes=5)).isoformat())
                items[index] = item
                claimed.append(item)
            if claimed:
                self._write(items)
        return tuple(claimed)

    def reminder_is_current(self, claimed: PersonalTodo) -> bool:
        with self._transaction():
            return any(item.todo_id == claimed.todo_id and not item.completed
                       and item.reminder_revision == claimed.reminder_revision
                       and item.reminder_claim == claimed.reminder_claim
                       for item in self._read())

    def finish_reminder(self, claimed: PersonalTodo, sent_at: datetime | None) -> None:
        with self._transaction():
            items = self._read()
            for index, item in enumerate(items):
                if (item.todo_id, item.reminder_revision, item.reminder_claim) == (
                    claimed.todo_id, claimed.reminder_revision, claimed.reminder_claim
                ):
                    items[index] = replace(item, reminder_claim="", reminder_claim_until="",
                                           reminder_sent_at=sent_at.isoformat() if sent_at else "")
                    self._write(items)
                    break

    def _local(self, value: str) -> datetime:
        naive = datetime.fromisoformat(value)
        if naive.tzinfo is not None:
            return naive.astimezone(self.timezone)
        local = naive.replace(tzinfo=self.timezone)
        if local.astimezone(UTC).astimezone(self.timezone).replace(tzinfo=None) != naive:
            raise ValueError("That time does not exist because of daylight saving time; choose another time")
        return local

    def _reminder(self, due: str, choice: str, custom: str) -> str:
        if choice not in {"none", "default", "1", "2", "8", "24", "48", "custom"}:
            raise ValueError("Choose a valid Discord reminder")
        if choice == "none":
            return ""
        if not due:
            if choice == "default":
                return ""
            raise ValueError("A Discord reminder needs a due date")
        if choice == "custom":
            reminder = self._due(custom)
            if "T" not in reminder:
                raise ValueError("Choose both a date and time for the Discord reminder")
            return reminder
        # A date-only deadline has no invented due time. Its reminder uses 9 AM.
        if "T" not in due:
            morning = datetime.combine(date.fromisoformat(due), time(9))
            if choice != "default":
                morning -= timedelta(hours=int(choice))
            return morning.isoformat(timespec="minutes")
        hours = 8 if choice == "default" else int(choice)
        reminder = (self._local(due).astimezone(UTC) - timedelta(hours=hours)).astimezone(self.timezone)
        # Keep the offset so the repeated hour when clocks fall back stays exact.
        return reminder.isoformat(timespec="minutes")

    def _read(self) -> list[PersonalTodo]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("Saved priorities could not be read") from exc
        if not isinstance(payload, list):
            raise ValueError("Saved priorities have an invalid format")
        return [PersonalTodo(**item) for item in payload if isinstance(item, dict)]

    def _write(self, items: list[PersonalTodo]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps([asdict(item) for item in items], indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        temporary.replace(self.path)

    @staticmethod
    def _find(items: list[PersonalTodo], todo_id: str) -> int:
        for index, item in enumerate(items):
            if item.todo_id == todo_id:
                return index
        raise LookupError("Priority not found")

    @staticmethod
    def _title(value: str) -> str:
        title = " ".join(value.split()).strip()
        if not title:
            raise ValueError("Task is required")
        if len(title) > 180:
            raise ValueError("Task must be 180 characters or fewer")
        return title

    def _due(self, value: str) -> str:
        due_at = value.strip()
        if due_at:
            if "T" not in due_at:
                return typed_date(due_at)
            try:
                parsed = datetime.fromisoformat(due_at)
                if parsed.tzinfo is not None:
                    raise ValueError
                due_at = parsed.isoformat(timespec="minutes")
                self._local(due_at)
            except ValueError as exc:
                raise ValueError("Due date and time must be valid in your local timezone") from exc
        return due_at

    @staticmethod
    def _sort_key(item: PersonalTodo) -> tuple[bool, str, str]:
        return item.completed, item.due_at or "9999-12-31T23:59", item.title.casefold()


__all__ = ["PersonalTodo", "PersonalTodoStore", "typed_deadline"]
