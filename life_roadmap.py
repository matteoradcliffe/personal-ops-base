"""Local phases, goals, and progress for the Long-Term Plan."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import os
import re
import sqlite3

CATEGORIES = ("career", "family", "military", "finance", "travel", "entrepreneurship", "personal-development")
STATUSES = ("confirmed", "active", "aspiration", "conditional")
MAX_ROADMAP_TITLE = 200
MAX_ROADMAP_NOTES = 8_000

_MAX_ID = 2**63 - 1
_TARGET = re.compile(r"[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?")
_STALE = "This roadmap item changed since you opened it. Reload before saving."


@dataclass(frozen=True, slots=True)
class Phase:
    id: int
    title: str
    start_year: int
    end_year: int | None
    age_start: int | None
    age_end: int | None
    notes: str
    revision: int = 0


@dataclass(frozen=True, slots=True)
class Milestone:
    id: int
    phase_id: int
    title: str
    category: str
    status: str
    target: str
    notes: str
    completed: bool
    revision: int = 0


@dataclass(frozen=True, slots=True)
class Overview:
    core_priorities: str = ""
    career_preferences: str = ""
    current_phase_id: int | None = None
    revision: int = 0


_SCHEMA = (
    """
    CREATE TABLE phases (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        start_year INTEGER NOT NULL,
        end_year INTEGER,
        age_start INTEGER,
        age_end INTEGER,
        notes TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE overview (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        core_priorities TEXT NOT NULL,
        career_preferences TEXT NOT NULL,
        current_phase_id INTEGER REFERENCES phases(id),
        revision INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE milestones (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        phase_id INTEGER NOT NULL REFERENCES phases(id),
        title TEXT NOT NULL,
        category TEXT NOT NULL,
        status TEXT NOT NULL,
        target TEXT NOT NULL,
        notes TEXT NOT NULL,
        completed INTEGER NOT NULL CHECK (completed IN (0, 1)),
        revision INTEGER NOT NULL DEFAULT 0
    )
    """,
    "CREATE INDEX milestones_by_phase ON milestones (phase_id, id)",
)


def _text(value: str, label: str, limit: int, *, required: bool = False) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError(f"Enter valid {label.lower()}.")
    value = value.strip()
    if required and (not value or "\n" in value or "\r" in value):
        raise ValueError(f"Enter a one-line {label.lower()}.")
    if len(value) > limit:
        raise ValueError(f"{label} must be at most {limit:,} characters.")
    return value


def _validate_int(value: int, low: int, high: int, message: str) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(message)


def _target(value: str) -> str:
    if isinstance(value, str):
        value = value.strip()
        if value == "":
            return value
        if _TARGET.fullmatch(value):
            parts = [int(part) for part in value.split("-")]
            try:
                date(*(parts + [1] * (3 - len(parts))))
            except ValueError:
                pass
            else:
                return value
    raise ValueError("Enter a valid target in YYYY, YYYY-MM, or YYYY-MM-DD format.")


def _phase_fields(phase: Phase) -> tuple[str, int, int | None, int | None, int | None, str]:
    _validate_int(phase.start_year, 1, 9999, "Start year must be between 1 and 9999.")
    if phase.end_year is not None:
        _validate_int(phase.end_year, phase.start_year, 9999, "End year must be in or after the start year.")
    if phase.age_start is not None:
        _validate_int(phase.age_start, 0, 150, "Starting age must be between 0 and 150.")
    if phase.age_end is not None:
        if phase.age_start is None:
            raise ValueError("Enter a starting age before entering an ending age.")
        _validate_int(phase.age_end, phase.age_start, 150, "Ending age must be at least the starting age and at most 150.")
    return (
        _text(phase.title, "Phase title", MAX_ROADMAP_TITLE, required=True),
        phase.start_year, phase.end_year, phase.age_start, phase.age_end,
        _text(phase.notes, "Phase notes", MAX_ROADMAP_NOTES),
    )


def _overview_fields(overview: Overview) -> tuple[str, str, int | None]:
    if overview.current_phase_id is not None:
        _validate_int(overview.current_phase_id, 1, _MAX_ID, "Choose an existing current phase.")
    return (
        _text(overview.core_priorities, "Core priorities", MAX_ROADMAP_NOTES),
        _text(overview.career_preferences, "Career preferences", MAX_ROADMAP_NOTES),
        overview.current_phase_id,
    )


def _milestone_fields(milestone: Milestone) -> tuple[int, str, str, str, str, str]:
    _validate_int(milestone.phase_id, 1, _MAX_ID, "Choose an existing phase.")
    if milestone.category not in CATEGORIES:
        raise ValueError("Choose a valid milestone category.")
    if milestone.status not in STATUSES:
        raise ValueError("Choose a valid milestone status.")
    return (
        milestone.phase_id, _text(milestone.title, "Milestone title", MAX_ROADMAP_TITLE, required=True),
        milestone.category, milestone.status, _target(milestone.target),
        _text(milestone.notes, "Milestone notes", MAX_ROADMAP_NOTES),
    )


def _check_revision(revision: int) -> None:
    _validate_int(revision, 0, _MAX_ID - 1, _STALE)


class RoadmapStore:
    """Owner's life plan in a machine-private database."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _require_data_file(self) -> None:
        if self.path.is_symlink() or not self.path.is_file():
            raise ValueError("The Long-Term Plan storage must be a regular local file.")

    @contextmanager
    def _write(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            self._require_data_file()
        else:
            os.close(descriptor)

        with closing(sqlite3.connect(self.path, timeout=15)) as database, database:
            database.execute("PRAGMA foreign_keys = ON")
            database.execute("PRAGMA secure_delete = ON")
            database.execute("BEGIN IMMEDIATE")
            version = database.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in _SCHEMA:
                    database.execute(statement)
                database.execute("PRAGMA user_version = 1")
            elif version != 1:
                raise ValueError("This roadmap database requires a newer Personal Ops version.")
            yield database

    def read(self) -> tuple[Overview, tuple[Phase, ...], tuple[Milestone, ...]]:
        if not self.path.exists() and not self.path.is_symlink():
            return Overview(), (), ()
        self._require_data_file()
        database_uri = f"{self.path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(database_uri, uri=True, timeout=15)) as database, database:
            database.execute("BEGIN")
            version = database.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                return Overview(), (), ()
            if version != 1:
                raise ValueError("This roadmap database requires a newer Personal Ops version.")
            data = database.execute(
                "SELECT core_priorities, career_preferences, current_phase_id, revision FROM overview WHERE id = 1"
            ).fetchone()
            return (
                Overview(*data) if data else Overview(),
                tuple(Phase(*row) for row in database.execute(
                    """
                    SELECT id, title, start_year, end_year, age_start, age_end, notes, revision
                    FROM phases ORDER BY start_year, id
                    """
                )),
                tuple(Milestone(*row[:7], bool(row[7]), row[8]) for row in database.execute(
                    """
                    SELECT id, phase_id, title, category, status, target, notes, completed, revision
                    FROM milestones ORDER BY phase_id, id
                    """
                )),
            )

    def seed(self, overview: Overview, phases: Iterable[Phase], milestones: Iterable[Milestone]) -> bool:
        with self._write() as database:
            if database.execute("SELECT 1 FROM overview WHERE id = 1").fetchone():
                return False
            phase_ids = set()
            for phase in phases:
                _validate_int(phase.id, 1, _MAX_ID, "Choose a valid phase ID.")
                if phase.id in phase_ids:
                    raise ValueError("Give each phase a unique ID.")
                phase_ids.add(phase.id)
                database.execute(
                    """
                    INSERT INTO phases (id, title, start_year, end_year, age_start, age_end, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (phase.id, *_phase_fields(phase)),
                )
            overview_fields = _overview_fields(overview)
            if overview.current_phase_id is not None and overview.current_phase_id not in phase_ids:
                raise ValueError("Choose an existing current phase.")
            database.execute(
                "INSERT INTO overview (id, core_priorities, career_preferences, current_phase_id) VALUES (1, ?, ?, ?)",
                overview_fields,
            )
            for milestone in milestones:
                self._insert_milestone(database, milestone)
            return True

    def update_overview(self, overview: Overview) -> None:
        fields = _overview_fields(overview)
        _check_revision(overview.revision)
        with self._write() as database:
            if overview.current_phase_id is not None:
                self._require_phase(database, overview.current_phase_id)
            database.execute(
                """
                INSERT INTO overview (id, core_priorities, career_preferences) VALUES (1, '', '')
                ON CONFLICT (id) DO NOTHING
                """
            )
            changed = database.execute(
                """
                UPDATE overview SET core_priorities = ?, career_preferences = ?, current_phase_id = ?,
                    revision = revision + 1
                WHERE id = 1 AND revision = ?
                """,
                (*fields, overview.revision),
            )
            if changed.rowcount != 1:
                raise ValueError(_STALE)

    def add_phase(self, phase: Phase) -> int:
        fields = _phase_fields(phase)
        with self._write() as database:
            row = database.execute(
                """
                INSERT INTO phases (title, start_year, end_year, age_start, age_end, notes)
                VALUES (?, ?, ?, ?, ?, ?) RETURNING id
                """,
                fields,
            ).fetchone()
            return row[0]

    def update_phase(self, phase: Phase) -> None:
        fields = _phase_fields(phase)
        _validate_int(phase.id, 1, _MAX_ID, "Choose an existing phase.")
        _check_revision(phase.revision)
        with self._write() as database:
            changed = database.execute(
                """
                UPDATE phases SET title = ?, start_year = ?, end_year = ?, age_start = ?, age_end = ?, notes = ?,
                    revision = revision + 1
                WHERE id = ? AND revision = ?
                """,
                (*fields, phase.id, phase.revision),
            )
            if changed.rowcount != 1:
                raise ValueError(_STALE)

    def delete_phase(self, phase_id: int, revision: int) -> None:
        _validate_int(phase_id, 1, _MAX_ID, "Choose an existing phase.")
        _check_revision(revision)
        with self._write() as database:
            row = database.execute("SELECT revision FROM phases WHERE id = ?", (phase_id,)).fetchone()
            if row != (revision,):
                raise ValueError(_STALE)
            if database.execute("SELECT 1 FROM milestones WHERE phase_id = ? LIMIT 1", (phase_id,)).fetchone():
                raise ValueError("Move or remove this phase’s milestones first.")
            database.execute(
                "UPDATE overview SET current_phase_id = NULL, revision = revision + 1 WHERE current_phase_id = ?",
                (phase_id,),
            )
            database.execute("DELETE FROM phases WHERE id = ?", (phase_id,))

    def update_milestone(self, milestone: Milestone) -> None:
        fields = _milestone_fields(milestone)
        _validate_int(milestone.id, 1, _MAX_ID, "Choose an existing milestone.")
        _check_revision(milestone.revision)
        with self._write() as database:
            self._require_phase(database, milestone.phase_id)
            changed = database.execute(
                """
                UPDATE milestones SET phase_id = ?, title = ?, category = ?, status = ?, target = ?, notes = ?,
                    revision = revision + 1
                WHERE id = ? AND revision = ?
                """,
                (*fields, milestone.id, milestone.revision),
            )
            if changed.rowcount != 1:
                raise ValueError(_STALE)

    def add_milestone(self, milestone: Milestone) -> int:
        with self._write() as database:
            return self._insert_milestone(database, milestone)

    @staticmethod
    def _insert_milestone(database: sqlite3.Connection, milestone: Milestone) -> int:
        fields = _milestone_fields(milestone)
        if type(milestone.completed) is not bool:
            raise ValueError("Choose whether the milestone is complete.")
        RoadmapStore._require_phase(database, milestone.phase_id)
        row = database.execute(
            """
            INSERT INTO milestones (phase_id, title, category, status, target, notes, completed)
            VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id
            """,
            (*fields, milestone.completed),
        ).fetchone()
        return row[0]

    @staticmethod
    def _require_phase(database: sqlite3.Connection, phase_id: int) -> None:
        if not database.execute("SELECT 1 FROM phases WHERE id = ?", (phase_id,)).fetchone():
            raise ValueError("Choose an existing phase.")

    def delete_milestone(self, milestone_id: int, revision: int) -> int:
        _validate_int(milestone_id, 1, _MAX_ID, "Choose an existing milestone.")
        _check_revision(revision)
        with self._write() as database:
            row = database.execute(
                "DELETE FROM milestones WHERE id = ? AND revision = ? RETURNING phase_id", (milestone_id, revision)
            ).fetchone()
            if row is None:
                raise ValueError(_STALE)
            return row[0]

    def set_completed(self, milestone_id: int, revision: int, completed: bool) -> int:
        _validate_int(milestone_id, 1, _MAX_ID, "Choose an existing milestone.")
        _check_revision(revision)
        if type(completed) is not bool:
            raise ValueError("Choose whether the milestone is complete.")
        with self._write() as database:
            row = database.execute(
                "UPDATE milestones SET completed = ?, revision = revision + 1 WHERE id = ? AND revision = ? RETURNING phase_id",
                (completed, milestone_id, revision),
            ).fetchone()
            if row is None:
                raise ValueError(_STALE)
            return row[0]
