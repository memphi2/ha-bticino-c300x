from __future__ import annotations

import asyncio
import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from custom_components.bticino_c300x import blueprint_installer as installer_module
from custom_components.bticino_c300x.blueprint_installer import (
    async_install_bundled_blueprints,
    install_bundled_blueprints,
)

ROOT = Path(__file__).resolve().parents[1]


def _release_samples(filename: str) -> list[Path]:
    return sorted((ROOT / "tests/fixtures/release_compat/blueprints" / filename).glob("*.yaml"))


def _legacy_release_bytes(filename: str) -> bytes:
    return _release_samples(filename)[0].read_bytes()


def test_install_bundled_blueprints_copies_missing_files(tmp_path: Path) -> None:
    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"

    result = install_bundled_blueprints(target)

    assert {path.name for path in result.installed} == {
        "calendar_display_reminder.yaml",
        "doorbell_call_android.yaml",
        "doorbell_call_ios.yaml",
        "doorbell_notification.yaml",
        "ring_capture.yaml",
        "auto_reply.yaml",
        "visitor_description_announcement.yaml",
    }
    assert result.updated == []
    assert result.removed == []
    assert result.changed is True
    assert (target / "ring_capture.yaml").exists()


def test_install_bundled_blueprints_updates_existing_managed_files(
    tmp_path: Path,
    monkeypatch,
) -> None:
    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    source = tmp_path / "source"
    source.mkdir()
    bundled = source / "ring_capture.yaml"
    bundled.write_text("old bundled blueprint\n", encoding="utf-8")
    monkeypatch.setattr(installer_module, "_SOURCE_DIR", source)

    installed = install_bundled_blueprints(target)
    assert target / "ring_capture.yaml" in installed.installed

    bundled.write_text("new bundled blueprint\n", encoding="utf-8")

    result = install_bundled_blueprints(target)

    existing = target / "ring_capture.yaml"
    assert existing.read_text(encoding="utf-8") == "new bundled blueprint\n"
    assert existing in result.updated
    assert existing not in result.installed


def test_install_bundled_blueprints_preserves_customized_bundled_file(
    tmp_path: Path,
) -> None:
    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    target.mkdir(parents=True)
    existing = target / "ring_capture.yaml"
    existing.write_text("user edited\n", encoding="utf-8")

    result = install_bundled_blueprints(target)

    assert existing.read_text(encoding="utf-8") == "user edited\n"
    assert existing not in result.updated
    assert existing not in result.installed
    assert (target / "doorbell_notification.yaml").exists()


def test_install_bundled_blueprints_preserves_modified_managed_files(
    tmp_path: Path,
) -> None:
    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    installed = install_bundled_blueprints(target)
    assert installed.installed
    existing = target / "ring_capture.yaml"
    existing.write_text("user edited after install\n", encoding="utf-8")

    result = install_bundled_blueprints(target)

    assert existing.read_text(encoding="utf-8") == "user edited after install\n"
    assert existing not in result.updated
    assert existing not in result.installed


def test_install_bundled_blueprints_preserves_extra_files(tmp_path: Path) -> None:
    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    target.mkdir(parents=True)
    extra = target / "local_experiment.yaml"
    extra.write_text("user edited\n", encoding="utf-8")

    result = install_bundled_blueprints(target)

    assert extra.read_text(encoding="utf-8") == "user edited\n"
    assert extra not in result.installed
    assert extra not in result.updated


def test_install_bundled_blueprints_removes_obsolete_bundles(tmp_path: Path) -> None:
    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    target.mkdir(parents=True)
    obsolete_files = {
        target / "doorbell_call_mobile_dashboard.yaml",
        target / "doorbell_call_notification.yaml",
        target / "ring_capture_wyoming.yaml",
    }
    for obsolete in obsolete_files:
        obsolete.write_text("old bundled blueprint\n", encoding="utf-8")
    (target / ".bticino_c300x_blueprints.json").write_text(json.dumps({
        "files": {path.name: sha256(path.read_bytes()).hexdigest() for path in obsolete_files},
    }))

    result = install_bundled_blueprints(target)

    assert all(not obsolete.exists() for obsolete in obsolete_files)
    assert set(result.removed) == obsolete_files


def test_preserve_customized_and_untracked_obsolete_blueprints(tmp_path):
    target = tmp_path / "blueprints"
    target.mkdir()
    files = [target / "doorbell_call_mobile_dashboard.yaml", target / "doorbell_call_notification.yaml",
             target / "ring_capture_wyoming.yaml"]
    for path in files:
        path.write_text("user customization\n")
    (target / ".bticino_c300x_blueprints.json").write_text(json.dumps({
        "files": {files[0].name: sha256(b"original").hexdigest(), files[2].name: sha256(b"shipped").hexdigest()},
    }))
    result = install_bundled_blueprints(target)
    assert result.removed == []
    assert all(path.read_text() == "user customization\n" for path in files)


def test_async_install_bundled_blueprints_reloads_running_automations(
    tmp_path: Path,
) -> None:
    calls: list[tuple[str, str, dict[str, object], bool]] = []
    tasks: list[asyncio.Task[None]] = []

    class _Services:
        def has_service(self, domain: str, service: str) -> bool:
            return domain == "automation" and service == "reload"

        async def async_call(
            self,
            domain: str,
            service: str,
            data: dict[str, object],
            *,
            blocking: bool,
        ) -> None:
            calls.append((domain, service, data, blocking))

    class _Hass:
        is_running = True
        services = _Services()
        bus = SimpleNamespace(async_listen_once=lambda *_args: None)

        def __init__(self) -> None:
            self.config = SimpleNamespace(
                path=lambda *parts: str(tmp_path.joinpath(*parts))
            )

        async def async_add_executor_job(self, func, *args):  # type: ignore[no-untyped-def]
            return func(*args)

        def async_create_task(self, coro):  # type: ignore[no-untyped-def]
            task = asyncio.create_task(coro)
            tasks.append(task)
            return task

    async def _run() -> None:
        await async_install_bundled_blueprints(_Hass())  # type: ignore[arg-type]
        await asyncio.gather(*tasks)

    asyncio.run(_run())

    assert calls == [("automation", "reload", {}, False)]


def test_install_bundled_blueprints_updates_pristine_pre_manifest_copies(
    tmp_path: Path,
) -> None:
    """Installs from before the manifest (1.8.0) have no manifest entry, so an
    untouched old blueprint looked customized and would never receive another
    fix. A copy matching known shipped content is adopted and updated."""

    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    target.mkdir(parents=True)
    legacy = target / "doorbell_call_android.yaml"
    legacy_bytes = _legacy_release_bytes("doorbell_call_android.yaml")
    legacy.write_bytes(legacy_bytes)
    packaged = (
        installer_module._SOURCE_DIR / "doorbell_call_android.yaml"
    ).read_bytes()
    assert legacy_bytes != packaged

    result = install_bundled_blueprints(target)

    assert legacy.read_bytes() == packaged
    assert legacy in result.updated


def test_install_bundled_blueprints_still_preserves_unknown_pre_manifest_edits(
    tmp_path: Path,
) -> None:
    """Adoption is by known content only: an edited pre-manifest file does not
    match any shipped digest and must survive untouched."""

    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    target.mkdir(parents=True)
    edited = target / "doorbell_call_android.yaml"
    edited.write_bytes(
        _legacy_release_bytes("doorbell_call_android.yaml") + b"\n# my edit\n"
    )

    result = install_bundled_blueprints(target)

    assert edited.read_bytes().endswith(b"# my edit\n")
    assert edited not in result.updated


def test_legacy_shipped_digests_match_real_release_history() -> None:
    """Verify the allowlist against the shipped blueprint bytes."""

    for filename, digests in installer_module._LEGACY_SHIPPED_DIGESTS.items():
        assert digests == {sha256(path.read_bytes()).hexdigest() for path in _release_samples(filename)}, filename
        assert (installer_module._SOURCE_DIR / filename).exists() or filename == "strict_phrase_decision.yaml"


def test_retire_only_pristine_phrase_blueprint(tmp_path):
    name = "strict_phrase_decision.yaml"
    old = tmp_path / name
    old.write_bytes(_legacy_release_bytes(name))
    assert old in install_bundled_blueprints(tmp_path).removed
    assert not old.exists()
    old.write_bytes(b"customized")
    assert old not in install_bundled_blueprints(tmp_path).removed
    assert old.read_bytes() == b"customized"


def test_install_bundled_blueprints_keeps_a_deliberate_downgrade(
    tmp_path: Path,
) -> None:
    """Restoring an older shipped blueprint is the usual workaround when a new
    one breaks a setup. With a manifest entry that choice is tracked, so legacy
    content must not be adopted back over it."""

    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    install_bundled_blueprints(target)
    downgraded = target / "doorbell_call_android.yaml"
    legacy_bytes = _legacy_release_bytes("doorbell_call_android.yaml")
    downgraded.write_bytes(legacy_bytes)

    result = install_bundled_blueprints(target)

    assert downgraded.read_bytes() == legacy_bytes
    assert downgraded not in result.updated


def test_unwritable_blueprint_folder_does_not_block_setup(tmp_path: Path) -> None:
    """The blueprints are optional: a folder that cannot be written is logged
    and skipped, and no automation reload is requested."""

    reloads: list[str] = []

    async def _refused(func, *args):  # type: ignore[no-untyped-def]
        raise PermissionError

    hass = SimpleNamespace(
        is_running=True,
        config=SimpleNamespace(path=lambda *parts: str(tmp_path.joinpath(*parts))),
        async_add_executor_job=_refused,
        async_create_task=lambda coro: reloads.append("reload") or coro.close(),
    )

    asyncio.run(async_install_bundled_blueprints(hass))  # type: ignore[arg-type]

    assert reloads == []


def test_linked_or_folder_targets_are_left_alone(tmp_path: Path) -> None:
    """A link in place of a managed copy is not written through, and a folder
    in its place does not stop the other blueprints."""

    target = tmp_path / "blueprints" / "automation" / "bticino_c300x"
    install_bundled_blueprints(target)
    names = sorted(p.name for p in installer_module._SOURCE_DIR.glob("*.yaml"))
    linked, folder = target / names[0], target / names[1]
    outside = tmp_path / "outside.yaml"
    outside.write_bytes(linked.read_bytes())
    linked.unlink()
    linked.symlink_to(outside)
    folder.unlink()
    folder.mkdir()
    manifest_path = target / installer_module._MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text())
    manifest["files"][names[0]] = sha256(b"older").hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    outside.write_bytes(b"older")
    (target / names[2]).unlink()

    result = install_bundled_blueprints(target)

    assert outside.read_bytes() == b"older" and linked.is_symlink()
    assert folder.is_dir()
    assert result.installed == [target / names[2]] and result.updated == []
