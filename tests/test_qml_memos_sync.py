"""Run the real memo library against the stock memo model.

The stock model's remove() is the stock delete path: it deletes the memo on
the station. The memo page sync must therefore only mirror deletions the agent
itself reports, never treat a short or empty list as "these memos are gone".
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_memo_sync_only_removes_memos_the_agent_deleted() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    result = subprocess.run(
        [node, str(ROOT / "tests/qml/memos_sync.cjs")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "removes only agent-deleted memos passed" in result.stdout


def test_display_calls_follow_the_configured_ui_port() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    result = subprocess.run([node, str(ROOT / "tests/qml/ui_port.cjs")],
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
