"""GAP-140 acceptance: logged-out visitors are never treated as 'demo-user'.

The real assertions are a vitest + Testing Library suite (frontend tests
live in frontend/src/**/*.test.tsx), driven through the public page
components with useAuth mocked to a logged-out state and one fixture item
per page carrying the literal id 'demo-user'. This file runs that vitest
suite so the per-gap acceptance test is part of the pytest run.
"""
import subprocess
from pathlib import Path

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
TEST_FILE = "src/pages/gap-140.test.tsx"


def test_gap_140_no_demo_user_fallback():
    result = subprocess.run(
        ["npx", "vitest", "run", TEST_FILE],
        cwd=FRONTEND_DIR,
        capture_output=True,
        text=True,
        timeout=600,
    )
    output = (result.stdout or "") + "\n" + (result.stderr or "")
    assert result.returncode == 0, output
