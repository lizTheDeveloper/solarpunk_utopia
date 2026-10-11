"""Shared pytest fixtures for all tests.

This ensures test databases are properly initialized with all migrations.
"""
import sqlite3
from pathlib import Path
import pytest
import pytest_asyncio

# aiosqlite runs each connection on its own (non-daemon) thread. A test that
# leaves a connection open on an event loop the cleanup fixture cannot reach
# keeps that thread alive, and the interpreter then waits for it forever at
# exit: the suite finishes, prints its summary, and never returns. Daemon
# threads let the process exit; open connections still close normally.
import aiosqlite.core as _aiosqlite_core

_aiosqlite_init = _aiosqlite_core.Connection.__init__


def _daemon_aiosqlite_init(self, *args, **kwargs):
    _aiosqlite_init(self, *args, **kwargs)
    self.daemon = True


_aiosqlite_core.Connection.__init__ = _daemon_aiosqlite_init
import sys
import os

# Add project root to Python path for imports
project_root = Path(__file__).parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))


def run_migrations_sync(db_path: str, migrations_dir: Path) -> None:
    """Run all SQL migrations on a database synchronously.

    This is a synchronous version of app/database/db.py::_run_migrations
    for use in pytest fixtures.
    """
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    try:
        # Create migrations tracking table
        conn.execute("""
            CREATE TABLE IF NOT EXISTS migrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT UNIQUE NOT NULL,
                applied_at TEXT NOT NULL
            )
        """)
        conn.commit()

        # Get list of already applied migrations
        cursor = conn.execute("SELECT filename FROM migrations")
        applied = {row[0] for row in cursor.fetchall()}

        # Get all migration files
        if not migrations_dir.exists():
            return

        migration_files = sorted(migrations_dir.glob("*.sql"))

        for migration_file in migration_files:
            if migration_file.name in applied:
                continue

            # Read and execute migration
            sql = migration_file.read_text()
            conn.executescript(sql)

            # Record migration
            conn.execute(
                "INSERT INTO migrations (filename, applied_at) VALUES (?, datetime('now'))",
                (migration_file.name,)
            )
            conn.commit()

    finally:
        conn.close()


@pytest_asyncio.fixture(scope="function", autouse=True)
async def reset_global_db_connection():
    """Reset the global database connection before each test.

    This fixture runs automatically before each test to ensure
    test isolation. Without this, the global _db_connection in
    app/database/db.py persists across tests, causing state pollution.
    """
    import app.database.db as db_module

    # Before test: Close any existing connection and reset
    if db_module._db_connection is not None:
        try:
            await db_module._db_connection.close()
        except:
            pass
        db_module._db_connection = None

    # Clear DB_PATH env var to avoid using wrong database
    old_db_path = os.environ.get('DB_PATH')
    if 'DB_PATH' in os.environ:
        del os.environ['DB_PATH']

    yield

    # After test: Close connection again and reset
    if db_module._db_connection is not None:
        try:
            await db_module._db_connection.close()
        except:
            pass
        db_module._db_connection = None

    # Restore original DB_PATH if it was set
    if old_db_path:
        os.environ['DB_PATH'] = old_db_path

    # Cleanup: Remove any test databases
    test_db_patterns = [
        "data/test_*.db",
        "test_*.db",
    ]

    for pattern in test_db_patterns:
        for db_file in Path(".").glob(pattern):
            try:
                db_file.unlink()
            except:
                pass


def init_test_db(db_path: str) -> None:
    """Initialize a test database with all migrations.

    Call this in test fixtures that create custom databases:

    @pytest.fixture
    def service():
        db_path = "data/test_myfeature.db"
        init_test_db(db_path)  # <-- Add this
        service = MyService(db_path=db_path)
        yield service
    """
    # Ensure data directory exists
    Path(db_path).parent.mkdir(exist_ok=True, parents=True)

    # Create minimal base schema (absolute minimum required by ALL migrations)
    conn = sqlite3.connect(db_path)
    try:
        # Only create tables that are NOT created by migrations
        # These are the core tables from app/database/db.py::init_db()

        # Bundles table - NOT in migrations
        conn.execute("""
            CREATE TABLE IF NOT EXISTS bundles (
                bundleId TEXT PRIMARY KEY,
                queue TEXT NOT NULL,
                createdAt TEXT NOT NULL,
                expiresAt TEXT NOT NULL,
                priority TEXT NOT NULL,
                audience TEXT NOT NULL,
                topic TEXT NOT NULL,
                tags TEXT NOT NULL,
                payloadType TEXT NOT NULL,
                payload TEXT NOT NULL,
                hopLimit INTEGER NOT NULL,
                hopCount INTEGER NOT NULL DEFAULT 0,
                receiptPolicy TEXT NOT NULL,
                signature TEXT NOT NULL,
                authorPublicKey TEXT NOT NULL,
                sizeBytes INTEGER NOT NULL,
                addedToQueueAt TEXT NOT NULL
            )
        """)

        # Metadata table - NOT in migrations
        conn.execute("""
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        # Proposals table - NOT in migrations
        conn.execute("""
            CREATE TABLE IF NOT EXISTS proposals (
                proposal_id TEXT PRIMARY KEY,
                agent_name TEXT NOT NULL,
                proposal_type TEXT NOT NULL,
                title TEXT NOT NULL,
                explanation TEXT NOT NULL,
                inputs_used TEXT NOT NULL,
                constraints TEXT NOT NULL,
                data TEXT NOT NULL,
                requires_approval TEXT NOT NULL,
                approvals TEXT NOT NULL,
                approval_reasons TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT,
                executed_at TEXT,
                bundle_id TEXT
            )
        """)

        # Users table - NOT in migrations
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE,
                created_at TEXT NOT NULL,
                last_login TEXT,
                settings TEXT DEFAULT '{}'
            )
        """)
        # Sessions table - same as app/database/db.py::init_db()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                token TEXT UNIQUE NOT NULL,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        """)

        # DO NOT create cells, campaigns, etc - they are created by migrations

        conn.commit()
    finally:
        conn.close()

    # Run DTN bundle system migrations
    migrations_dir = Path(__file__).parent.parent / "app" / "database" / "migrations"
    if migrations_dir.exists():
        run_migrations_sync(db_path, migrations_dir)


TEST_PASSWORD = "correct horse battery staple"


def register_user(client, name, password=TEST_PASSWORD):
    """Register (or, if the name exists, log in) and return the session token.

    Register refuses existing names (no name-only impersonation), so tests
    that need a second session for the same person log in with the password.
    """
    r = client.post("/auth/register", json={"name": name, "password": password})
    if r.status_code == 409:
        r = client.post("/auth/login", json={"name": name, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]
