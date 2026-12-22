"""Permanent removal attempts all independent persistent-data cleanups."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.helpers import storage
from test_notify import notify_context

import custom_components.bticino_c300x as integration
from custom_components.bticino_c300x import (
    repair_issues,
    scoped_media_index,
    visitor_journal,
)


@pytest.mark.parametrize("failed", [(), ("journal",), ("index",), ("transcripts",), ("picture",),
                                    ("volume",), ("journal", "index", "transcripts", "picture", "volume")])
def test_removal_attempts_all_cleanups_and_preserves_errors(monkeypatch, failed):
    errors = {name: OSError(f"{name} failed") for name in failed}
    removers = [AsyncMock(side_effect=errors.get(name))
                for name in ("journal", "index", "transcripts", "picture", "volume")]
    monkeypatch.setattr(visitor_journal, "async_remove_journal", removers[0])
    monkeypatch.setattr("custom_components.bticino_c300x.scoped_media_index.async_remove_scoped_index", removers[1])
    monkeypatch.setattr(
        "custom_components.bticino_c300x.message_transcript.async_remove_message_transcripts", removers[2],
    )
    monkeypatch.setattr("custom_components.bticino_c300x.picture_memory.async_remove_picture_memory", removers[3])
    monkeypatch.setattr("custom_components.bticino_c300x.panel_sound.async_remove_volume", removers[4])
    monkeypatch.setattr(repair_issues, "async_clear_entry_repair_issues", lambda *_: None)
    hass = SimpleNamespace(data={})
    release = AsyncMock()
    monkeypatch.setattr("custom_components.bticino_c300x.dashboard_pairing.release_owned_renderer", release)
    entry = SimpleNamespace(entry_id="one", data={"station_id": "c300x-123456abcdef"})

    if errors:
        with pytest.raises(ExceptionGroup) as caught:
            asyncio.run(integration.async_remove_entry(hass, entry))
        assert caught.value.exceptions == tuple(errors.values())
        assert all(error.__traceback__ is not None for error in caught.value.exceptions)
    else:
        asyncio.run(integration.async_remove_entry(hass, entry))
    for remove in removers:
        remove.assert_awaited_once_with(hass, entry.entry_id)
    release.assert_awaited_once_with(hass, "c300x-123456abcdef")


@pytest.mark.parametrize("stage,prior_failure", [("journal", False), ("index", False), ("index", True)])
def test_removal_cancellation_stops_cleanup_and_preserves_prior_error(monkeypatch, stage, prior_failure):
    async def run():
        started = asyncio.Event()
        prior = OSError("journal failed") if prior_failure else None

        async def wait_for_cancel(*_):
            started.set()
            await asyncio.Future()

        journal = AsyncMock(side_effect=wait_for_cancel if stage == "journal" else prior)
        index = AsyncMock(side_effect=wait_for_cancel if stage == "index" else None)
        monkeypatch.setattr(visitor_journal, "async_remove_journal", journal)
        monkeypatch.setattr(scoped_media_index, "async_remove_scoped_index", index)
        monkeypatch.setattr(repair_issues, "async_clear_entry_repair_issues", lambda *_: None)
        task = asyncio.create_task(integration.async_remove_entry(
            SimpleNamespace(data={}), SimpleNamespace(entry_id="one"),
        ))
        try:
            await asyncio.wait_for(started.wait(), 1)
        finally:
            task.cancel("removal cancelled")
            with pytest.raises(asyncio.CancelledError, match="removal cancelled") as caught:
                await task
        assert task.cancelled()
        assert journal.await_count == 1
        assert index.await_count == (stage == "index")
        if prior_failure:
            assert isinstance(caught.value.__cause__, ExceptionGroup)
            assert caught.value.__cause__.exceptions == (prior,)
        else:
            assert caught.value.__cause__ is None

    asyncio.run(run())


@pytest.mark.parametrize("failed", [("journal",), ("picture",), ("volume",), ("journal", "picture", "volume")])
def test_removal_real_storage_failures_are_independent(tmp_path, monkeypatch, failed):
    async def run():
        async with notify_context(tmp_path, monkeypatch) as (hass, entry):
            entry.runtime_data.connection_state = SimpleNamespace(expire_unavailable=None)
            stores = {
                "journal": storage.Store(hass, 1, f"bticino_c300x.visitor_journal.{entry.entry_id}"),
                "picture": storage.Store(hass, 1, f"bticino_c300x.{entry.entry_id}.picture"),
                "volume": storage.Store(hass, 1, f"bticino_c300x.panel_sound.{entry.entry_id}"),
            }
            other = storage.Store(hass, 1, "bticino_c300x.panel_sound.other")
            await other.async_save({"level": 81})
            for store in stores.values():
                await store.async_save({"items": []})
            unlink = storage.os.unlink
            errors = {stores[key].path: PermissionError(f"{key} unlink denied") for key in failed}

            def deny_unlink(path, *args, **kwargs):
                if str(path) in errors:
                    raise errors[str(path)]
                return unlink(path, *args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(storage.os, "unlink", deny_unlink)
                with pytest.raises(ExceptionGroup) as caught:
                    await integration.async_remove_entry(hass, entry)

            assert caught.value.exceptions == tuple(errors.values())
            assert await other.async_load() == {"level": 81}
            for key, store in stores.items():
                assert await hass.async_add_executor_job(Path(store.path).exists) == (key in failed)

    asyncio.run(run())
