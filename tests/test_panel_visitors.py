"""Saved visitor cards never request a live camera."""

import asyncio
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

from test_panel_camera import sample, view

from custom_components.bticino_c300x.const import DATA_STREAM_SNAPSHOTS, DOMAIN

NOW = 1800000000


class Journal:
    """The entry's visitor journal as the panel reads it, newest first."""

    def __init__(self, items, entry=None):
        self.list = items
        self.closed = False
        self.entry = entry or SimpleNamespace(data={}, options={})

    @property
    def records(self):
        return {item["id"]: item for item in self.list}

    def items(self):
        return list(self.list)


def install(hass, entry, journal, **manager):
    """Put the entry's snapshot manager where the integration keeps it."""
    entry.entry_id = "entry"
    if not hasattr(entry, "data"):
        entry.data = {}
    journal.entry = entry
    found = SimpleNamespace(
        journal=journal, closed=False, image_shown=lambda name: True, **manager
    )
    hass.data = {DOMAIN: {DATA_STREAM_SNAPSHOTS: {"entry": found}}}
    return found


def at_now(monkeypatch):
    from custom_components.bticino_c300x import panel_visitors

    monkeypatch.setattr(panel_visitors.time, "time", lambda: NOW + 60)


def test_visitor_cards_follow_the_saved_photo_identity(monkeypatch):
    at_now(monkeypatch)

    async def run():
        handler = view({})
        handler.platform.side_effect = AssertionError
        data = sample().content
        visit = {
            "id": "a",
            "at": NOW,
            "outcome": "missed",
            "unit": None,
            "snapshot": {"sha256": hashlib.sha256(data).hexdigest(), "name": "a.jpg"},
        }
        records = [visit]
        handler.entry.options = {}
        manager = install(
            handler.hass,
            handler.entry,
            Journal(records),
            disk_job=AsyncMock(return_value=data),
        )
        pages = handler.visitors
        pages.load()
        assert b"Verpasst" in pages.row(200, True)
        assert b"No visits" in pages.row(201, False)
        handler.select({200: "_visit0", 201: "_visit1"}, -1)
        await asyncio.wait_for(handler.task, 1)
        assert handler.writer.write.call_args.args[0].startswith(b"%200 P")
        records.insert(0, dict(visit, id="b", snapshot=None))
        handler.select({200: "_visit0"}, 200)
        await asyncio.wait_for(handler.task, 1)
        assert handler.writer.write.call_count == 2
        manager.disk_job.return_value = b"unrelated"
        handler.select({200: "_visit0"}, 200)
        await asyncio.wait_for(handler.task, 1)
        manager.disk_job.return_value = data
        records.clear()
        handler.select({200: "_visit0"}, 200)
        await asyncio.wait_for(handler.task, 1)
        assert handler.writer.write.call_count == 2
        manager.journal.closed = True
        pages.load()
        assert b"No visits" in pages.row(200, False)
        await handler.close()

    asyncio.run(run())


def test_visitor_pages_keep_order_and_exclude_deleted_photos(monkeypatch):
    at_now(monkeypatch)
    import pytest

    from custom_components.bticino_c300x.panel_visitors import Visitors

    hass = SimpleNamespace()
    visitors = Visitors(SimpleNamespace(options={}), hass)
    items = [{"id": str(i), "at": NOW - i, "outcome": "missed"} for i in range(9)]
    install(hass, visitors.entry, Journal(items))
    visitors.load()
    assert visitors.total == 9 and len(visitors.records) == 4
    items.insert(0, dict(items[0], id="new"))
    items.pop(6)
    visitors.load(4, refresh=False)
    assert [row and row["id"] for row in visitors.records] == ["4", None, "6", "7"]
    assert b"Visit removed" in visitors.row(201, False)
    visitors.load(8, refresh=False)
    assert visitors.records == [items[-1]]
    assert b"No visits" in visitors.row(201, False)
    for offset in (-4, 1, 12):
        with pytest.raises(ValueError):
            visitors.load(offset, refresh=False)
    visitors.load()
    assert visitors.records[0]["id"] == "new"


def test_visit_lookup_expires_without_a_full_refresh(monkeypatch):
    from custom_components.bticino_c300x import panel_visitors

    index = Journal(
        [{"id": "a", "at": 100}],
        SimpleNamespace(data={}, options={"snapshot_retention_days": 1}),
    )
    monkeypatch.setattr(panel_visitors.time, "time", lambda: 86499)
    assert panel_visitors._current(index, "a") == index.records["a"]
    assert panel_visitors._current(index, "removed") is None
    index.closed = True
    assert panel_visitors._current(index, "a") is None
    index.closed = False
    monkeypatch.setattr(panel_visitors.time, "time", lambda: 86500)
    assert panel_visitors._current(index, "a") is None


def test_visit_recording_playback(tmp_path, monkeypatch):
    at_now(monkeypatch)
    import io

    import av
    from PIL import Image

    from custom_components.bticino_c300x.visitor_journal_media import describe_clip

    async def run():
        handler = view({})
        handler.hass.config = SimpleNamespace(
            media_dirs={"local": str(tmp_path)},
            path=lambda *parts: str(tmp_path.joinpath("config", *parts)),
        )
        path = tmp_path / "c300x" / ("doorbell_20270101_120000_" + "a" * 32 + ".mp4")
        path.parent.mkdir()
        with av.open(str(path), "w", format="mp4") as output:
            stream = output.add_stream("libx264", rate=10)
            stream.codec_context.width, stream.codec_context.height = 320, 192
            stream.codec_context.options = {
                "preset": "ultrafast",
                "tune": "zerolatency",
            }
            for color in ("red", "green", "blue", "white"):
                for pkt in stream.encode(
                    av.VideoFrame.from_image(Image.new("RGB", (320, 192), color))
                ):
                    output.mux(pkt)
            for pkt in stream.encode():
                output.mux(pkt)
        visit = {
            "id": "a",
            "at": NOW,
            "outcome": "answered",
            "clip": describe_clip(handler.hass, {"output_path": str(path)}),
        }
        handler.entry.options = {}
        install(handler.hass, handler.entry, Journal([visit]))
        pages = handler.visitors
        pages.load()
        await pages.check_recordings(handler.hass, [200])
        assert b"\tclip\t" in pages.row(200, True)
        visible = {200: "_visit0"}
        handler.select(visible, 200)
        await handler.task
        handler.writer.write.assert_not_called()
        start = asyncio.get_running_loop().time()
        handler.select(visible, 200, play=True)
        await asyncio.wait_for(handler.task, 3)
        chunks = [c.args[0] for c in handler.writer.write.call_args_list]
        assert chunks and chunks.pop() == b"CLIP_END 200 1\n"
        assert asyncio.get_running_loop().time() - start >= 0.3
        assert len(chunks) == 4 and all(c.startswith(b"%200 H ") for c in chunks)
        with av.open(
            io.BytesIO(b"".join(c.split(b"\n", 1)[1] for c in chunks)), format="h264"
        ) as decoded:
            assert len(list(decoded.decode(video=0))) == 4
        handler.writer.write.reset_mock()
        handler.select(visible, 200, play=True)
        async with asyncio.timeout(2):
            while not handler.writer.write.called:  # noqa: ASYNC110 - polls a mock
                await asyncio.sleep(0.01)
        await handler.close()
        assert handler.writer.write.call_count == 1
        # A same-size edit with restored mtime must not leave a play button.
        import os

        info = path.stat()
        path.write_bytes(b"x" * info.st_size)
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        assert path.stat().st_ctime_ns != info.st_ctime_ns
        await pages.check_recordings(handler.hass, [200])
        assert b"\tclip\t" not in pages.row(200, False)
        pages.load()
        path.unlink()
        await pages.check_recordings(handler.hass, [200])
        assert b"\tclip\t" not in pages.row(200, False)
        handler.select(visible, 200, play=True)
        await handler.task
        assert handler.writer.write.call_args.args[0] == b"CLIP_END 200 0\n"

    asyncio.run(run())


def test_missed_filter_does_not_change_the_journal(monkeypatch):
    from custom_components.bticino_c300x.panel_visitors import MISSED_ONLY, Visitors

    at_now(monkeypatch)
    items = [
        {"id": str(i), "at": NOW, "outcome": status}
        for i, status in enumerate(("missed", "answered", "unknown", "missed"))
    ]
    entry = SimpleNamespace(options={MISSED_ONLY: True})
    hass = SimpleNamespace()
    install(hass, entry, Journal(items))
    pages = Visitors(entry, hass)
    pages.load()
    assert [r["id"] for r in pages.records] == ["0", "3"]
    entry.options.clear()
    pages.load()
    assert pages.records == items and pages.total == 4
