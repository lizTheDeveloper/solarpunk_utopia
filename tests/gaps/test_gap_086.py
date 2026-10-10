"""
GAP-086: Library Cache Tags Not Retrieved.

On re-access, _increment_access_count recomputed the priority score with
tags=[] (a TODO said "Get tags from manifest"), so tag-boosted files
silently lost their 2.0x/1.5x multiplier on every access after the first.

Acceptance:
1. Create a manifest with tags=['education'] and add_to_cache (initial
   priority_score includes the 2.0x education boost).
2. Re-access the same file_hash so _increment_access_count runs
   (access_count 1 -> 2).
3. The stored priority_score must equal
   _calculate_priority_score(file_size, 2, ['education']) — i.e. the boost
   survives re-access.
"""

import pytest

import file_chunking.database.schema as fc_schema
from file_chunking.database import ManifestRepository
from file_chunking.database.schema import get_db
from file_chunking.services import ChunkingService, ChunkStorageService, LibraryCacheService


@pytest.fixture
async def temp_fc_db(tmp_path, monkeypatch):
    monkeypatch.setattr(fc_schema, "DB_PATH", tmp_path / "gap086.db")
    await fc_schema.init_db()
    yield
    await fc_schema.close_db()


async def test_reaccess_preserves_tag_priority_boost(temp_fc_db, tmp_path):
    """Education-tagged file keeps its 2.0x boost after a second access."""
    content = b"A" * (1024 * 1024)  # 1 MB -> 2 chunks at default 512KB
    manifest, _ = ChunkingService().chunk_bytes(
        content, "gap086_guide.txt", "text/plain", tags=["education"]
    )
    assert manifest.tags == ["education"]
    await ManifestRepository.create(manifest)

    cache = LibraryCacheService(
        ChunkStorageService(storage_path=str(tmp_path / "chunks"))
    )

    # Initial add: access_count=1, boosted score
    ok, err = await cache.add_to_cache(manifest.fileHash)
    assert ok, err

    # Re-access: access_count 1 -> 2, score recomputed
    ok, err = await cache.add_to_cache(manifest.fileHash)
    assert ok, err

    db = await get_db()
    cursor = await db.execute(
        "SELECT access_count, priority_score FROM library_cache WHERE file_hash = ?",
        (manifest.fileHash,),
    )
    row = await cursor.fetchone()
    assert row is not None, "file missing from library_cache"
    access_count, stored_score = row[0], row[1]

    assert access_count == 2
    expected = cache._calculate_priority_score(manifest.fileSize, 2, ["education"])
    unboosted = cache._calculate_priority_score(manifest.fileSize, 2, [])

    # sanity: the education boost actually changes the score
    assert expected != unboosted

    # acceptance: stored score must still carry the tag boost
    assert stored_score == pytest.approx(expected)
    assert stored_score != pytest.approx(unboosted)
