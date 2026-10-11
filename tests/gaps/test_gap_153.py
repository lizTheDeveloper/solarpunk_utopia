"""GAP-153 acceptance: adaptive ValueFlows sync (online -> local cache).

The real assertions are a vitest (jsdom) suite: global fetch is mocked so
the online API succeeds, then the same data must be readable from the local
SQLite cache after setPreferLocal(true). The native Capacitor SQLite
boundary is faked in-test with node:sqlite; everything else runs for real.
This file runs that vitest suite so the per-gap acceptance test is part of
the pytest run.
"""
import subprocess
from pathlib import Path

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
TEST_FILE = "src/api/gap-153.test.ts"


def test_gap_153_online_data_synced_to_local():
    result = subprocess.run(
        ["npx", "vitest", "run", TEST_FILE],
        cwd=FRONTEND_DIR,
        capture_output=True,
        text=True,
        timeout=600,
    )
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    assert result.returncode == 0, output
