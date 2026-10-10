"""Shared fixtures for per-gap acceptance tests (tests/gaps/)."""
import pytest
import pytest_asyncio
import httpx
from fastapi import FastAPI

import app.database.db as db_module
from app.api.auth import router as auth_router
from app.api.messages import router as messages_router


@pytest.fixture
def mesh_app(tmp_path, monkeypatch):
    """Minimal FastAPI app with the real auth + messages routers.

    The app's global SQLite connection is pointed at a throwaway per-test
    database, and the relative ``data/solarpunk.db`` used by the block
    repository is isolated under tmp_path.
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(db_module, "DB_DIR", tmp_path / "data")
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "data" / "gap.db")

    app = FastAPI()
    app.include_router(auth_router)
    app.include_router(messages_router)
    return app


@pytest_asyncio.fixture
async def mesh_client(mesh_app):
    """In-process ASGI client sharing the test's event loop with the app."""
    transport = httpx.ASGITransport(app=mesh_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client
    await db_module.close_db()
