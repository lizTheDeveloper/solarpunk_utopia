"""GAP-171: Proposal Executor Cache/Forwarding Integration Missing.

Duplicate re-report of GAP-078 (same file, same three log-only handlers).
This test takes the spy angle from GAP-171's acceptance field: construct
ProposalExecutor with stubbed CacheService and ForwardingService; for each
of CACHE_EVICTION, CACHE_PRIORITY, FORWARDING_POLICY build an approved
Proposal and call execute_proposal(). Assert (a) the corresponding service
method was actually invoked, and (b) the returned dict contains the
service's real result (evicted count / final cache size / applied-policy
confirmation) rather than an echo of proposal.data.

Fails on the pre-fix code because proposal_executor.py imported neither
CacheService nor ForwardingService — the stubs were never invoked and the
result was the input data echoed back with only an 'approved' log line.
"""
import pytest

from app.agents.framework import Proposal, ProposalStatus, ProposalType
from app.services.proposal_executor import ProposalExecutor


MB = 1024 * 1024


class StubCacheService:
    def __init__(self):
        self.calls = []
        self._sizes = iter([2 * MB, 1 * MB])  # before, after

    async def get_current_cache_size(self):
        self.calls.append(("get_current_cache_size",))
        return next(self._sizes)

    async def evict_until(self, target_bytes):
        self.calls.append(("evict_until", target_bytes))
        return 7  # a real evicted count only the service could know

    async def set_priority_policy(self, role, adjustments):
        self.calls.append(("set_priority_policy", role, tuple(adjustments)))
        return {
            "stored": True,
            "policy": {
                "role": role,
                "adjustments": list(adjustments),
                "set_at": "2026-10-10T00:00:00+00:00",
            },
        }


class StubForwardingService:
    def __init__(self):
        self.calls = []

    async def apply_forwarding_policy(self, policy):
        self.calls.append(("apply_forwarding_policy", policy))
        return {
            "applied": True,
            "policy_id": "policy:stub-1234",
            "policy": dict(policy),
        }


def _approved(proposal_type: ProposalType, data: dict) -> Proposal:
    p = Proposal(
        agent_name="commons-router",
        proposal_type=proposal_type,
        title=f"spy {proposal_type.value}",
        explanation="acceptance test proposal",
        inputs_used=["cache_metrics"],
        constraints=[],
        data=data,
        requires_approval=["system-admin"],
    )
    p.add_approval("system-admin", True)
    assert p.status == ProposalStatus.APPROVED
    return p


async def test_cache_eviction_invokes_cache_service_and_reports_its_result():
    cache = StubCacheService()
    executor = ProposalExecutor(cache_service=cache)
    try:
        result = await executor.execute_proposal(
            _approved(
                ProposalType.CACHE_EVICTION,
                {
                    "target_free_mb": 1,
                    "overage_mb": 1,
                    "evict_criteria": ["x"],
                    "cache_state": {"used_mb": 2.0},
                },
            )
        )
    finally:
        await executor.close()

    assert ("evict_until", 1 * MB) in cache.calls, (
        f"CacheService eviction path never invoked; calls={cache.calls}"
    )
    # The service's real result, not an echo of proposal.data:
    assert result["evicted_count"] == 7
    assert result["cache_size_bytes_before"] == 2 * MB
    assert result["cache_size_bytes_after"] == 1 * MB


async def test_cache_priority_invokes_cache_service_and_reports_its_result():
    cache = StubCacheService()
    executor = ProposalExecutor(cache_service=cache)
    try:
        result = await executor.execute_proposal(
            _approved(
                ProposalType.CACHE_PRIORITY,
                {"role": "library", "adjustments": ["a1", "a2"]},
            )
        )
    finally:
        await executor.close()

    assert ("set_priority_policy", "library", ("a1", "a2")) in cache.calls, (
        f"CacheService priority-update never invoked; calls={cache.calls}"
    )
    assert result["stored"] is True
    assert result["policy"]["role"] == "library"
    assert result["policy"]["set_at"] == "2026-10-10T00:00:00+00:00"


async def test_forwarding_policy_invokes_forwarding_service_and_reports_its_result():
    forwarding = StubForwardingService()
    executor = ProposalExecutor(forwarding_service=forwarding)
    try:
        policy = {
            "aggressive_forward": ["emergency"],
            "on_request": ["large_knowledge"],
            "opportunistic": ["low_priority"],
            "bandwidth_budget_mbps": 5.0,
        }
        result = await executor.execute_proposal(
            _approved(ProposalType.FORWARDING_POLICY, {"policy": policy})
        )
    finally:
        await executor.close()

    assert ("apply_forwarding_policy", policy) in forwarding.calls, (
        f"ForwardingService never invoked; calls={forwarding.calls}"
    )
    assert result["applied"] is True
    assert result["policy_id"] == "policy:stub-1234"
    assert result["policy"] == policy
