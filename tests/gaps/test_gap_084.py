"""
GAP-084: File Chunking list-all-downloads not implemented.

The GET /downloads/ endpoint exposes active_only but the active_only=False
branch was a facade: it called the same get_active_downloads() query, so
completed/failed downloads could never be listed.

Acceptance:
1. Create a download record via DownloadRepository.create.
2. Mark it COMPLETED.
3. GET /downloads/?active_only=false must return that completed download's
   requestId.
4. The default (active_only=true) list must still exclude it.
"""

from fastapi.testclient import TestClient

import file_chunking.database.schema as fc_schema
from file_chunking.database import DownloadRepository, ManifestRepository
from file_chunking.main import app
from file_chunking.models import (
    DownloadProgress,
    DownloadStatus,
    FileDownloadStatus,
)
from file_chunking.services import ChunkingService


async def _seed_completed_download(manifest, request_id: str, output_path: str) -> None:
    download = FileDownloadStatus(
        fileHash=manifest.fileHash,
        fileName=manifest.fileName,
        fileSize=manifest.fileSize,
        requestId=request_id,
        status=DownloadStatus.DOWNLOADING,
        manifestReceived=True,
        progress=DownloadProgress(
            totalChunks=manifest.chunkCount,
            receivedChunks=manifest.chunkCount,
            missingChunks=[],
            totalBytes=manifest.fileSize,
            bytesReceived=manifest.fileSize,
            percentComplete=100.0,
        ),
        outputPath=output_path,
    )
    await DownloadRepository.create(download)
    download.mark_completed(output_path)
    await DownloadRepository.update(download)
    assert download.status == DownloadStatus.COMPLETED


async def test_list_all_downloads_includes_completed(tmp_path, monkeypatch):
    """active_only=false must return completed downloads; default must not."""
    monkeypatch.setattr(fc_schema, "DB_PATH", tmp_path / "gap084.db")

    with TestClient(app) as client:
        # --- seed through public repository interface ---
        # a manifest row is required (downloads.file_hash has an FK to it)
        manifest, _ = ChunkingService().chunk_bytes(
            b"x" * 1024, "gap084.txt", "text/plain"
        )
        await ManifestRepository.create(manifest)

        await _seed_completed_download(
            manifest, "req-gap084-completed", str(tmp_path / "out.bin")
        )

        # A failed download must also be listable with active_only=false
        failed_manifest, _ = ChunkingService().chunk_bytes(
            b"y" * 512, "gap084b.txt", "text/plain"
        )
        await ManifestRepository.create(failed_manifest)
        failed = FileDownloadStatus(
            fileHash=failed_manifest.fileHash,
            fileName=failed_manifest.fileName,
            fileSize=failed_manifest.fileSize,
            requestId="req-gap084-failed",
            status=DownloadStatus.DOWNLOADING,
            outputPath=str(tmp_path / "out2.bin"),
        )
        await DownloadRepository.create(failed)
        failed.mark_failed("simulated failure")
        await DownloadRepository.update(failed)

        # sanity: the completed download exists and is really completed
        stored = await DownloadRepository.get("req-gap084-completed")
        assert stored is not None
        assert stored.status == DownloadStatus.COMPLETED

        # --- acceptance: list ALL downloads ---
        resp_all = client.get("/downloads/", params={"active_only": "false"})
        assert resp_all.status_code == 200, resp_all.text
        all_ids = [d["requestId"] for d in resp_all.json()]
        assert "req-gap084-completed" in all_ids
        assert "req-gap084-failed" in all_ids

        # --- regression: active listing must still exclude finished downloads ---
        resp_active = client.get("/downloads/")
        assert resp_active.status_code == 200, resp_active.text
        active_ids = [d["requestId"] for d in resp_active.json()]
        assert "req-gap084-completed" not in active_ids
        assert "req-gap084-failed" not in active_ids
