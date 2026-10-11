"""
Local authentication service: password login + session tokens.

See openspec/changes/enhancement-secure-auth-system/design.md for the threat
model (T1-T7 referenced below).
"""

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
import json

from .models import User, UserCreate, Session, LoginResponse
from .pin import hash_pin, verify_stored_pin
import sqlite3

from .password import hash_password, verify_password, password_problem, normalize_name, name_key
from app.database.db import get_db


class AuthService:
    """Simple local auth service"""

    SESSION_DURATION_DAYS = 7

    class NameTaken(Exception):
        pass

    class WeakPassword(Exception):
        pass

    MAX_LOGIN_ATTEMPTS = 5
    LOGIN_LOCKOUT = timedelta(minutes=1)        # first lockout
    LOGIN_LOCKOUT_MAX = timedelta(hours=1)      # cap: a name-knower can delay, never lock out for good

    @staticmethod
    def _row_to_user(row) -> User:
        return User(
            id=row[0],
            name=row[1],
            email=row[2],
            created_at=datetime.fromisoformat(row[3]),
            last_login=datetime.fromisoformat(row[4]) if row[4] else None,
            settings=json.loads(row[5]) if row[5] else {}
        )

    async def register(self, user_data: UserCreate) -> LoginResponse:
        """Create a new account with a password (T1). Never logs into an existing one."""
        problem = password_problem(user_data.password)
        if problem:
            raise AuthService.WeakPassword(problem)

        name = normalize_name(user_data.name)
        if not name:
            raise AuthService.WeakPassword("Name cannot be empty")
        db = await get_db()
        user_id = f"user:{uuid.uuid4()}"
        now = datetime.now(timezone.utc).isoformat()
        # Legacy accounts without a key (not yet backfilled, or ambiguous)
        # still own their name: nobody may register it and pose as them.
        key = name_key(name)
        cursor = await db.execute("SELECT name FROM users WHERE name_key IS NULL")
        if any(name_key(r[0]) == key for r in await cursor.fetchall()):
            raise AuthService.NameTaken(name)

        # Uniqueness is the database's job: the unique index on name_key makes
        # simultaneous registrations of one name fail atomically.
        try:
            await db.execute(
                """
                INSERT INTO users (id, name, email, created_at, last_login, settings, password_hash, name_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, name, user_data.email, now, now, '{}', hash_password(user_data.password), name_key(name))
            )
            await db.commit()
        except sqlite3.IntegrityError:
            raise AuthService.NameTaken(name)

        user = User(id=user_id, name=name, email=user_data.email,
                    created_at=datetime.fromisoformat(now), last_login=datetime.fromisoformat(now), settings={})
        session = await self._create_session(user.id)
        return LoginResponse(user=user, token=session.token, expires_at=session.expires_at)

    def _login_lockout_duration(self, lockouts: int) -> timedelta:
        return min(self.LOGIN_LOCKOUT * (2 ** (lockouts - 1)), self.LOGIN_LOCKOUT_MAX)

    async def login(self, name: str, password: str) -> Optional[LoginResponse]:
        """Password login. Returns None for any failure (unknown name, wrong
        password, locked, legacy account without a password) so callers give
        one generic answer (T4).

        Attempts are reserved atomically before the password is checked, and
        locks escalate but always expire (T2) — same scheme as the PIN.
        """
        db = await get_db()
        now = datetime.now(timezone.utc)

        cursor = await db.execute(
            "SELECT id, name, email, created_at, last_login, settings, password_hash, login_locked_until "
            "FROM users WHERE name_key = ?",
            (name_key(name),)
        )
        row = await cursor.fetchone()  # unique index: at most one
        if not row or not row[6]:
            verify_password(None, password)  # same work as a real check (T4, T6)
            return None

        user_id = row[0]
        if not await self._check_password_limited(user_id, password):
            return None

        await db.execute(
            "UPDATE users SET last_login = ? WHERE id = ?",
            (now.isoformat(), user_id),
        )
        await db.commit()
        await self.reset_pin_lockout(user_id)  # a full login re-proves identity (T5)

        user = self._row_to_user(row)
        session = await self._create_session(user.id)
        return LoginResponse(user=user, token=session.token, expires_at=session.expires_at)

    async def _check_password_limited(self, user_id: str, password: str) -> bool:
        """Verify a password under the attempt limit (T2). Used by login AND by
        set_password, so a stolen session cannot brute-force the password
        through the change-password endpoint either."""
        db = await get_db()
        now = datetime.now(timezone.utc)
        cursor = await db.execute(
            "SELECT password_hash, login_locked_until FROM users WHERE id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        if not row or not row[0]:
            verify_password(None, password)
            return False
        password_hash, locked_until = row
        if locked_until:
            if datetime.fromisoformat(locked_until) > now:
                verify_password(None, password)
                return False
            await db.execute(
                "UPDATE users SET login_failed_attempts = 0, login_locked_until = NULL "
                "WHERE id = ? AND login_locked_until = ?",
                (user_id, locked_until),
            )
            await db.commit()

        cursor = await db.execute(
            "UPDATE users SET login_failed_attempts = login_failed_attempts + 1 "
            "WHERE id = ? AND login_failed_attempts < ? AND login_locked_until IS NULL "
            "RETURNING login_failed_attempts",
            (user_id, self.MAX_LOGIN_ATTEMPTS),
        )
        reserved = await cursor.fetchone()
        await db.commit()
        if reserved is None:
            await self._apply_login_lockout(user_id, now)
            verify_password(None, password)
            return False

        if not verify_password(password_hash, password):
            if reserved[0] >= self.MAX_LOGIN_ATTEMPTS:
                await self._apply_login_lockout(user_id, now)
            return False

        await db.execute(
            "UPDATE users SET login_failed_attempts = 0, login_lockouts = 0 WHERE id = ?", (user_id,)
        )
        await db.commit()
        return True

    async def _apply_login_lockout(self, user_id: str, now: datetime) -> None:
        """Escalating, always-expiring login lock; guarded so a lock is counted once."""
        db = await get_db()
        cursor = await db.execute("SELECT login_lockouts FROM users WHERE id = ?", (user_id,))
        lockouts = ((await cursor.fetchone()) or (0,))[0] + 1
        await db.execute(
            "UPDATE users SET login_lockouts = ?, login_locked_until = ? "
            "WHERE id = ? AND login_locked_until IS NULL AND login_failed_attempts >= ?",
            (lockouts, (now + self._login_lockout_duration(lockouts)).isoformat(),
             user_id, self.MAX_LOGIN_ATTEMPTS),
        )
        await db.commit()

    async def has_password(self, user_id: str) -> bool:
        db = await get_db()
        cursor = await db.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,))
        row = await cursor.fetchone()
        return bool(row and row[0])

    async def set_password(self, user_id: str, new_password: str, current_password: Optional[str],
                           keep_token: str) -> None:
        """Set or change the caller's password.

        A legacy account (no password yet) sets one from the session it holds
        (T6). Changing an existing password needs the current one, and every
        other session is revoked (T5).
        """
        problem = password_problem(new_password)
        if problem:
            raise AuthService.WeakPassword(problem)
        db = await get_db()
        if await self.has_password(user_id):
            if not await self._check_password_limited(user_id, current_password or ""):
                raise PermissionError("Current password is incorrect")
        await db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_password), user_id))
        # A legacy account gets its name_key now, unless another account
        # already owns that key (then the name stays ambiguous: no login).
        cursor = await db.execute("SELECT name, name_key FROM users WHERE id = ?", (user_id,))
        name, key = await cursor.fetchone()
        if key is None:
            # Claim the name only if NO other account maps to it — keyless
            # legacy duplicates included. Otherwise setting a password first
            # would let one holder of an ambiguous name (possibly an old
            # impostor account) take it over.
            wanted = name_key(name)
            cursor = await db.execute("SELECT id, name, name_key FROM users WHERE id != ?", (user_id,))
            clash = any((k or name_key(n)) == wanted for _, n, k in await cursor.fetchall())
            if not clash:
                try:
                    await db.execute("UPDATE users SET name_key = ? WHERE id = ?", (wanted, user_id))
                except sqlite3.IntegrityError:
                    pass  # taken concurrently: stays NULL, cannot log in by name
        await db.execute("DELETE FROM sessions WHERE user_id = ? AND token != ?", (user_id, keep_token))
        await db.commit()

    async def get_user_from_token(self, token: str) -> Optional[User]:
        """Get user from session token"""
        db = await get_db()

        # Find session
        cursor = await db.execute(
            """
            SELECT s.*, u.*
            FROM sessions s
            JOIN users u ON s.user_id = u.id
            WHERE s.token = ?
            """,
            (token,)
        )
        row = await cursor.fetchone()

        if not row:
            return None

        # Check if session expired
        expires_at = datetime.fromisoformat(row[3])
        if expires_at < datetime.now(timezone.utc):
            # Session expired, delete it
            await db.execute("DELETE FROM sessions WHERE token = ?", (token,))
            await db.commit()
            return None

        # Return user (columns 5-10 are user fields)
        user = User(
            id=row[5],
            name=row[6],
            email=row[7],
            created_at=datetime.fromisoformat(row[8]),
            last_login=datetime.fromisoformat(row[9]) if row[9] else None,
            settings=json.loads(row[10]) if row[10] else {}
        )

        return user

    async def logout(self, token: str) -> bool:
        """Logout - delete session"""
        db = await get_db()

        await db.execute("DELETE FROM sessions WHERE token = ?", (token,))
        await db.commit()

        return True

    async def update_user_settings(self, user_id: str, settings: dict) -> bool:
        """Update user settings"""
        db = await get_db()

        await db.execute(
            "UPDATE users SET settings = ? WHERE id = ?",
            (json.dumps(settings), user_id)
        )
        await db.commit()

        return True

    async def get_user_settings(self, user_id: str) -> dict:
        """Get user settings"""
        db = await get_db()

        cursor = await db.execute(
            "SELECT settings FROM users WHERE id = ?",
            (user_id,)
        )
        row = await cursor.fetchone()

        if not row or not row[0]:
            return {}

        return json.loads(row[0])

    async def set_pin(self, user_id: str, pin: str) -> bool:
        """Store the user's PIN (salted PBKDF2 hash, never plaintext)."""
        db = await get_db()

        await db.execute(
            "UPDATE users SET pin_hash = ? WHERE id = ?",
            (hash_pin(pin), user_id)
        )
        await db.commit()

        return True

    MAX_PIN_ATTEMPTS = 5
    PIN_LOCKOUT = timedelta(minutes=15)          # first lockout
    PIN_LOCKOUT_MAX = timedelta(hours=24)        # cap for escalating lockouts

    def _lockout_duration(self, lockouts: int) -> timedelta:
        """15m, 30m, 1h, 2h ... capped at 24h. lockouts counts this one (>= 1)."""
        return min(self.PIN_LOCKOUT * (2 ** (lockouts - 1)), self.PIN_LOCKOUT_MAX)

    async def verify_pin(self, user_id: str, pin: str) -> Optional[bool]:
        """Check a PIN against the user's stored hash.

        Returns None if the user has no PIN set, else True/False.

        Each attempt first *reserves* one of MAX_PIN_ATTEMPTS slots with a
        single conditional UPDATE, so parallel requests cannot all slip in
        under the limit (no check-then-act race). When the last slot is used
        and the PIN is wrong, every session for the user is revoked and the
        PIN is locked. Consecutive lockouts escalate (15m, 30m, 1h ... 24h
        cap) until a correct PIN, so 5 guesses per window cannot work through
        a short PIN; the lock still always expires, so it cannot be used to
        lock someone out permanently.
        """
        db = await get_db()
        now = datetime.now(timezone.utc)

        cursor = await db.execute(
            "SELECT pin_hash, pin_locked_until FROM users WHERE id = ?", (user_id,)
        )
        row = await cursor.fetchone()
        if not row or not row[0]:
            return None

        pin_hash, locked_until = row
        if locked_until:
            if datetime.fromisoformat(locked_until) > now:
                return False
            await db.execute(
                "UPDATE users SET pin_failed_attempts = 0, pin_locked_until = NULL "
                "WHERE id = ? AND pin_locked_until = ?",
                (user_id, locked_until),
            )
            await db.commit()

        cursor = await db.execute(
            "UPDATE users SET pin_failed_attempts = pin_failed_attempts + 1 "
            "WHERE id = ? AND pin_failed_attempts < ? AND pin_locked_until IS NULL "
            "RETURNING pin_failed_attempts",
            (user_id, self.MAX_PIN_ATTEMPTS),
        )
        reserved = await cursor.fetchone()
        await db.commit()
        if reserved is None:
            # No attempt slot left. Normally the lock is already written, but
            # if an earlier request died part-way through _apply_pin_lockout,
            # finish it now (sessions revoked, escalated expiry).
            await self._apply_pin_lockout(user_id, now)
            return False  # locked

        if verify_stored_pin(pin_hash, pin):
            await db.execute(
                "UPDATE users SET pin_failed_attempts = 0, pin_lockouts = 0 "
                "WHERE id = ? AND pin_locked_until IS NULL",
                (user_id,),
            )
            await db.commit()
            return True

        if reserved[0] >= self.MAX_PIN_ATTEMPTS:
            await self._apply_pin_lockout(user_id, now)
        return False

    async def _apply_pin_lockout(self, user_id: str, now: datetime) -> None:
        """Lock the PIN after the last attempt slot is used.

        Order matters for crash safety: sessions are revoked first, then a
        single guarded UPDATE escalates the lockout count and writes the
        expiry. A crash between the two leaves attempts exhausted with no
        expiry, which verify_pin detects and repairs by calling this again;
        the `pin_locked_until IS NULL` guard stops a lockout being counted
        twice.
        """
        db = await get_db()
        await db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        await db.commit()
        cursor = await db.execute(
            "SELECT pin_lockouts FROM users WHERE id = ?", (user_id,)
        )
        lockouts = ((await cursor.fetchone()) or (0,))[0] + 1
        await db.execute(
            "UPDATE users SET pin_lockouts = ?, pin_locked_until = ? "
            "WHERE id = ? AND pin_locked_until IS NULL AND pin_failed_attempts >= ?",
            (lockouts, (now + self._lockout_duration(lockouts)).isoformat(),
             user_id, self.MAX_PIN_ATTEMPTS),
        )
        await db.commit()

    async def reset_pin_lockout(self, user_id: str) -> None:
        """Called after a full (password) login: the person proved who they are again."""
        db = await get_db()
        await db.execute(
            "UPDATE users SET pin_failed_attempts = 0, pin_locked_until = NULL, "
            "pin_lockouts = 0 WHERE id = ?",
            (user_id,),
        )
        await db.commit()

    async def has_pin(self, user_id: str) -> bool:
        """Whether the user has set a PIN (for UI hints)."""
        db = await get_db()

        cursor = await db.execute(
            "SELECT pin_hash FROM users WHERE id = ?",
            (user_id,)
        )
        row = await cursor.fetchone()

        return bool(row and row[0])

    async def _create_session(self, user_id: str) -> Session:
        """Create a new session for user"""
        db = await get_db()

        session_id = f"session:{uuid.uuid4()}"
        token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(days=self.SESSION_DURATION_DAYS)

        await db.execute(
            """
            INSERT INTO sessions (id, user_id, token, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, user_id, token, expires_at.isoformat(), now.isoformat())
        )
        await db.commit()

        return Session(
            id=session_id,
            user_id=user_id,
            token=token,
            expires_at=expires_at,
            created_at=now
        )


# Global instance
_auth_service: Optional[AuthService] = None


def get_auth_service() -> AuthService:
    """Get global auth service instance"""
    global _auth_service
    if _auth_service is None:
        _auth_service = AuthService()
    return _auth_service


async def backfill_name_keys(db) -> None:
    """Give legacy accounts a name_key (startup, after migrations).

    A key shared by several legacy accounts is left NULL on all of them:
    such names are ambiguous and must never resolve to one account.
    """
    cursor = await db.execute("SELECT id, name FROM users WHERE name_key IS NULL")
    pending = await cursor.fetchall()
    if not pending:
        return
    cursor = await db.execute("SELECT name_key FROM users WHERE name_key IS NOT NULL")
    taken = {r[0] for r in await cursor.fetchall()}
    by_key = {}
    for uid, name in pending:
        by_key.setdefault(name_key(name), []).append(uid)
    for key, ids in by_key.items():
        if len(ids) == 1 and key not in taken:
            await db.execute("UPDATE users SET name_key = ? WHERE id = ?", (key, ids[0]))
    await db.commit()
