"""GAP-160 acceptance test: group formation is authorized, not just authenticated.

The auth wall already makes every /api/group-formation/* route reject
anonymous callers (401). What was still missing (and what this test
checks through the public API):

1. The caller is the actor. inviter_user_id / invitee_user_id /
   joiner_user_id in the request body are NOT trusted: acting on behalf
   of another user is 403.
2. Group state is real and verified. Groups created on this node are
   persisted with their members; membership (founding stewards vs
   later members) is checked:
   - /invite and /qr-formation: caller must be a member of the group
   - /merge: caller must be a founding steward of BOTH groups
   - /split: caller must be a founding steward of the group
   - groups unknown to this node fail closed (404)
3. Group keys supplied in the body must match the stored key.

A logged-in outsider today gets 200 on all of these (the service was
stateless and trusted the body), which is what this test pins down.
"""

import pytest
from fastapi.testclient import TestClient
from nacl.encoding import Base64Encoder
from nacl.public import PrivateKey

from app.main import app
from app.api.group_formation import get_group_service
from app.database.group_repository import GroupRepository
from app.services.group_formation_service import GroupFormationService
from tests.gaps.helpers import seed_app_db

ALICE, BOB, CAROL, DAVE, EVE = "alice", "bob", "carol", "dave", "eve"


class Keypairs:
    def __init__(self, users):
        self._pk = {u: PrivateKey.generate() for u in users}

    def pub(self, user) -> str:
        return Base64Encoder.encode(self._pk[user].public_key.encode()).decode()

    def priv(self, user) -> str:
        return Base64Encoder.encode(self._pk[user].encode()).decode()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Real app: real session-token auth (temp DB) + real group registry (temp DB)."""
    auth_db = str(tmp_path / "auth.db")
    tokens = seed_app_db(auth_db, members=(ALICE, BOB, CAROL, DAVE, EVE))
    monkeypatch.setenv("DB_PATH", auth_db)

    groups_db = str(tmp_path / "groups.db")
    app.dependency_overrides[get_group_service] = (
        lambda: GroupFormationService(GroupRepository(groups_db))
    )
    c = TestClient(app)
    c.post("/auth/csrf-token")  # cookie kept in the client jar
    try:
        yield c, tokens, Keypairs((ALICE, BOB, CAROL, DAVE, EVE))
    finally:
        app.dependency_overrides.clear()


def headers(client, tokens, user) -> dict:
    csrf = {"X-CSRF-Token": client.post("/auth/csrf-token").json()["csrf_token"]}
    return {**csrf, "Authorization": f"Bearer {tokens[user]}"}


def create_body(keys: Keypairs, founders, name="test group") -> dict:
    return {
        "group_name": name,
        "founder_keys": [
            {"user_id": u, "public_key": keys.pub(u)} for u in founders
        ],
    }


def make_group(client, tokens, keys, founder, founders, name="test group"):
    resp = client.post(
        "/api/group-formation/create",
        json=create_body(keys, founders, name),
        headers=headers(client, tokens, founder),
    )
    assert resp.status_code == 200, f"create failed: {resp.status_code} {resp.text}"
    return resp.json()


def test_anonymous_caller_is_rejected(client):
    """Regression guard: the auth wall still holds on this router.

    A valid CSRF pair is sent (as any browser client would have) so the
    request reaches the auth layer and gets 401, not a CSRF 403.
    """
    c, tokens, keys = client
    csrf = {"X-CSRF-Token": c.post("/auth/csrf-token").json()["csrf_token"]}
    r = c.post("/api/group-formation/create", json=create_body(keys, (ALICE, CAROL, DAVE)), headers=csrf)
    assert r.status_code == 401


def test_create_requires_caller_to_be_a_founder(client):
    """A logged-in user who is not in founder_keys cannot form the group."""
    c, tokens, keys = client
    make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE))

    r = c.post(
        "/api/group-formation/create",
        json=create_body(keys, (CAROL, DAVE, EVE), "not my group"),
        headers=headers(c, tokens, BOB),
    )
    assert r.status_code == 403, f"expected 403, got {r.status_code}: {r.text}"


def test_invite_requires_membership_and_caller_binding(client):
    """Only a member of the group may invite, and only as themselves."""
    c, tokens, keys = client
    group = make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE))

    # Outsider trying to invite 'as alice' -> 403
    r = c.post(
        "/api/group-formation/invite",
        json={
            "group_id": group["id"],
            "inviter_user_id": ALICE,
            "inviter_private_key": keys.priv(ALICE),
            "invitee_public_key": keys.pub(EVE),
            "group_shared_key": group["shared_key"],
        },
        headers=headers(c, tokens, BOB),
    )
    assert r.status_code == 403, f"outsider invite: expected 403, got {r.status_code}: {r.text}"

    # Member trying to invite 'as bob' (impersonation) -> 403
    r = c.post(
        "/api/group-formation/invite",
        json={
            "group_id": group["id"],
            "inviter_user_id": BOB,
            "inviter_private_key": keys.priv(ALICE),
            "invitee_public_key": keys.pub(EVE),
            "group_shared_key": group["shared_key"],
        },
        headers=headers(c, tokens, ALICE),
    )
    assert r.status_code == 403, f"impersonation: expected 403, got {r.status_code}: {r.text}"

    # Member inviting as themselves, with the real key -> 200
    r = c.post(
        "/api/group-formation/invite",
        json={
            "group_id": group["id"],
            "inviter_user_id": ALICE,
            "inviter_private_key": keys.priv(ALICE),
            "invitee_public_key": keys.pub(EVE),
            "group_shared_key": group["shared_key"],
        },
        headers=headers(c, tokens, ALICE),
    )
    assert r.status_code == 200, f"member invite: expected 200, got {r.status_code}: {r.text}"
    assert r.json()["group_id"] == group["id"]


def test_accept_invitation_is_bound_to_the_invitee_caller(client):
    """The invitee_user_id in the body must be the authenticated caller."""
    c, tokens, keys = client
    group = make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE))

    invite = c.post(
        "/api/group-formation/invite",
        json={
            "group_id": group["id"],
            "inviter_user_id": ALICE,
            "inviter_private_key": keys.priv(ALICE),
            "invitee_public_key": keys.pub(EVE),
            "group_shared_key": group["shared_key"],
        },
        headers=headers(c, tokens, ALICE),
    )
    assert invite.status_code == 200, invite.text
    invitation = invite.json()

    # carol claiming eve's identity (invitee_user_id in the body is not
    # trusted -- the caller must be the invitee) -> 403, no key handed over
    r = c.post(
        "/api/group-formation/accept-invitation",
        json={
            "invitation": invitation,
            "invitee_user_id": EVE,
            "invitee_private_key": keys.priv(EVE),
            "inviter_public_key": keys.pub(ALICE),
        },
        headers=headers(c, tokens, CAROL),
    )
    assert r.status_code == 403, f"expected 403, got {r.status_code}: {r.text}"
    assert "group_shared_key" not in r.json()

    # eve accepting her own invitation -> 200 with the real group key
    r = c.post(
        "/api/group-formation/accept-invitation",
        json={
            "invitation": invitation,
            "invitee_user_id": EVE,
            "invitee_private_key": keys.priv(EVE),
            "inviter_public_key": keys.pub(ALICE),
        },
        headers=headers(c, tokens, EVE),
    )
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    assert r.json()["group_shared_key"] == group["shared_key"]


def test_qr_formation_requires_membership_and_caller_binding(client):
    c, tokens, keys = client
    group = make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE))

    body = {
        "group_id": group["id"],
        "inviter_user_id": ALICE,
        "group_shared_key": group["shared_key"],
    }
    r = c.post("/api/group-formation/qr-formation", json=body, headers=headers(c, tokens, BOB))
    assert r.status_code == 403, f"outsider qr-formation: expected 403, got {r.status_code}: {r.text}"

    body["inviter_user_id"] = BOB
    r = c.post("/api/group-formation/qr-formation", json=body, headers=headers(c, tokens, ALICE))
    assert r.status_code == 403, f"impersonation: expected 403, got {r.status_code}: {r.text}"

    r = c.post(
        "/api/group-formation/qr-formation",
        json={"group_id": group["id"], "inviter_user_id": ALICE, "group_shared_key": group["shared_key"]},
        headers=headers(c, tokens, ALICE),
    )
    assert r.status_code == 200, f"member qr-formation: expected 200, got {r.status_code}: {r.text}"
    assert r.json()["qr_token"]
    assert r.json()["otp"]


def test_qr_join_is_bound_to_the_joiner_caller(client):
    c, tokens, keys = client
    group = make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE))
    qr = c.post(
        "/api/group-formation/qr-formation",
        json={
            "group_id": group["id"],
            "inviter_user_id": ALICE,
            "group_shared_key": group["shared_key"],
        },
        headers=headers(c, tokens, ALICE),
    )
    assert qr.status_code == 200, qr.text
    qr_body = {"qr_token": qr.json()["qr_token"], "otp": qr.json()["otp"], "joiner_user_id": EVE}

    # carol claiming to be eve -> 403
    r = c.post("/api/group-formation/qr-join", json=qr_body, headers=headers(c, tokens, CAROL))
    assert r.status_code == 403, f"impersonation: expected 403, got {r.status_code}: {r.text}"

    # eve joining as herself -> 200 with the real group key
    r = c.post("/api/group-formation/qr-join", json=qr_body, headers=headers(c, tokens, EVE))
    assert r.status_code == 200, f"expected 200, got {r.status_code}: {r.text}"
    assert r.json()["group_shared_key"] == group["shared_key"]


def test_merge_requires_steward_of_both_groups(client):
    c, tokens, keys = client
    ga = make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE), "group A")
    gb = make_group(c, tokens, keys, CAROL, (CAROL, DAVE, EVE), "group B")

    def merge_body(group_a_key=ga["shared_key"], group_b_key=gb["shared_key"]):
        return {
            "group_a_id": ga["id"],
            "group_a_key": group_a_key,
            "group_b_id": gb["id"],
            "group_b_key": group_b_key,
            "merged_name": "merged",
        }

    # outsider -> 403
    r = c.post("/api/group-formation/merge", json=merge_body(), headers=headers(c, tokens, BOB))
    assert r.status_code == 403, f"outsider merge: expected 403, got {r.status_code}: {r.text}"

    # alice is a steward of group A only -> 403
    r = c.post("/api/group-formation/merge", json=merge_body(), headers=headers(c, tokens, ALICE))
    assert r.status_code == 403, f"single-group steward merge: expected 403, got {r.status_code}: {r.text}"

    # wrong key for group B -> 403 even for a steward of both
    r = c.post(
        "/api/group-formation/merge",
        json=merge_body(group_b_key=ga["shared_key"]),
        headers=headers(c, tokens, CAROL),
    )
    assert r.status_code == 403, f"wrong key: expected 403, got {r.status_code}: {r.text}"

    # carol is a founding steward of both groups, real keys -> 200
    r = c.post("/api/group-formation/merge", json=merge_body(), headers=headers(c, tokens, CAROL))
    assert r.status_code == 200, f"steward-of-both merge: expected 200, got {r.status_code}: {r.text}"
    assert r.json()["parent_groups"] == [ga["id"], gb["id"]]


def test_merge_unknown_group_fails_closed(client):
    c, tokens, keys = client
    ga = make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE), "group A")
    r = c.post(
        "/api/group-formation/merge",
        json={
            "group_a_id": ga["id"],
            "group_a_key": ga["shared_key"],
            "group_b_id": "00000000-0000-0000-0000-000000000000",
            "group_b_key": ga["shared_key"],
            "merged_name": "merged",
        },
        headers=headers(c, tokens, ALICE),
    )
    assert r.status_code == 404, f"unknown group: expected 404, got {r.status_code}: {r.text}"


def test_split_requires_steward_of_the_group(client):
    """A later-joined member cannot split the group; a founding steward can."""
    c, tokens, keys = client
    group = make_group(c, tokens, keys, ALICE, (ALICE, CAROL, DAVE))

    # eve joins through the real invite flow (becomes a non-steward member)
    invite = c.post(
        "/api/group-formation/invite",
        json={
            "group_id": group["id"],
            "inviter_user_id": ALICE,
            "inviter_private_key": keys.priv(ALICE),
            "invitee_public_key": keys.pub(EVE),
            "group_shared_key": group["shared_key"],
        },
        headers=headers(c, tokens, ALICE),
    )
    assert invite.status_code == 200, invite.text
    accept = c.post(
        "/api/group-formation/accept-invitation",
        json={
            "invitation": invite.json(),
            "invitee_user_id": EVE,
            "invitee_private_key": keys.priv(EVE),
            "inviter_public_key": keys.pub(ALICE),
        },
        headers=headers(c, tokens, EVE),
    )
    assert accept.status_code == 200, accept.text

    split_body = {
        "original_group_id": group["id"],
        "original_group_key": group["shared_key"],
        "departing_member_ids": [CAROL, DAVE, EVE],
        "new_group_name": "seceded",
    }

    # plain member -> 403
    r = c.post("/api/group-formation/split", json=split_body, headers=headers(c, tokens, EVE))
    assert r.status_code == 403, f"member split: expected 403, got {r.status_code}: {r.text}"

    # founding steward, real key -> 200
    r = c.post("/api/group-formation/split", json=split_body, headers=headers(c, tokens, ALICE))
    assert r.status_code == 200, f"steward split: expected 200, got {r.status_code}: {r.text}"
    result = r.json()
    assert result["original_group_id"] == group["id"]
    assert result["original_group_new_key"] != group["shared_key"]
    assert set(result["new_group"]["founding_members"]) == {CAROL, DAVE, EVE}
