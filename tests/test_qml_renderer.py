"""Exercise the renderer-only page with stand-ins for the agent and screen."""

import subprocess
from pathlib import Path


def test_renderer_page():
    subprocess.run(["node", str(Path(__file__).parent / "qml/renderer.cjs")], check=True, timeout=15)
