"""Named camera sources are distinct from the station's units, locks and lights."""

from __future__ import annotations

import re
from typing import Any

from .api_errors import C300XAgentApiResponseError

_WHERE = re.compile(r"[0-9]+(?:#[0-9]+)*")


def normalize_video_sources(data: Any) -> dict[str, list[dict[str, Any]]]:
    """Keep only catalog IDs that refer to the address and kind actually reported."""

    if not isinstance(data, dict) or data.get("ok") is not True or not isinstance(data.get("items"), list):
        raise C300XAgentApiResponseError("device agent returned malformed camera catalog")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in data["items"]:
        if not isinstance(item, dict) or item.get("type") not in ("tvcc", "vde_camera"):
            continue
        where = item.get("where")
        if not isinstance(where, str) or len(where) > 23 or not _WHERE.fullmatch(where):
            continue
        source_id = f"{item['type']}_{where.replace('#', '_')}"
        if item.get("id") != source_id or source_id in seen:
            continue
        seen.add(source_id)
        name = item.get("name")
        items.append({"id": source_id, "type": item["type"], "where": where,
                      "name": name[:64] if isinstance(name, str) else "",
                      "executable": item.get("executable") is True})
    return {"items": items}
