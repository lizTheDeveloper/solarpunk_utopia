"""
GAP-087 acceptance test: Bundle Processor Query Response Not Stored

When a discovery:response bundle arrives from a REMOTE node in the DTN
inbox, the query initiator must be able to retrieve it via
ResponseBuilder.get_query_responses (backing
GET /discovery/search/{query_id}/responses). Today the bundle processor
only logs received responses and drops them.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest_asyncio

from discovery_search.bundle_processor import DiscoveryBundleProcessor
from discovery_search.models import QueryResult, SearchResponse
from discovery_search.services import (
    QueryHandler,
    ResponseBuilder,
    SpeculativeCacheManager,
)


@pytest_asyncio.fixture
async def discovery_env(tmp_path, monkeypatch):
    """Discovery services backed by a temp discovery database."""
    import discovery_search.database.db as ddb

    monkeypatch.setattr(ddb, "DB_DIR", tmp_path)
    monkeypatch.setattr(ddb, "DB_PATH", tmp_path / "discovery_search.db")
    ddb._db_connection = None

    await ddb.init_discovery_db()

    local_node_id = "local-node-1"
    local_pk = "-----BEGIN PUBLIC KEY-----\nlocal\n-----END PUBLIC KEY-----"

    processor = DiscoveryBundleProcessor(
        query_handler=QueryHandler(local_node_id, local_pk),
        response_builder=ResponseBuilder(local_node_id, local_pk, bundle_service=None),
        cache_manager=SpeculativeCacheManager(),
    )

    yield processor, processor.response_builder

    await ddb.close_discovery_db()
    ddb._db_connection = None


def _remote_response_payload(query_id: str, response_id: str) -> dict:
    now = datetime.now(timezone.utc)
    response = SearchResponse(
        query_id=query_id,
        response_id=response_id,
        results=[
            QueryResult(
                result_id="listing-1",
                result_type="offer",
                title="Tomatoes",
                category="food",
                source_node_id="remote-node-1",
                source_node_public_key="-----BEGIN PUBLIC KEY-----\nremote\n-----END PUBLIC KEY-----",
                agent_id="agent-remote-1",
                quantity=5,
                unit="kg",
            )
        ],
        total_results=1,
        responder_node_id="remote-node-1",
        responder_public_key="-----BEGIN PUBLIC KEY-----\nremote\n-----END PUBLIC KEY-----",
        created_at=now,
        includes_cached_results=False,
        local_results=1,
        cached_results=0,
    )
    return response.to_payload()


def _bundle(payload: dict, bundle_id: str = "b:sha256:resp-1") -> SimpleNamespace:
    return SimpleNamespace(
        bundleId=bundle_id,
        payloadType="discovery:response",
        payload=payload,
    )


async def test_received_remote_response_is_stored_for_query_initiator(discovery_env):
    processor, response_builder = discovery_env

    query_id = "query-X"
    response_id = "resp:remote-1"
    payload = _remote_response_payload(query_id, response_id)

    processed = await processor.process_bundle(_bundle(payload))
    assert processed is True, "response bundle should be processed"

    responses = await response_builder.get_query_responses(query_id)
    assert len(responses) == 1, (
        f"received response was not stored; got {len(responses)} responses"
    )

    stored = responses[0]
    assert stored["response_id"] == response_id
    assert stored["responder_node_id"] == "remote-node-1"
    assert stored["total_results"] == 1
    assert stored["result_count"] == 1
    assert stored["results"][0]["result_id"] == "listing-1"

    # Re-delivering the same bundle (DTN duplicate) must not create a
    # duplicate row.
    processed_again = await processor.process_bundle(
        _bundle(payload, bundle_id="b:sha256:resp-1-duplicate")
    )
    assert processed_again is True

    responses = await response_builder.get_query_responses(query_id)
    assert len(responses) == 1, "duplicate response_id must be deduplicated"


async def test_received_response_does_not_leak_into_other_queries(discovery_env):
    processor, response_builder = discovery_env

    await processor.process_bundle(_bundle(_remote_response_payload("query-X", "resp:1")))

    other = await response_builder.get_query_responses("query-Y")
    assert other == []
