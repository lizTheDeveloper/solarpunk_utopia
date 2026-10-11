"""
Group Formation Protocol API

Fractal group formation with physical key exchange, nesting, and fission/fusion.

Authorization (GAP-160): every endpoint requires a logged-in caller, and the
caller is the actor -- user ids supplied in the request body are never trusted.
Groups formed on this node are persisted (GroupRepository) so membership can be
verified; group actions fail closed for groups this node does not know:
- create / create-nested: the caller must be one of the founding members
- invite / qr-formation: the caller must be a member of the group
- accept-invitation / qr-join: the caller must be the named invitee/joiner
- merge: the caller must be a founding steward of BOTH groups
- split: the caller must be a founding steward of the group
"""
import os

from app.auth.models import User
from app.auth.middleware import require_auth

import logging
from datetime import UTC
from typing import List, Optional
from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel

from ..services.group_formation_service import GroupFormationService
from ..database.group_repository import GroupRepository

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/group-formation", tags=["group-formation"])


def get_group_service() -> GroupFormationService:
    """Group formation service backed by this node's group registry."""
    db_path = os.getenv("DATABASE_PATH", "data/valueflows.db")
    return GroupFormationService(GroupRepository(db_path))


def _require_repo(service: GroupFormationService) -> GroupRepository:
    repo = service.repo
    if repo is None:
        raise HTTPException(
            status_code=403,
            detail="Group registry unavailable on this node",
        )
    return repo


def _require_caller(current_user: User, claimed_user_id: str) -> None:
    """The acting user must be the authenticated caller, not a body field."""
    if claimed_user_id != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="The acting user must be the authenticated caller",
        )


def _require_group(repo: GroupRepository, group_id: str) -> None:
    if not repo.group_exists(group_id):
        raise HTTPException(
            status_code=404,
            detail="Group not found on this node",
        )


def _require_member(repo: GroupRepository, group_id: str, user_id: str) -> None:
    _require_group(repo, group_id)
    if not repo.is_member(group_id, user_id):
        raise HTTPException(
            status_code=403,
            detail="You must be a member of this group to perform this action",
        )


def _require_steward(repo: GroupRepository, group_id: str, user_id: str) -> None:
    _require_group(repo, group_id)
    if repo.get_role(group_id, user_id) != "steward":
        raise HTTPException(
            status_code=403,
            detail="You must be a founding steward of this group to perform this action",
        )


def _require_known_group_key(repo: GroupRepository, group_id: str, shared_key: str) -> None:
    _require_group(repo, group_id)
    if not repo.verify_group_key(group_id, shared_key):
        raise HTTPException(
            status_code=403,
            detail="Group key does not match the group on this node",
        )


class FounderKey(BaseModel):
    """Founding member key info"""
    user_id: str
    public_key: str  # Base64 encoded


class CreateGroupRequest(BaseModel):
    """Request to create a new group"""
    founder_keys: List[FounderKey]
    group_name: str
    parent_group_id: Optional[str] = None
    metadata: Optional[dict] = None


class GroupResponse(BaseModel):
    """Group creation response"""
    id: str
    name: str
    created_at: str
    parent_group_id: Optional[str]
    shared_key: str  # Base64 encoded
    founding_members: List[str]
    member_count: int
    formation_method: str
    resources: dict
    nesting_level: int


class InvitationRequest(BaseModel):
    """Request to create group invitation"""
    group_id: str
    inviter_user_id: str
    inviter_private_key: str  # Base64 encoded
    invitee_public_key: str  # Base64 encoded
    group_shared_key: str  # Base64 encoded


class AcceptInvitationRequest(BaseModel):
    """Request to accept invitation"""
    invitation: dict
    invitee_user_id: str
    invitee_private_key: str  # Base64 encoded
    inviter_public_key: str  # Base64 encoded


class QRFormationRequest(BaseModel):
    """Request to generate QR formation token"""
    group_id: str
    inviter_user_id: str
    group_shared_key: str  # Base64 encoded
    expiry_minutes: int = 30


class QRJoinRequest(BaseModel):
    """Request to join via QR code"""
    qr_token: str
    otp: str
    joiner_user_id: str


class NestedGroupRequest(BaseModel):
    """Request to create nested subgroup"""
    parent_group_id: str
    parent_group_key: str  # Base64 encoded
    founder_keys: List[FounderKey]
    subgroup_name: str
    inherit_members: bool = False


class MergeGroupsRequest(BaseModel):
    """Request to merge two groups"""
    group_a_id: str
    group_a_key: str  # Base64 encoded
    group_b_id: str
    group_b_key: str  # Base64 encoded
    merged_name: str
    consensus_required: bool = True


class SplitGroupRequest(BaseModel):
    """Request to split a group"""
    original_group_id: str
    original_group_key: str  # Base64 encoded
    departing_member_ids: List[str]
    new_group_name: str
    secession_reason: Optional[str] = None


@router.post("/create", response_model=GroupResponse)
async def create_group(
    request: CreateGroupRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Create a new group via physical key exchange.

    Requires minimum 3 founding members (commune, not couple).
    Each founder provides their public key for future invitations.
    The caller must be one of the founding members.

    Returns:
        Group info including shared symmetric key
    """
    founder_ids = {fk.user_id for fk in request.founder_keys}
    if current_user.id not in founder_ids:
        raise HTTPException(
            status_code=403,
            detail="You must be one of the founding members to create this group",
        )

    try:
        from nacl.encoding import Base64Encoder

        # Convert founder keys to proper format
        founder_keys = [
            {
                "user_id": fk.user_id,
                "public_key": Base64Encoder.decode(fk.public_key.encode('utf-8'))
            }
            for fk in request.founder_keys
        ]

        group = service.create_initial_group(
            founder_keys=founder_keys,
            group_name=request.group_name,
            parent_group_id=request.parent_group_id,
            metadata=request.metadata
        )

        return group

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating group: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create group: {str(e)}")


@router.post("/invite")
async def create_invitation(
    request: InvitationRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Create encrypted invitation for new member.

    Uses NaCl Box to encrypt group key from inviter to invitee.
    The caller must be a member of the group and acts as themselves.

    Returns:
        Encrypted invitation dict
    """
    repo = _require_repo(service)
    _require_caller(current_user, request.inviter_user_id)
    _require_member(repo, request.group_id, current_user.id)
    _require_known_group_key(repo, request.group_id, request.group_shared_key)

    try:
        from nacl.encoding import Base64Encoder

        invitation = service.create_formation_invitation(
            group_id=request.group_id,
            inviter_user_id=request.inviter_user_id,
            inviter_private_key=Base64Encoder.decode(request.inviter_private_key.encode('utf-8')),
            invitee_public_key=Base64Encoder.decode(request.invitee_public_key.encode('utf-8')),
            group_shared_key=Base64Encoder.decode(request.group_shared_key.encode('utf-8'))
        )

        return invitation

    except Exception as e:
        logger.error(f"Error creating invitation: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create invitation: {str(e)}")


@router.post("/accept-invitation")
async def accept_invitation(
    request: AcceptInvitationRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Accept group invitation and decrypt group key.

    The caller must be the invitee named in the request.

    Returns:
        Decrypted group shared key (Base64 encoded)
    """
    _require_caller(current_user, request.invitee_user_id)

    try:
        from nacl.encoding import Base64Encoder

        group_key = service.accept_invitation(
            invitation=request.invitation,
            invitee_user_id=request.invitee_user_id,
            invitee_private_key=Base64Encoder.decode(request.invitee_private_key.encode('utf-8')),
            inviter_public_key=Base64Encoder.decode(request.inviter_public_key.encode('utf-8'))
        )

        return {
            "group_id": request.invitation["group_id"],
            "group_shared_key": Base64Encoder.encode(group_key).decode('utf-8'),
            "accepted_at": request.invitation.get("created_at")
        }

    except Exception as e:
        logger.error(f"Error accepting invitation: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to accept invitation: {str(e)}")


@router.post("/qr-formation")
async def generate_qr_token(
    request: QRFormationRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Generate QR code token for physical group formation.

    The caller must be a member of the group and acts as themselves.

    Returns QR data and one-time password (OTP) for display/verbal sharing.

    Returns:
        dict with qr_token and otp
    """
    repo = _require_repo(service)
    _require_caller(current_user, request.inviter_user_id)
    _require_member(repo, request.group_id, current_user.id)
    _require_known_group_key(repo, request.group_id, request.group_shared_key)

    try:
        from nacl.encoding import Base64Encoder

        qr_token, otp = service.generate_qr_formation_token(
            group_id=request.group_id,
            inviter_user_id=request.inviter_user_id,
            group_shared_key=Base64Encoder.decode(request.group_shared_key.encode('utf-8')),
            expiry_minutes=request.expiry_minutes
        )

        return {
            "qr_token": qr_token,
            "otp": otp,
            "expires_in_minutes": request.expiry_minutes,
            "instructions": "Display QR code to joiner. Share OTP verbally or on screen."
        }

    except Exception as e:
        logger.error(f"Error generating QR token: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to generate QR token: {str(e)}")


@router.post("/qr-join")
async def join_via_qr(
    request: QRJoinRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Scan QR code and join group using OTP.

    The caller must be the joiner named in the request.

    Returns:
        Decrypted group shared key
    """
    _require_caller(current_user, request.joiner_user_id)

    try:
        from nacl.encoding import Base64Encoder

        group_key = service.scan_qr_and_join(
            qr_token=request.qr_token,
            otp=request.otp,
            joiner_user_id=request.joiner_user_id
        )

        return {
            "group_shared_key": Base64Encoder.encode(group_key).decode('utf-8'),
            "joined_at": service._get_current_timestamp()
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error joining via QR: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to join via QR: {str(e)}")


@router.post("/create-nested", response_model=GroupResponse)
async def create_nested_group(
    request: NestedGroupRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Create nested subgroup within parent group.

    Implements subsidiarity: child has privacy from parent,
    but inherits parent's trusted roots.

    The caller must be a founding member of the subgroup and a member
    of the parent group (which must be known to this node).

    Returns:
        Subgroup info
    """
    repo = _require_repo(service)
    founder_ids = {fk.user_id for fk in request.founder_keys}
    if current_user.id not in founder_ids:
        raise HTTPException(
            status_code=403,
            detail="You must be one of the founding members to create this subgroup",
        )
    _require_member(repo, request.parent_group_id, current_user.id)
    _require_known_group_key(repo, request.parent_group_id, request.parent_group_key)

    try:
        from nacl.encoding import Base64Encoder

        founder_keys = [
            {
                "user_id": fk.user_id,
                "public_key": Base64Encoder.decode(fk.public_key.encode('utf-8'))
            }
            for fk in request.founder_keys
        ]

        subgroup = service.create_nested_group(
            parent_group_id=request.parent_group_id,
            parent_group_key=Base64Encoder.decode(request.parent_group_key.encode('utf-8')),
            founder_keys=founder_keys,
            subgroup_name=request.subgroup_name,
            inherit_members=request.inherit_members
        )

        return subgroup

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error creating nested group: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to create nested group: {str(e)}")


@router.post("/merge")
async def merge_groups(
    request: MergeGroupsRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Merge two groups into new federated group (fusion).

    Both groups' members must consent if consensus_required=True.
    The caller must be a founding steward of BOTH groups and must
    present each group's real key.

    Returns:
        Merged group info
    """
    repo = _require_repo(service)
    _require_steward(repo, request.group_a_id, current_user.id)
    _require_steward(repo, request.group_b_id, current_user.id)
    _require_known_group_key(repo, request.group_a_id, request.group_a_key)
    _require_known_group_key(repo, request.group_b_id, request.group_b_key)

    try:
        from nacl.encoding import Base64Encoder

        merged = service.merge_groups(
            group_a_id=request.group_a_id,
            group_a_key=Base64Encoder.decode(request.group_a_key.encode('utf-8')),
            group_b_id=request.group_b_id,
            group_b_key=Base64Encoder.decode(request.group_b_key.encode('utf-8')),
            merged_name=request.merged_name,
            consensus_required=request.consensus_required
        )

        return merged

    except Exception as e:
        logger.error(f"Error merging groups: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to merge groups: {str(e)}")


@router.post("/split")
async def split_group(
    request: SplitGroupRequest,
    current_user: User = Depends(require_auth),
    service: GroupFormationService = Depends(get_group_service),
):
    """
    Split group into two (fission/secession).

    Departing members form new group. Original group continues
    with new shared key.

    The caller must be a founding steward of the group and must
    present its real key.

    Returns:
        dict with new_group and original_group_new_key
    """
    repo = _require_repo(service)
    _require_steward(repo, request.original_group_id, current_user.id)
    _require_known_group_key(repo, request.original_group_id, request.original_group_key)

    try:
        from nacl.encoding import Base64Encoder

        result = service.split_group(
            original_group_id=request.original_group_id,
            original_group_key=Base64Encoder.decode(request.original_group_key.encode('utf-8')),
            departing_member_ids=request.departing_member_ids,
            new_group_name=request.new_group_name,
            secession_reason=request.secession_reason
        )

        return result

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Error splitting group: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to split group: {str(e)}")


# Helper method to add to service (for timestamp)
GroupFormationService._get_current_timestamp = lambda self: __import__('datetime').datetime.now(UTC).isoformat()
