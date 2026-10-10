"""
GAP-101: WorkPartyScheduler Falls Back to Mock on ANY Exception.

app/agents/work_party_scheduler.py:91 wrapped the real DB call in a bare
``except Exception`` and answered EVERY failure — sqlite3.OperationalError
from VFClient.get_work_sessions, a missing plans table, a client bug —
with two hardcoded fake plans ('plan:spring-planting-2025' and
'plan:tool-shed-build').  There was no distinction between "no data"
(get_work_sessions returning [] — handled correctly) and "DB unavailable"
(any exception silently substituting fabricated data).

Acceptance (from triage):
- Construct WorkPartyScheduler(db_client=stub) where stub.get_work_sessions()
  raises sqlite3.OperationalError('unable to open database file');
  ``await scheduler._get_active_plans()`` must NOT return the hardcoded
  fallback list containing 'plan:spring-planting-2025' — it must raise a
  typed database-unavailable exception (or return []).
- No-data case: with a stub whose get_work_sessions() returns [],
  ``await scheduler._get_active_plans()`` must return [] without raising
  and without returning mock plans.
"""

import sqlite3

import pytest

from app.agents.work_party_scheduler import WorkPartyScheduler


class _UnreachableDB:
    """Stub db_client whose work-session query fails like a dead
    SQLite file (the exact failure VFClient.get_work_sessions raises
    when the database cannot be opened)."""

    async def get_work_sessions(self):
        raise sqlite3.OperationalError("unable to open database file")


class _EmptyDB:
    """Stub db_client with a reachable database that simply has no
    work sessions yet."""

    async def get_work_sessions(self):
        return []


@pytest.mark.asyncio
async def test_db_unavailable_raises_typed_error_not_mock_plans():
    """A dead database must surface as a typed database-unavailable
    error — never as the two hardcoded mock plans."""
    scheduler = WorkPartyScheduler(db_client=_UnreachableDB())

    with pytest.raises(Exception) as excinfo:
        await scheduler._get_active_plans()

    exc = excinfo.value
    # A typed, specific exception — not a bare Exception.
    assert type(exc).__name__ != "Exception"
    # ...that says the database is unavailable.
    assert "unavailable" in type(exc).__name__.lower(), (
        f"expected a typed database-unavailable exception, "
        f"got {type(exc).__name__}"
    )
    # And it must not smuggle mock plan data.
    assert "spring-planting-2025" not in str(exc)
    assert "tool-shed-build" not in str(exc)


@pytest.mark.asyncio
async def test_db_unavailable_error_is_caught_as_unavailable_not_generic():
    """The typed error must be distinguishable from ordinary failures so
    operators can tell 'database down' from a bug."""
    from app.clients.vf_client import DatabaseUnavailableError

    scheduler = WorkPartyScheduler(db_client=_UnreachableDB())

    with pytest.raises(DatabaseUnavailableError) as excinfo:
        await scheduler._get_active_plans()

    assert "unable to open database file" in str(excinfo.value)


@pytest.mark.asyncio
async def test_no_data_returns_empty_list_without_mock_plans():
    """A reachable database with no work sessions is honest emptiness:
    [] — no exception, and definitely no fabricated plans."""
    scheduler = WorkPartyScheduler(db_client=_EmptyDB())

    plans = await scheduler._get_active_plans()

    assert plans == []
