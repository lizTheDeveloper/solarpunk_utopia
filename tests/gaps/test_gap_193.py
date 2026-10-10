"""GAP-193: Messages API must use the standard auth middleware.

Acceptance (from triage):
  1. Introspection: no route in app.api.messages.router transitively
     depends on app.api.cells.get_current_user, and every protected route
     depends on app.auth.middleware.require_auth.
  2. Behaviour: a session token from /auth/register makes
     GET /messages/inbox return 200; the same request with no
     Authorization header returns 401 with detail 'Authentication required'
     (the middleware's message, not cells.py's 'Not authenticated').
"""
from app.api import cells as cells_api
from app.api import messages as messages_api
from app.auth import middleware as auth_middleware


def _transitive_dependency_calls(dependant):
    """Collect the callables of all transitive dependencies of a route."""
    calls = set()

    def walk(dep):
        for sub in dep.dependencies:
            if sub.call not in calls:
                calls.add(sub.call)
            walk(sub)

    walk(dependant)
    return calls


def test_messages_routes_use_standard_auth_middleware():
    routes = [r for r in messages_api.router.routes if getattr(r, "dependant", None)]
    assert routes, "messages router has no routes"

    for route in routes:
        calls = _transitive_dependency_calls(route.dependant)
        assert cells_api.get_current_user not in calls, (
            f"route {route.path} still depends on app.api.cells.get_current_user"
        )
        assert auth_middleware.require_auth in calls, (
            f"route {route.path} does not depend on app.auth.middleware.require_auth"
        )


async def test_inbox_requires_standard_auth(mesh_client):
    client = mesh_client

    # Unauthenticated -> 401 with the middleware's exact message
    r = await client.get("/messages/inbox")
    assert r.status_code == 401
    assert r.json()["detail"] == "Authentication required"

    # A real session token from /auth/register -> 200
    r = await client.post("/auth/register", json={"name": "Dana", "password": "correct horse battery staple"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]

    r = await client.get(
        "/messages/inbox", headers={"Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 200, r.text
    assert r.json() == []
