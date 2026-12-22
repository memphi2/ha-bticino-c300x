from __future__ import annotations

import asyncio
import json
import re
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from custom_components.bticino_c300x import agent_update, maintenance_busy
from custom_components.bticino_c300x.agent_update import (
    UPDATE_STATE_INCOMPATIBLE,
    UPDATE_STATE_UNKNOWN,
    UPDATE_STATE_UP_TO_DATE,
    UPDATE_STATE_UPDATE_AVAILABLE,
    AgentUpdateState,
    agent_update_repair_placeholders,
    async_apply_packaged_agent_update,
    compare_agent_bundle,
    load_packaged_bundle_metadata,
)


def test_compare_agent_bundle_detects_matching_bundle() -> None:
    state = compare_agent_bundle(
        {
            "version": "0.3.1",
            "api_version": "1",
            "agent": {
                "bundle_hash": "sha256:abc",
                "self_update_supported": True,
            },
        },
        {
            "agent_version": "0.3.1",
            "api_version": "1",
            "bundle_hash": "sha256:abc",
        },
    )

    assert state.state == UPDATE_STATE_UP_TO_DATE
    assert not state.update_required


def test_compare_agent_bundle_detects_missing_bundle() -> None:
    state = compare_agent_bundle(
        {"version": "0.3.1", "api_version": "1", "agent": {}},
        None,
    )

    assert state.state == UPDATE_STATE_UNKNOWN
    assert state.reason == "bundle_missing"


def test_matching_metadata_does_not_hide_pending_payload_after_reload() -> None:
    state = compare_agent_bundle(
        {"version": "1.9.9", "api_version": "1", "agent": {
            "bundle_hash": "sha256:abc", "self_update_supported": True,
            "self_update_file_set_version": 2,
        }},
        {"agent_version": "1.9.9", "api_version": "1",
         "bundle_hash": "sha256:abc", "update_file_set_version": 2},
        payload_bootstrap_pending=True,
    )
    assert state.update_required
    assert state.self_update_repair_supported
    assert not state.payload_bootstrap_required
    assert state.reason == "payload_bootstrap_pending"


@pytest.mark.parametrize("installed_file_set", [None, 1, 2, 3, True, "2"])
def test_compare_agent_bundle_requires_compatible_updater_file_set(
    installed_file_set: Any,
) -> None:
    agent = {"self_update_supported": True}
    if installed_file_set is not None:
        agent["self_update_file_set_version"] = installed_file_set
    state = compare_agent_bundle(
        {"version": "1.9.7", "api_version": "1", "agent": agent},
        {"agent_version": "1.9.9", "api_version": "1", "update_file_set_version": 2},
    )
    supported = type(installed_file_set) is int and installed_file_set >= 2
    assert state.self_update_repair_supported
    assert state.self_update_supported
    assert state.payload_bootstrap_required is not supported
    assert state.update_required


@pytest.mark.parametrize("installed_file_set", [None, 1, 2, 3, 4, 5, 6, True, "6"])
@pytest.mark.parametrize("target_file_set", [4, 5, 6])
@pytest.mark.parametrize("matching_hash", [False, True])
def test_distribution_bundle_requires_new_updater_even_with_matching_hash(
    installed_file_set: Any, matching_hash: bool, target_file_set: int,
) -> None:
    agent = {"self_update_supported": True, "bundle_hash": "sha256:new" if matching_hash else "sha256:old"}
    if installed_file_set is not None:
        agent["self_update_file_set_version"] = installed_file_set
    state = compare_agent_bundle(
        {"version": "2.4.0", "api_version": "1", "agent": agent},
        {"agent_version": "2.4.1", "api_version": "1", "bundle_hash": "sha256:new",
         "update_file_set_version": target_file_set},
    )
    assert state.update_required
    assert state.self_update_repair_supported
    assert state.payload_bootstrap_required is not (
        type(installed_file_set) is int and installed_file_set >= target_file_set
    )


def test_load_packaged_bundle_metadata_rejects_missing_invalid_and_non_object(
    tmp_path: Path,
) -> None:
    missing = tmp_path / "missing.json"
    invalid = tmp_path / "invalid.json"
    non_object = tmp_path / "non-object.json"
    invalid.write_text("{", encoding="utf-8")
    non_object.write_text("[]", encoding="utf-8")

    assert load_packaged_bundle_metadata(missing) is None
    assert load_packaged_bundle_metadata(invalid) is None
    assert load_packaged_bundle_metadata(non_object) is None


def test_compare_agent_bundle_requires_self_update_support() -> None:
    state = compare_agent_bundle(
        {
            "version": "0.3.1",
            "api_version": "1",
            "agent": {"self_update_supported": False},
        },
        {"agent_version": "0.3.1", "api_version": "1", "bundle_hash": "sha256:abc"},
    )

    assert state.state == UPDATE_STATE_INCOMPATIBLE
    assert state.update_required
    assert state.reason == "self_update_not_supported"
    assert state.repair_fixable
    assert not state.self_update_repair_supported


def test_compare_agent_bundle_accepts_matching_bundle_without_maintenance() -> None:
    state = compare_agent_bundle(
        {
            "version": "0.3.1",
            "api_version": "1",
            "agent": {
                "bundle_hash": "sha256:abc",
                "self_update_supported": False,
            },
        },
        {
            "agent_version": "0.3.1",
            "api_version": "1",
            "bundle_hash": "sha256:abc",
        },
    )

    assert state.state == UPDATE_STATE_UP_TO_DATE
    assert not state.update_required
    assert state.reason == "bticino_c300x"


def test_compare_agent_bundle_detects_version_mismatch() -> None:
    state = compare_agent_bundle(
        {
            "version": "0.2.0",
            "api_version": "1",
            "agent": {"self_update_supported": True},
        },
        {"agent_version": "0.3.1", "api_version": "1", "bundle_hash": "sha256:abc"},
    )

    assert state.state == UPDATE_STATE_UPDATE_AVAILABLE
    assert state.reason == "version_mismatch"
    assert state.repair_fixable
    assert state.self_update_repair_supported


def test_compare_agent_bundle_detects_version_and_api_metadata_problems() -> None:
    missing_version = compare_agent_bundle(
        {"api_version": "1", "agent": {"self_update_supported": True}},
        {"api_version": "1", "bundle_hash": "sha256:abc"},
    )
    api_mismatch = compare_agent_bundle(
        {
            "version": "0.3.1",
            "api_version": "3",
            "agent": {"self_update_supported": True},
        },
        {"agent_version": "0.3.1", "api_version": "2", "bundle_hash": "sha256:abc"},
    )
    hash_mismatch = compare_agent_bundle(
        {
            "version": "0.3.1",
            "api_version": "1",
            "agent": {
                "bundle_hash": "sha256:installed",
                "self_update_supported": True,
            },
        },
        {
            "agent_version": "0.3.1",
            "api_version": "1",
            "bundle_hash": "sha256:available",
        },
    )

    assert missing_version.state == UPDATE_STATE_UNKNOWN
    assert missing_version.reason == "version_missing"
    assert api_mismatch.state == UPDATE_STATE_INCOMPATIBLE
    assert api_mismatch.reason == "api_version_mismatch"
    assert hash_mismatch.state == UPDATE_STATE_UPDATE_AVAILABLE
    assert hash_mismatch.reason == "bundle_hash_mismatch"


def test_compare_agent_bundle_repairs_missing_installed_manifest() -> None:
    state = compare_agent_bundle(
        {
            "version": "0.3.1",
            "api_version": "1",
            "agent": {"self_update_supported": True},
        },
        {"agent_version": "0.3.1", "api_version": "1", "bundle_hash": "sha256:abc"},
    )

    assert state.state == UPDATE_STATE_UPDATE_AVAILABLE
    assert state.update_required
    assert state.repair_fixable
    assert state.self_update_repair_supported
    assert state.reason == "installed_bundle_manifest_missing"


def test_agent_update_repair_placeholders_include_hashes_path_and_patch_status() -> None:
    placeholders = agent_update_repair_placeholders(
        AgentUpdateState(
            state=UPDATE_STATE_UPDATE_AVAILABLE,
            installed_version="0.4.0",
            available_version="0.5.0",
            installed_api_version="1",
            available_api_version="1",
            installed_bundle_hash="sha256:installed-bundle",
            available_bundle_hash="sha256:available-bundle",
            self_update_supported=True,
            reason="bundle_hash_mismatch",
        ),
        type("Runtime", (), {"qml_patch_status": {"state": "patched"}})(),
    )

    assert placeholders["installed_bundle_hash"] == "sha256:insta"
    assert placeholders["available_bundle_hash"] == "sha256:avail"
    assert placeholders["update_path"] == "self-update"
    assert placeholders["qml_patch_status"] == "patched"


def test_agent_update_repair_placeholders_report_no_update_path() -> None:
    placeholders = agent_update_repair_placeholders(
        AgentUpdateState(
            state=UPDATE_STATE_UP_TO_DATE,
            installed_version="1.1.0",
            available_version="1.1.0",
        )
    )

    assert placeholders["update_path"] == "none"


def test_agent_update_repair_placeholders_cover_unknown_and_patch_boolean_states() -> None:
    unknown = agent_update_repair_placeholders(None, object())
    patched = agent_update_repair_placeholders(
        None,
        type("Runtime", (), {"qml_patch_status": {"patched": True}})(),
    )
    original = agent_update_repair_placeholders(
        None,
        type("Runtime", (), {"qml_patch_status": {"patched": False}})(),
    )

    assert unknown["installed_version"] == "unknown"
    assert unknown["update_path"] == "unknown"
    assert unknown["qml_patch_status"] == "unknown"
    assert patched["qml_patch_status"] == "patched"
    assert original["qml_patch_status"] == "original"


class FakeUpdateApi:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def async_validate_setup(self) -> dict[str, Any]:
        return {"model": "C300X"}

    async def async_prepare_agent_update(
        self,
        *,
        bundle_hash: str,
        agent_version: str,
    ) -> dict[str, Any]:
        self.calls.append(
            ("prepare", {"bundle_hash": bundle_hash, "agent_version": agent_version})
        )
        return {"ok": True}

    async def async_upload_agent_update_chunk(
        self,
        *,
        path: str,
        sha256: str,
        mode: str,
        offset: int,
        data: bytes,
        final: bool,
    ) -> dict[str, Any]:
        self.calls.append(
            (
                "upload",
                {
                    "path": path,
                    "sha256": sha256,
                    "mode": mode,
                    "offset": offset,
                    "data": data,
                    "final": final,
                },
            )
        )
        return {"ok": True}

    async def async_apply_agent_update(self, *, bundle_hash: str) -> dict[str, Any]:
        self.calls.append(("apply", {"bundle_hash": bundle_hash}))
        return {"ok": True}


class FakeHass:
    def __init__(self) -> None:
        self.executor_jobs = 0

    async def async_add_executor_job(self, target, *args):  # noqa: ANN001
        self.executor_jobs += 1
        return target(*args)


@pytest.mark.parametrize("failure", [
    "busy_once", "busy_always", "transport", "wrapped_transport", "other_http",
    "other_conflict", "apply_busy_once", "apply_busy", "upload_busy",
])
def test_update_retries_only_busy_rejections(monkeypatch, failure) -> None:
    from unittest.mock import AsyncMock

    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    clock = [0.0]
    sleeps = []

    async def sleep(delay):
        sleeps.append(delay)
        clock[0] += delay

    monkeypatch.setattr(maintenance_busy, "monotonic", lambda: clock[0])
    monkeypatch.setattr(maintenance_busy.asyncio, "sleep", sleep)
    busy = C300XAgentApiConnectionError("device agent returned HTTP 409: maintenance_busy", http_status=409, agent_state="maintenance_busy")
    error = {
        "transport": C300XAgentApiConnectionError("device-agent request timed out"),
        "other_http": C300XAgentApiConnectionError("device agent returned HTTP 500: maintenance_busy"),
        "other_conflict": C300XAgentApiConnectionError("device agent returned HTTP 409: update_conflict"),
    }.get(failure, busy)
    if failure == "wrapped_transport":
        # A transport error whose text reads like the refusal is no refusal.
        error = C300XAgentApiConnectionError("device agent returned HTTP 409: maintenance_busy")
        error.__cause__ = TimeoutError()
    prepare = AsyncMock(return_value={"ok": True})
    if failure == "busy_once":
        prepare.side_effect = [busy, {"ok": True}]
    elif failure in {"busy_always", "transport", "wrapped_transport", "other_http", "other_conflict"}:
        prepare.side_effect = error
    api = FakeUpdateApi()
    monkeypatch.setattr(api, "async_prepare_agent_update", prepare)
    apply = AsyncMock(return_value={"ok": True}, side_effect=busy if failure == "apply_busy" else None)
    if failure == "apply_busy_once":
        apply.side_effect = [busy, {"ok": True}]
    monkeypatch.setattr(api, "async_apply_agent_update", apply)
    upload = AsyncMock(side_effect=busy if failure == "upload_busy" else None)
    monkeypatch.setattr(agent_update, "_async_upload_bundle_file", upload)
    monkeypatch.setattr(agent_update, "_async_read_file_bytes", AsyncMock(return_value=b"{}"))
    monkeypatch.setattr(agent_update, "async_load_packaged_bundle_metadata", AsyncMock(return_value={
        "agent_version": "2.2.0", "bundle_hash": "sha256:test", "files": [],
    }))

    if failure == "busy_once":
        assert asyncio.run(async_apply_packaged_agent_update(FakeHass(), api)) == {"ok": True}
        assert prepare.await_count == 2
        assert sleeps == [1.0]
        assert upload.await_count == apply.await_count == 1
    elif failure == "apply_busy_once":
        # The agent restarts nothing before it admits the apply request, so a
        # busy rejection there is as safe to wait out as one for prepare.
        assert asyncio.run(async_apply_packaged_agent_update(FakeHass(), api)) == {"ok": True}
        assert prepare.await_count == upload.await_count == 1
        assert apply.await_count == 2
        assert sleeps == [1.0]
    else:
        with pytest.raises(C300XAgentApiConnectionError) as raised:
            asyncio.run(async_apply_packaged_agent_update(FakeHass(), api))
        assert raised.value is error
        if failure in {"busy_always", "apply_busy"}:
            waited = prepare if failure == "busy_always" else apply
            pauses = int(maintenance_busy.MAINTENANCE_BUSY_WAIT_SECONDS)
            assert waited.await_count == pauses + 1  # one-second pauses and a last try
            assert sum(sleeps) == maintenance_busy.MAINTENANCE_BUSY_WAIT_SECONDS == 47
        else:
            assert prepare.await_count == 1
            assert sleeps == []
        assert apply.await_count == (48 if failure == "apply_busy" else 0)
        assert upload.await_count == (1 if failure in {"apply_busy", "upload_busy"} else 0)


@pytest.mark.parametrize("busy_first", [False, True])
def test_busy_budget_does_not_cancel_admitted_request(monkeypatch, busy_first) -> None:
    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    clock = [0.0]
    calls = []
    sleeps = []

    def forbidden_timeout(*args):
        pytest.fail("busy retry must not impose an action timeout")

    async def sleep(delay):
        sleeps.append(delay)
        clock[0] += delay

    async def action():
        calls.append(clock[0])
        clock[0] += 20.0
        if busy_first and len(calls) == 1:
            raise C300XAgentApiConnectionError("device agent returned HTTP 409: maintenance_busy", http_status=409, agent_state="maintenance_busy")
        return {"ok": True}

    monkeypatch.setattr(maintenance_busy, "monotonic", lambda: clock[0])
    monkeypatch.setattr(maintenance_busy.asyncio, "sleep", sleep)
    monkeypatch.setattr(maintenance_busy.asyncio, "timeout", forbidden_timeout)

    assert asyncio.run(maintenance_busy.async_retry_maintenance_busy(action)) == {"ok": True}
    assert calls == ([0.0, 21.0] if busy_first else [0.0])
    assert sleeps == ([1.0] if busy_first else [])


@pytest.mark.parametrize("disconnects", [1, 2])
@pytest.mark.parametrize("closed_by", ["close", "reset"])
def test_disconnect_restarts_only_the_partial_file(tmp_path, monkeypatch, disconnects, closed_by):
    from aiohttp import ClientOSError, ServerDisconnectedError

    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    monkeypatch.setattr(agent_update, "COMPONENT_DIR", tmp_path)
    manifest = tmp_path / "device_agent/bundle.json"
    manifest.parent.mkdir()
    monkeypatch.setattr(agent_update, "BUNDLE_MANIFEST", manifest)
    files = {"first": b"first", "second": b"a" * 2048 + b"last"}
    for path, data in files.items():
        (tmp_path / path).write_bytes(data)
    manifest.write_text(json.dumps({
        "bundle_hash": "sha256:test", "agent_version": "4.0.0",
        "files": [{"path": key, "sha256": sha256(data).hexdigest()} for key, data in files.items()],
    }))
    api = FakeUpdateApi()
    attempts = []
    staged = bytearray()

    async def upload(**chunk):
        path, offset = chunk["path"], chunk["offset"]
        attempts.append((path, offset))
        if path == "second":
            if not offset:
                staged.clear()
            assert len(staged) == offset
            staged.extend(chunk["data"])
            if offset and attempts.count((path, offset)) <= disconnects:
                raise C300XAgentApiConnectionError("lost reply") from (
                    ServerDisconnectedError() if closed_by == "close" else ClientOSError(104, "Connection reset by peer")
                )
        return {"ok": True}

    monkeypatch.setattr(api, "async_upload_agent_update_chunk", upload)
    if disconnects == 1:
        asyncio.run(async_apply_packaged_agent_update(FakeHass(), api))
        assert [name for name, _ in api.calls] == ["prepare", "apply"]
        assert attempts.pop() == ("device_agent/bundle.json", 0)
    else:
        with pytest.raises(C300XAgentApiConnectionError, match="upload interrupted"):
            asyncio.run(async_apply_packaged_agent_update(FakeHass(), api))
        assert [name for name, _ in api.calls] == ["prepare"]
    assert attempts == [("first", 0)] + [("second", 0), ("second", 2048)] * 2
    assert staged == files["second"]


def test_upload_waits_out_a_busy_agent_and_resends_the_same_chunk(tmp_path, monkeypatch) -> None:
    from unittest.mock import AsyncMock

    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    component = tmp_path / "bticino_c300x"
    payload = component / "device_agent" / "payload.bin"
    payload.parent.mkdir(parents=True)
    data = b"x" * (agent_update.UPLOAD_CHUNK_SIZE + 5)
    payload.write_bytes(data)
    monkeypatch.setattr(agent_update, "COMPONENT_DIR", component)
    monkeypatch.setattr(maintenance_busy.asyncio, "sleep", AsyncMock())
    busy = C300XAgentApiConnectionError("device agent returned HTTP 409: maintenance_busy", http_status=409, agent_state="maintenance_busy")
    sent = []

    async def upload(**chunk):
        sent.append((chunk["offset"], len(chunk["data"]), chunk["final"]))
        if len(sent) == 2:
            raise busy
        return {"ok": True}

    api = FakeUpdateApi()
    monkeypatch.setattr(api, "async_upload_agent_update_chunk", upload)

    asyncio.run(agent_update._async_upload_bundle_file(FakeHass(), api, {
        "path": "device_agent/payload.bin", "sha256": "0" * 64, "mode": "600",
    }))

    size = agent_update.UPLOAD_CHUNK_SIZE
    assert sent == [(0, size, False), (size, 5, True), (size, 5, True)]


def test_busy_budget_does_not_admit_retry_after_slow_busy_response(monkeypatch) -> None:
    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    clock = [0.0]
    calls = []
    busy = C300XAgentApiConnectionError("device agent returned HTTP 409: maintenance_busy", http_status=409, agent_state="maintenance_busy")

    async def sleep(delay):
        clock[0] += delay

    async def action():
        calls.append(clock[0])
        if len(calls) == 2:
            clock[0] += maintenance_busy.MAINTENANCE_BUSY_WAIT_SECONDS + 8.0
        raise busy

    monkeypatch.setattr(maintenance_busy, "monotonic", lambda: clock[0])
    monkeypatch.setattr(maintenance_busy.asyncio, "sleep", sleep)
    with pytest.raises(C300XAgentApiConnectionError) as raised:
        asyncio.run(maintenance_busy.async_retry_maintenance_busy(action))
    assert raised.value is busy
    assert calls == [0.0, 1.0]


def test_apply_packaged_agent_update_uploads_files_and_manifest(
    tmp_path: Path,
    monkeypatch,
) -> None:
    component = tmp_path / "bticino_c300x"
    payload = component / "device_agent" / "scripts" / "qml_patch.sh"
    manifest = component / "device_agent" / "bundle.json"
    payload.parent.mkdir(parents=True)
    payload.write_text("payload", encoding="utf-8")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest_data = {
        "agent_version": "0.3.1",
        "api_version": "1",
        "bundle_hash": "sha256:bundle",
        "files": [
            {
                "path": "device_agent/scripts/qml_patch.sh",
                "sha256": sha256(payload.read_bytes()).hexdigest(),
                "mode": "700",
            }
        ],
    }
    manifest.write_text(json.dumps(manifest_data), encoding="utf-8")
    api = FakeUpdateApi()

    monkeypatch.setattr(agent_update, "COMPONENT_DIR", component)
    monkeypatch.setattr(agent_update, "BUNDLE_MANIFEST", manifest)
    hass = FakeHass()

    assert asyncio.run(async_apply_packaged_agent_update(hass, api)) == {"ok": True}

    assert hass.executor_jobs == 4
    assert api.calls[0] == (
        "prepare",
        {"bundle_hash": "sha256:bundle", "agent_version": "0.3.1"},
    )
    uploads = [payload for name, payload in api.calls if name == "upload"]
    assert [entry["path"] for entry in uploads] == [
        "device_agent/scripts/qml_patch.sh",
        "device_agent/bundle.json",
    ]
    assert uploads[0]["data"] == b"payload"
    assert uploads[0]["final"] is True
    assert uploads[1]["sha256"] == sha256(manifest.read_bytes()).hexdigest()
    assert api.calls[-1] == ("apply", {"bundle_hash": "sha256:bundle"})


def test_apply_packaged_agent_update_uses_legacy_safe_upload_chunks(
    tmp_path: Path,
    monkeypatch,
) -> None:
    component = tmp_path / "bticino_c300x"
    payload = component / "device_agent" / "armhf" / "c300x-agent-native"
    manifest = component / "device_agent" / "bundle.json"
    payload.parent.mkdir(parents=True)
    payload.write_bytes(b"x" * 5000)
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest_data = {
        "agent_version": "1.1.0",
        "api_version": "1",
        "bundle_hash": "sha256:bundle",
        "files": [
            {
                "path": "device_agent/armhf/c300x-agent-native",
                "sha256": sha256(payload.read_bytes()).hexdigest(),
                "mode": "700",
            }
        ],
    }
    manifest.write_text(json.dumps(manifest_data), encoding="utf-8")
    api = FakeUpdateApi()

    monkeypatch.setattr(agent_update, "COMPONENT_DIR", component)
    monkeypatch.setattr(agent_update, "BUNDLE_MANIFEST", manifest)

    assert asyncio.run(async_apply_packaged_agent_update(FakeHass(), api)) == {"ok": True}

    payload_uploads = [
        payload
        for name, payload in api.calls
        if name == "upload"
        and payload["path"] == "device_agent/armhf/c300x-agent-native"
    ]
    assert len(payload_uploads) == 3
    assert all(len(upload["data"]) <= 2048 for upload in payload_uploads)
    assert [upload["offset"] for upload in payload_uploads] == [0, 2048, 4096]
    assert payload_uploads[-1]["final"] is True


def test_apply_packaged_agent_update_rejects_missing_or_incomplete_bundle(
    tmp_path: Path,
    monkeypatch,
) -> None:
    manifest = tmp_path / "bticino_c300x" / "device_agent" / "bundle.json"
    manifest.parent.mkdir(parents=True)
    monkeypatch.setattr(agent_update, "BUNDLE_MANIFEST", manifest)

    with pytest.raises(RuntimeError, match="bundle is missing"):
        asyncio.run(async_apply_packaged_agent_update(FakeHass(), FakeUpdateApi()))

    manifest.write_text(
        json.dumps({"agent_version": "1.1.0", "bundle_hash": "sha256:bundle"}),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="metadata is incomplete"):
        asyncio.run(async_apply_packaged_agent_update(FakeHass(), FakeUpdateApi()))


def test_apply_packaged_agent_update_rejects_invalid_file_entries(
    tmp_path: Path,
    monkeypatch,
) -> None:
    component = tmp_path / "bticino_c300x"
    manifest = component / "device_agent" / "bundle.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(
        json.dumps(
            {
                "agent_version": "1.1.0",
                "api_version": "1",
                "bundle_hash": "sha256:bundle",
                "files": [None],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(agent_update, "COMPONENT_DIR", component)
    monkeypatch.setattr(agent_update, "BUNDLE_MANIFEST", manifest)

    with pytest.raises(RuntimeError, match="file entry is invalid"):
        asyncio.run(async_apply_packaged_agent_update(FakeHass(), FakeUpdateApi()))


def test_apply_packaged_agent_update_rejects_invalid_bundle_file_paths(
    tmp_path: Path,
    monkeypatch,
) -> None:
    component = tmp_path / "bticino_c300x"
    manifest = component / "device_agent" / "bundle.json"
    manifest.parent.mkdir(parents=True)
    monkeypatch.setattr(agent_update, "COMPONENT_DIR", component)
    monkeypatch.setattr(agent_update, "BUNDLE_MANIFEST", manifest)

    manifest.write_text(
        json.dumps(
            {
                "agent_version": "1.1.0",
                "api_version": "1",
                "bundle_hash": "sha256:bundle",
                "files": [
                    {"path": "../bad", "sha256": "sha256:bad", "mode": "700"}
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="file path is invalid"):
        asyncio.run(async_apply_packaged_agent_update(FakeHass(), FakeUpdateApi()))

    manifest.write_text(
        json.dumps(
            {
                "agent_version": "1.1.0",
                "api_version": "1",
                "bundle_hash": "sha256:bundle",
                "files": [
                    {
                        "path": "device_agent/scripts/missing.sh",
                        "sha256": "sha256:missing",
                        "mode": "700",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(RuntimeError, match="file path is invalid"):
        asyncio.run(async_apply_packaged_agent_update(FakeHass(), FakeUpdateApi()))


def test_apply_packaged_agent_update_uploads_empty_files(
    tmp_path: Path,
    monkeypatch,
) -> None:
    component = tmp_path / "bticino_c300x"
    payload = component / "device_agent" / "scripts" / "empty.sh"
    manifest = component / "device_agent" / "bundle.json"
    payload.parent.mkdir(parents=True)
    payload.write_bytes(b"")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(
        json.dumps(
            {
                "agent_version": "1.1.0",
                "api_version": "1",
                "bundle_hash": "sha256:bundle",
                "files": [
                    {
                        "path": "device_agent/scripts/empty.sh",
                        "sha256": sha256(b"").hexdigest(),
                        "mode": "700",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    api = FakeUpdateApi()

    monkeypatch.setattr(agent_update, "COMPONENT_DIR", component)
    monkeypatch.setattr(agent_update, "BUNDLE_MANIFEST", manifest)

    asyncio.run(async_apply_packaged_agent_update(FakeHass(), api))

    empty_upload = next(
        payload
        for name, payload in api.calls
        if name == "upload" and payload["path"] == "device_agent/scripts/empty.sh"
    )
    assert empty_upload["data"] == b""
    assert empty_upload["offset"] == 0
    assert empty_upload["final"] is True


def test_packaged_bundle_names_the_api_the_agent_reports(monkeypatch):
    # 3.1.0: the agent reports API 2; a bundle staged as API 1 kept every
    # current agent "incompatible" and the update Repair open for good.
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / "scripts"))
    import stage_device_agent_bundle as stager

    source = (root / "native_agent/src/capabilities.c").read_text(encoding="utf-8")
    reported = set(re.findall(r'\\"api_version\\":\\"([0-9.]+)\\"', source))
    assert reported == {stager.AGENT_API_VERSION}
    version = "3.1.0"
    agent = {"version": version, "api_version": stager.AGENT_API_VERSION,
             "agent": {"bundle_hash": "sha256:same", "self_update_supported": True,
                       "self_update_file_set_version": stager.AGENT_UPDATE_FILE_SET_VERSION}}
    bundle = {"agent_version": version, "api_version": stager.AGENT_API_VERSION,
              "bundle_hash": "sha256:same", "update_file_set_version": stager.AGENT_UPDATE_FILE_SET_VERSION}
    assert compare_agent_bundle(agent, bundle).state == UPDATE_STATE_UP_TO_DATE


@pytest.mark.parametrize(("installed_api", "self_update", "version", "expected", "reason"), [
    # An older API is an update like an older version: the old agent installs
    # the bundle through its maintenance routes (2.x/3.0.x API 1 -> 3.1.0 API 2).
    ("1", True, "3.0.0", UPDATE_STATE_UPDATE_AVAILABLE, "version_mismatch"),
    ("1", True, "3.1.0", UPDATE_STATE_UPDATE_AVAILABLE, "version_mismatch"),
    ("1", False, "3.0.0", UPDATE_STATE_INCOMPATIBLE, "api_version_mismatch"),
    ("3", True, "3.0.0", UPDATE_STATE_INCOMPATIBLE, "api_version_mismatch"),
    ("x", True, "3.0.0", UPDATE_STATE_INCOMPATIBLE, "api_version_mismatch"),
], ids=["older api", "older api same version", "older api without self-update", "newer api", "unreadable api"])
def test_an_older_agent_api_is_a_self_update(installed_api, self_update, version, expected, reason) -> None:
    state = compare_agent_bundle(
        {"version": version, "api_version": installed_api,
         "agent": {"bundle_hash": "sha256:old", "self_update_supported": self_update,
                   "self_update_file_set_version": 7}},
        {"agent_version": "3.1.0", "api_version": "2", "bundle_hash": "sha256:new",
         "update_file_set_version": 7},
    )

    assert (state.state, state.reason) == (expected, reason)
    assert state.update_required
    assert state.self_update_repair_supported is (expected == UPDATE_STATE_UPDATE_AVAILABLE)
