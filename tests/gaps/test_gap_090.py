"""
GAP-090 acceptance test: Response Builder Empty Returns

When the discovery database fails, ResponseBuilder must NOT silently
return [] / {}. The API layer already translates failures into
HTTP 500 (discovery.py get_query_responses / get_discovery_stats), but
that handling is dead code today because the service swallows every
exception and returns an empty result — indistinguishable from
"no responses yet".
"""

import sqlite3

import pytest
import pytest_asyncio

import discovery_search.services.response_builder as rb_module
from discovery_search.services import ResponseBuilder


@pytest_asyncio.fixture
async def response_builder(tmp_path, monkeypatch):
    """ResponseBuilder backed by a temp discovery database."""
    import discovery_search.database.db as ddb

    monkeypatch.setattr(ddb, "DB_DIR", tmp_path)
    monkeypatch.setattr(ddb, "DB_PATH", tmp_path / "discovery_search.db")
    ddb._db_connection = None

    await ddb.init_discovery_db()

    builder = ResponseBuilder(
        node_id="node-1",
        node_public_key="-----BEGIN PUBLIC KEY-----\nlocal\n-----END PUBLIC KEY-----",
        bundle_service=None,
    )

    yield builder

    await ddb.close_discovery_db()
    ddb._db_connection = None


async def test_get_query_responses_propagates_db_error(
    response_builder, monkeypatch
):
    def failing_db():
        raise sqlite3.OperationalError("disk I/O error")

    # Patch the name as imported by the service module
    monkeypatch.setattr(rb_module, "get_discovery_db", failing_db)

    with pytest.raises(sqlite3.OperationalError):
        await response_builder.get_query_responses("q1")


async def test_get_response_stats_propagates_db_error(
    response_builder, monkeypatch
):
    def failing_db():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(rb_module, "get_discovery_db", failing_db)

    with pytest.raises(sqlite3.OperationalError):
        await response_builder.get_response_stats()
