"""Async JSON file helpers for C300X local analysis files."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from homeassistant.util.file import write_utf8_file_atomic


async def async_write_json_file(hass: Any, path: Path, payload: dict[str, Any]) -> None:
    """Write JSON through Home Assistant's executor when available."""

    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"

    def _write() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_utf8_file_atomic(str(path), text, private=True)

    await hass.async_add_executor_job(_write)
