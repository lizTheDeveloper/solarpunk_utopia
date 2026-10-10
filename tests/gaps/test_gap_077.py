"""
GAP-077: Permaculture Planner LLM Not Called.

_permaculture_planner.py's _llm_generate_plan was:

    # TODO: Implement actual LLM call
    # For now, fall back to rule-based
    return await self._rule_based_plan(goal)

while the branch that selects it (``if self.llm_client: plan_data =
await self._llm_generate_plan(goal)``) IS live — agent_scheduler.py sets
``agent.llm_client`` from get_llm_client.  So production runs silently
paid for nothing: the LLM was never invoked and every plan was the
rule-based one.

Acceptance (from triage):
- Build a stub llm_client with an async
  generate(prompt, system_prompt=None, temperature=None, max_tokens=None)
  that records each call and returns an object with a .content attribute.
- Instantiate PermaculturePlanner(llm_client=stub) and call
  ``await planner._generate_seasonal_plan({'id': 'goal-1', 'name':
  'Food Forest', 'description': 'Build a food forest', 'constraints':
  []})``.
- Assert the stub's generate() was awaited at least once, and on LLM
  failure/parse error the plan still falls back to a valid rule-based
  structure.
"""

import json
from types import SimpleNamespace

import pytest

from app.agents.framework import ProposalType
from app.agents.permaculture_planner import PermaculturePlanner


GOAL = {
    "id": "goal-1",
    "name": "Food Forest",
    "description": "Build a food forest",
    "constraints": [],
}


def _llm_plan_json() -> str:
    """A well-formed plan in the shape the planner consumes."""
    return json.dumps({
        "goal_id": "goal-1",
        "goal_name": "Food Forest",
        "start_date": "2026-11-01T09:00:00",
        "end_date": "2027-03-15T09:00:00",
        "duration_weeks": 20,
        "processes": [
            {
                "name": "Canopy Design",
                "description": "Design canopy and understory layers",
                "duration_weeks": 3,
                "dependencies": [],
                "resources_needed": ["design sketch", "site map"],
                "skills_needed": ["permaculture design"],
                "start_date": "2026-11-01T09:00:00",
            },
            {
                "name": "Pit Digging",
                "description": "Dig planting pits and swales",
                "duration_weeks": 2,
                "dependencies": ["Canopy Design"],
                "resources_needed": ["shovels", "spades"],
                "skills_needed": ["earthworks"],
                "start_date": "2026-11-22T09:00:00",
            },
        ],
        "principles": [
            "Observe and interact (design from the site, not the book)",
            "Catch and store water (swales on contour)",
        ],
        "expected_outcomes": [
            "12 fruit trees sited on the designed plan",
        ],
    })


class _RecordingLLM:
    """Stub llm_client matching the LLMClient.generate signature."""

    def __init__(self, content: str = "{}", raise_error: Exception = None):
        self.content = content
        self.raise_error = raise_error
        self.calls = []

    async def generate(
        self,
        prompt: str,
        system_prompt=None,
        temperature=None,
        max_tokens=None,
    ):
        self.calls.append(
            {
                "prompt": prompt,
                "system_prompt": system_prompt,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        if self.raise_error is not None:
            raise self.raise_error
        return SimpleNamespace(content=self.content)


@pytest.mark.asyncio
async def test_generate_seasonal_plan_calls_llm_and_uses_its_plan():
    """The LLM must actually be invoked, and its (valid) plan must be
    the one in the proposal — not the rule-based fallback."""
    llm = _RecordingLLM(content=_llm_plan_json())
    planner = PermaculturePlanner(llm_client=llm)

    proposal = await planner._generate_seasonal_plan(dict(GOAL))

    assert len(llm.calls) >= 1, "llm_client.generate() was never awaited"
    assert llm.calls[0]["prompt"], "prompt must not be empty"
    assert proposal is not None
    assert proposal.proposal_type == ProposalType.SEASONAL_PLAN
    data = proposal.data
    assert data["goal_id"] == "goal-1"
    # The proposal carries the LLM's plan, not the rule-based one:
    assert [p["name"] for p in data["processes"]] == ["Canopy Design", "Pit Digging"]
    assert data["duration_weeks"] == 20
    assert data["principles"] == [
        "Observe and interact (design from the site, not the book)",
        "Catch and store water (swales on contour)",
    ]
    assert data["expected_outcomes"] == ["12 fruit trees sited on the designed plan"]
    # Dates must be real datetimes for downstream serialization.
    assert data["start_date"].isoformat() == "2026-11-01T09:00:00"
    assert data["end_date"].isoformat() == "2027-03-15T09:00:00"


@pytest.mark.asyncio
async def test_generate_seasonal_plan_llm_json_in_fence_still_used():
    """LLMs commonly wrap JSON in markdown code fences; that must parse."""
    llm = _RecordingLLM(content="Here is the plan:\n```json\n" + _llm_plan_json() + "\n```")
    planner = PermaculturePlanner(llm_client=llm)

    proposal = await planner._generate_seasonal_plan(dict(GOAL))

    assert len(llm.calls) >= 1
    assert proposal is not None
    assert [p["name"] for p in proposal.data["processes"]] == ["Canopy Design", "Pit Digging"]


@pytest.mark.asyncio
async def test_generate_seasonal_plan_llm_garbage_falls_back_to_rule_based():
    """Unparseable LLM output must fall back to a valid rule-based plan
    — never an empty or broken proposal."""
    llm = _RecordingLLM(content="Sorry, I cannot produce JSON.")
    planner = PermaculturePlanner(llm_client=llm)

    proposal = await planner._generate_seasonal_plan(dict(GOAL))

    assert len(llm.calls) >= 1
    assert proposal is not None
    data = proposal.data
    assert data["goal_id"] == "goal-1"
    assert isinstance(data["processes"], list) and len(data["processes"]) > 0
    assert isinstance(data["duration_weeks"], int)
    assert data["start_date"] < data["end_date"]
    assert isinstance(data["principles"], list) and data["principles"]


@pytest.mark.asyncio
async def test_generate_seasonal_plan_llm_invalid_shape_falls_back():
    """JSON that parses but is not a usable plan (no processes) must
    fall back to the rule-based plan."""
    llm = _RecordingLLM(content='{"goal_id": "goal-1", "processes": []}')
    planner = PermaculturePlanner(llm_client=llm)

    proposal = await planner._generate_seasonal_plan(dict(GOAL))

    assert len(llm.calls) >= 1
    assert proposal is not None
    assert len(proposal.data["processes"]) > 0


@pytest.mark.asyncio
async def test_generate_seasonal_plan_llm_error_falls_back_to_rule_based():
    """A failing LLM backend must not break planning."""
    llm = _RecordingLLM(raise_error=RuntimeError("LLM backend down"))
    planner = PermaculturePlanner(llm_client=llm)

    proposal = await planner._generate_seasonal_plan(dict(GOAL))

    assert len(llm.calls) >= 1
    assert proposal is not None
    data = proposal.data
    assert data["goal_id"] == "goal-1"
    assert len(data["processes"]) > 0
    assert isinstance(data["duration_weeks"], int)


@pytest.mark.asyncio
async def test_no_llm_client_uses_rule_based_directly():
    """Without an llm_client there is nothing to call — rule-based plan."""
    planner = PermaculturePlanner(llm_client=None)

    proposal = await planner._generate_seasonal_plan(dict(GOAL))

    assert proposal is not None
    assert proposal.data["goal_id"] == "goal-1"
    assert len(proposal.data["processes"]) > 0
