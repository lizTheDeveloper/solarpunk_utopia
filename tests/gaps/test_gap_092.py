"""
GAP-092: Chunk Publisher Returns Empty on Error.

publish_all_chunks swallowed every exception and returned [] — identical to
a legitimate empty publish — so POST /files reported HTTP 200 with
chunkBundleIds=[] and manifestBundleId=null when nothing reached the mesh.

Acceptance:
1. Seed a file with N>0 chunks, use a BundleService whose create_bundle
   raises; publish_all_chunks must raise (a typed error), not return [].
2. A file with zero chunks is a legitimate empty publish: returns [],
   no error (the fix must not break that case).
3. E2E: POST /files/upload with publish=True where bundle creation fails
   must NOT return 200 with empty bundle ids.
"""

import importlib
import io
import sqlite3

import pytest
from fastapi.testclient import TestClient

import file_chunking.database.schema as fc_schema
from file_chunking.database import ManifestRepository
from file_chunking.main import app
from file_chunking.services import (
    ChunkPublisherService,
    ChunkStorageService,
    ChunkingService,
)


def _publish_error_type():
    mod = importlib.import_module("file_chunking.services.chunk_publisher_service")
    return getattr(mod, "ChunkPublishError", None)


class _FailingBundleService:
    """In-test fake of the BundleService interface: bundle creation always fails."""

    class _Crypto:
        def get_public_key_pem(self) -> str:
            return "fake-pem-for-test"

    def __init__(self):
        self.crypto_service = self._Crypto()
        self.create_calls = 0

    async def create_bundle(self, bundle_create):
        self.create_calls += 1
        raise RuntimeError("bundle store unavailable (simulated mesh outage)")


@pytest.fixture
async def temp_fc_db(tmp_path, monkeypatch):
    monkeypatch.setattr(fc_schema, "DB_PATH", tmp_path / "gap092.db")
    await fc_schema.init_db()
    yield
    await fc_schema.close_db()


async def _seed_file(tmp_path, content: bytes, name: str):
    """Create a manifest and store all its chunks for real."""
    manifest, chunks = ChunkingService().chunk_bytes(content, name, "text/plain")
    await ManifestRepository.create(manifest)
    storage = ChunkStorageService(storage_path=str(tmp_path / "chunks"))
    for meta, data in chunks:
        ok, err = await storage.store_chunk(meta, data)
        assert ok, err
    return manifest, storage


async def test_publish_all_chunks_raises_on_total_failure(temp_fc_db, tmp_path):
    """Total publish failure must be distinguishable from an empty publish."""
    err_type = _publish_error_type()
    assert err_type is not None, (
        "ChunkPublishError type does not exist — publish failures are still swallowed"
    )

    manifest, storage = await _seed_file(tmp_path, b"M" * 2048, "gap092.txt")
    failing_bundles = _FailingBundleService()
    publisher = ChunkPublisherService(failing_bundles, storage)

    with pytest.raises(err_type):
        await publisher.publish_all_chunks(manifest.fileHash)

    # prove chunks existed and creation was actually attempted
    assert failing_bundles.create_calls > 0


async def test_publish_all_chunks_legitimate_empty_returns_list(temp_fc_db, tmp_path):
    """A file with no chunks is a legitimate empty publish: [] with no error."""
    manifest, storage = await _seed_file(tmp_path, b"N" * 256, "gap092b.txt")
    publisher = ChunkPublisherService(_FailingBundleService(), storage)

    empty_hash = "file:sha256:" + "0" * 64  # no chunk rows for this file
    result = await publisher.publish_all_chunks(empty_hash)
    assert result == []


def test_upload_publish_failure_returns_non_2xx(tmp_path, monkeypatch):
    """E2E: upload with publish=True where bundle creation fails must not
    be reported as a successful publish."""
    import file_chunking.api.files as files_api

    monkeypatch.setattr(fc_schema, "DB_PATH", tmp_path / "gap092e2e.db")

    # keep chunk files out of the repo's data dir
    monkeypatch.setattr(
        files_api,
        "ChunkStorageService",
        lambda: ChunkStorageService(storage_path=str(tmp_path / "chunks")),
    )

    # make the app's bundle store genuinely unavailable: an empty sqlite
    # file (no `bundles` table) behind the app DB
    app_db = tmp_path / "app_no_bundles_table.db"
    sqlite3.connect(str(app_db)).close()
    monkeypatch.setenv("DB_PATH", str(app_db))

    with TestClient(app) as client:
        resp = client.post(
            "/files/upload",
            files={
                "file": ("gap092_e2e.txt", io.BytesIO(b"mesh data " * 100), "text/plain")
            },
            data={"publish": "true"},
        )

    assert resp.status_code >= 400, (
        f"publish failed silently; got {resp.status_code}: {resp.text[:300]}"
    )
    detail = resp.json().get("detail", "")
    assert "publish" in detail.lower(), detail
