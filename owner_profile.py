"""Private dashboard preferences, daily mood, and a normalized owner photo."""

from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path
import os
import sqlite3
import warnings

from PIL import Image, ImageOps


THEME_OPTIONS = (("system", "System"), ("light", "Light"), ("dark", "Dark"))
ACCENT_OPTIONS = (("clay", "Clay"), ("forest", "Forest"), ("blue", "Blue"))
MOOD_OPTIONS = (
    ("🎯", "Focused"),
    ("😊", "Happy"),
    ("😌", "Calm"),
    ("⚡", "Energized"),
    ("😴", "Tired"),
    ("😔", "Sad"),
    ("😤", "Frustrated"),
)
AVATAR_MEDIA_TYPE = "image/png"
AVATAR_FORMATS = {"image/jpeg": "JPEG", "image/png": "PNG"}
MAX_DISPLAY_NAME_LENGTH = 80
MAX_AVATAR_BYTES = 10 * 1024 * 1024
_MAX_AVATAR_PIXELS = 25_000_000
_MAX_AVATAR_DIMENSION = 384
_SCHEMA_VERSION = 1
_THEMES = dict(THEME_OPTIONS)
_ACCENTS = dict(ACCENT_OPTIONS)
_MOODS = dict(MOOD_OPTIONS)


@dataclass(frozen=True, slots=True)
class Profile:
    display_name: str = ""
    theme: str = "system"
    accent: str = "clay"
    mood: str = ""
    has_avatar: bool = False

    @property
    def mood_label(self) -> str:
        return _MOODS.get(self.mood, "")

    @property
    def initials(self) -> str:
        words = self.display_name.split()
        if not words:
            return "PO"
        return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()


class ProfileStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @staticmethod
    def _today() -> str:
        return date.today().isoformat()

    def _fetchone(self, statement: str):
        if not self.path.exists() and not self.path.is_symlink():
            return None
        self._require_profile_file()
        uri = self.path.absolute().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            if self._schema_version(connection) == 0:
                return None
            return connection.execute(statement).fetchone()

    @contextmanager
    def _write(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            self._require_profile_file()
        else:
            os.close(descriptor)

        with closing(sqlite3.connect(self.path, timeout=5)) as connection, connection:
            connection.execute("PRAGMA secure_delete = ON")
            connection.execute("BEGIN IMMEDIATE")
            if self._schema_version(connection) == 0:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS owner_profile (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        display_name TEXT NOT NULL DEFAULT '',
                        theme TEXT NOT NULL DEFAULT 'system',
                        accent TEXT NOT NULL DEFAULT 'clay',
                        mood TEXT NOT NULL DEFAULT '',
                        mood_date TEXT NOT NULL DEFAULT '',
                        avatar BLOB
                    )
                    """
                )
                connection.execute("INSERT OR IGNORE INTO owner_profile (id) VALUES (1)")
                connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
            yield connection

    def _require_profile_file(self) -> None:
        if self.path.is_symlink() or not self.path.is_file():
            raise ValueError("The local profile database must be a regular file.")

    @staticmethod
    def _schema_version(connection: sqlite3.Connection) -> int:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version not in (0, _SCHEMA_VERSION):
            raise ValueError("The local profile database has an unsupported format.")
        return version

    def get(self) -> Profile:
        row = self._fetchone(
            """
            SELECT display_name, theme, accent, mood, mood_date, avatar IS NOT NULL
            FROM owner_profile WHERE id = 1
            """
        )
        if row is None:
            return Profile()
        name, theme, accent, mood, mood_date, has_avatar = row
        return Profile(name, theme, accent, mood if mood_date == self._today() else "", bool(has_avatar))

    def update_preferences(self, display_name: str, theme: str, accent: str) -> None:
        name = " ".join(display_name.split())
        if len(name) > MAX_DISPLAY_NAME_LENGTH:
            raise ValueError(f"Keep the display name to {MAX_DISPLAY_NAME_LENGTH} characters or fewer.")
        if theme not in _THEMES:
            raise ValueError("Choose a theme from the list.")
        if accent not in _ACCENTS:
            raise ValueError("Choose an accent color from the list.")
        with self._write() as connection:
            connection.execute(
                "UPDATE owner_profile SET display_name = ?, theme = ?, accent = ? WHERE id = 1",
                (name, theme, accent),
            )

    def set_mood(self, mood: str) -> None:
        if mood and mood not in _MOODS:
            raise ValueError("Choose a mood from the list.")
        with self._write() as connection:
            connection.execute(
                "UPDATE owner_profile SET mood = ?, mood_date = ? WHERE id = 1",
                (mood, self._today() if mood else ""),
            )

    def read_avatar(self) -> bytes | None:
        row = self._fetchone("SELECT avatar FROM owner_profile WHERE id = 1")
        return row[0] if row else None

    def set_avatar(self, media_type: str, content: bytes) -> None:
        avatar = _normalize_avatar(media_type, content)
        with self._write() as connection:
            connection.execute("UPDATE owner_profile SET avatar = ? WHERE id = 1", (avatar,))

    def remove_avatar(self) -> None:
        if self.path.exists():
            with self._write() as connection:
                connection.execute("UPDATE owner_profile SET avatar = NULL WHERE id = 1")


def _normalize_avatar(media_type: str, content: bytes) -> bytes:
    if media_type not in AVATAR_FORMATS:
        raise ValueError("Choose a JPEG or PNG photo.")
    if len(content) > MAX_AVATAR_BYTES:
        raise ValueError("Choose a photo that is 10 MB or smaller.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(content), formats=[AVATAR_FORMATS[media_type]]) as image:
                if image.width * image.height > _MAX_AVATAR_PIXELS:
                    raise ValueError("Choose a photo with 25 megapixels or fewer.")
                if getattr(image, "is_animated", False):
                    raise ValueError("Choose a still photo.")
                with ImageOps.exif_transpose(image) as oriented:
                    oriented.thumbnail((_MAX_AVATAR_DIMENSION, _MAX_AVATAR_DIMENSION), Image.Resampling.LANCZOS)
                    mode = "RGBA" if "A" in oriented.getbands() or "transparency" in oriented.info else "RGB"
                    with Image.new(mode, oriented.size) as normalized, oriented.convert(mode) as pixels, BytesIO() as output:
                        normalized.paste(pixels)
                        normalized.save(output, format="PNG")
                        return output.getvalue()
    except (OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("Choose a valid JPEG or PNG photo.") from exc
