"""Runtime inventory recognizes distribution names behind snapshot imports."""

from __future__ import annotations

import importlib.util
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _inventory():
    spec = importlib.util.spec_from_file_location(
        "snapshot_sbom_runtime", ROOT / "scripts/sbom_runtime.py"
    )
    assert spec is not None and spec.loader is not None
    inventory = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(inventory)
    return inventory


def test_snapshot_sources_inventory_pillow(tmp_path: Path) -> None:
    root = ROOT
    inventory = _inventory()
    archive_path = tmp_path / "snapshots.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        for name in ("snapshot_capture.py", "snapshot_store.py"):
            archive.write(root / "custom_components/bticino_c300x" / name, name)
    with zipfile.ZipFile(archive_path) as archive:
        packages, relationships = inventory.runtime_inventory(archive)
    pillow = next(package for package in packages if package["name"] == "pillow")
    assert pillow["externalRefs"][0]["referenceLocator"] == "pkg:pypi/pillow"
    assert "versionInfo" not in pillow
    assert not any(package["name"] == "PIL" for package in packages)
    assert {
        "spdxElementId": "SPDXRef-Package-ha-bticino-c300x",
        "relationshipType": "DEPENDS_ON",
        "relatedSpdxElement": pillow["SPDXID"],
    } in relationships


def test_schema_validation_requires_probatio(tmp_path: Path) -> None:
    source = ROOT / "custom_components/bticino_c300x/schema_compat.py"
    with zipfile.ZipFile(tmp_path / "schema.zip", "w") as archive:
        archive.write(source, source.name)
    with zipfile.ZipFile(tmp_path / "schema.zip") as archive:
        packages, relationships = _inventory().runtime_inventory(archive)
    probatio = next(package for package in packages if package["name"] == "probatio")
    assert {
        "spdxElementId": "SPDXRef-Package-ha-bticino-c300x",
        "relationshipType": "DEPENDS_ON",
        "relatedSpdxElement": probatio["SPDXID"],
    } in relationships


def test_the_agent_declares_the_libgcc_routines_it_contains(tmp_path: Path) -> None:
    """NOTICE: the agent holds a few libgcc routines under GPL 3 with the runtime exception."""

    archive_path = tmp_path / "release.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("device_agent/armhf/c300x-agent-native", b"")
    with zipfile.ZipFile(archive_path) as archive:
        packages, _relationships = _inventory().runtime_inventory(archive)
    agent = next(package for package in packages if package["name"] == "c300x-agent-native")
    assert agent["licenseDeclared"] == (
        "Apache-2.0 AND GPL-3.0-or-later WITH GCC-exception-3.1 AND LGPL-2.1-or-later"
    )
    notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
    assert "GPL 3 or later" in notice and "GCC Runtime Library Exception 3.1" in notice
