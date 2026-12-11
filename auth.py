"""Local owner account and expiring browser sessions."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from hashlib import pbkdf2_hmac
from pathlib import Path
from threading import RLock
from time import monotonic
import hmac
import os
import secrets
import sqlite3


SESSION_COOKIE = "personal_ops_session"
SESSION_MAX_AGE_SECONDS = 12 * 60 * 60
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 1024
_HASH_VERSION = 1
_HASH_ITERATIONS = 600_000
_SALT_BYTES = 16
_DIGEST_BYTES = 32
_MAX_SESSIONS = 128
_MAX_LOGIN_CLIENTS = 64
_LOGIN_FAILURE_LIMIT = 5
_FAILURE_WINDOW_SECONDS = 120
_COOLDOWN_SECONDS = 15


@dataclass
class _BrowserSession:
    csrf: str
    expires_at: float


@dataclass
class _LoginFailures:
    count: int
    expires_at: float


def _password_digest(password: bytes, salt: bytes) -> bytes:
    return pbkdf2_hmac("sha256", password, salt, _HASH_ITERATIONS, dklen=_DIGEST_BYTES)


class OwnerAuth:
    """Store one owner password locally and keep signed-in sessions in memory."""

    def __init__(self, directory: Path) -> None:
        self._path = directory / "owner.sqlite3"
        self._sessions: dict[str, _BrowserSession] = {}
        self._failures: dict[str, _LoginFailures] = {}
        self._lock = RLock()

    @property
    def is_initialized(self) -> bool:
        return self._credentials() is not None

    def initialize(self, password: str) -> None:
        password_bytes = password.encode()
        if (
            len(password.strip()) < MIN_PASSWORD_LENGTH
            or len(password_bytes) > MAX_PASSWORD_BYTES
        ):
            raise ValueError(
                f"Use at least {MIN_PASSWORD_LENGTH} characters and at most "
                f"{MAX_PASSWORD_BYTES} UTF-8 bytes for the owner password."
            )
        if self.is_initialized:
            raise ValueError("An owner password is already configured.")

        salt = secrets.token_bytes(_SALT_BYTES)
        digest = _password_digest(password_bytes, salt)
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            self._require_account_file()
        else:
            os.close(descriptor)

        try:
            with closing(sqlite3.connect(self._path, timeout=5)) as connection, connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS owner_credentials (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        version INTEGER NOT NULL,
                        salt BLOB NOT NULL,
                        digest BLOB NOT NULL
                    )
                    """
                )
                inserted = connection.execute(
                    """
                    INSERT INTO owner_credentials (id, version, salt, digest)
                    VALUES (1, ?, ?, ?)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (_HASH_VERSION, salt, digest),
                )
                if inserted.rowcount != 1:
                    raise ValueError("An owner password is already configured.")
        except sqlite3.DatabaseError as exc:
            raise ValueError("The local owner account could not be saved.") from exc

    def login(self, password: str, client_key: str) -> str | None:
        with self._lock:
            now = monotonic()
            self._failures = {
                key: failure for key, failure in self._failures.items()
                if failure.expires_at > now
            }
            failure = self._failures.get(client_key)
            if failure is not None and failure.count >= _LOGIN_FAILURE_LIMIT:
                return None

            credentials = self._credentials()
            if credentials is None:
                return None
            salt, expected = credentials
            password_bytes = password.encode()
            if len(password_bytes) <= MAX_PASSWORD_BYTES and hmac.compare_digest(
                expected, _password_digest(password_bytes, salt)
            ):
                self._failures.pop(client_key, None)
                self._sessions = {
                    key: session for key, session in self._sessions.items()
                    if session.expires_at > now
                }
                if len(self._sessions) >= _MAX_SESSIONS:
                    self._sessions.pop(next(iter(self._sessions)))
                token = secrets.token_urlsafe(32)
                self._sessions[token] = _BrowserSession(
                    csrf=secrets.token_urlsafe(32), expires_at=now + SESSION_MAX_AGE_SECONDS
                )
                return token

            if failure is None and len(self._failures) >= _MAX_LOGIN_CLIENTS:
                self._failures.pop(next(iter(self._failures)))
            count = failure.count + 1 if failure is not None else 1
            if count >= _LOGIN_FAILURE_LIMIT:
                expires_at = now + _COOLDOWN_SECONDS
            else:
                expires_at = failure.expires_at if failure is not None else now + _FAILURE_WINDOW_SECONDS
            self._failures[client_key] = _LoginFailures(count, expires_at)
            return None

    def session(self, token: str | None) -> str | None:
        if token is None:
            return None
        with self._lock:
            session = self._sessions.get(token)
            if session is None:
                return None
            if session.expires_at <= monotonic():
                del self._sessions[token]
                return None
            return session.csrf

    def logout(self, token: str | None) -> None:
        if token is not None:
            with self._lock:
                self._sessions.pop(token, None)

    def _require_account_file(self) -> None:
        if self._path.is_symlink() or not self._path.is_file():
            raise ValueError("The local owner account must be a regular file.")

    def _credentials(self) -> tuple[bytes, bytes] | None:
        if not self._path.exists() and not self._path.is_symlink():
            return None
        self._require_account_file()
        uri = self._path.absolute().as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
                table = connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'owner_credentials'"
                ).fetchone()
                if table is None:
                    return None
                credentials = connection.execute(
                    "SELECT version, salt, digest FROM owner_credentials WHERE id = 1"
                ).fetchone()
        except sqlite3.DatabaseError as exc:
            raise ValueError("The local owner account could not be read.") from exc

        if credentials is None:
            return None
        version, salt, digest = credentials
        if (
            version != _HASH_VERSION
            or not isinstance(salt, bytes)
            or len(salt) != _SALT_BYTES
            or not isinstance(digest, bytes)
            or len(digest) != _DIGEST_BYTES
        ):
            raise ValueError("The local owner account has an unsupported format.")
        return salt, digest
