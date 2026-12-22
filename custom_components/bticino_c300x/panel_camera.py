"""One visible panel view. Keep camera credentials and demuxing on HA.

On the C300X the panel draws into the video plane of the station, so the
station's own camera has no live picture in it: its cameras show their last
still. Live streams and recordings share the panel's speaker path.
"""

import asyncio
import hashlib
import io
import logging
from threading import Event
from time import monotonic
from urllib.parse import urlsplit

import av
from homeassistant.components import camera
from homeassistant.components import image as ha_image
from homeassistant.const import CONF_VERIFY_SSL
from homeassistant.core import valid_entity_id
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    ObjectSelector,
    ObjectSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
)
from PIL import Image, ImageOps

from . import panel_c3x2, panel_hls, panel_jobs
from .const import DOMAIN
from .panel_packets import CameraClosed, packet, packets
from .panel_picture_clock import VIDEO_RATE, Pace, PictureClock
from .panel_sound import DEFAULT_LEVEL, Samples, Speaker
from .panel_sound import store as sound_store
from .panel_visitors import Visitors, open_clip
from .schema_compat import vol

OPTION = "panel_camera_settings"
MODES = ("auto", "still", "stream")
# How long smoothed live pictures wait for their turn.
SMOOTH_SECONDS = 0.15
# Numeric reasons for the panel's E frame. Never send provider text or URLs.
LIVE_ERRORS = {
    "no_stream_source": 1,
    "unsupported_resolution": 2,
    "unsupported_codec": 3,
    "no_video_track": 4,
    "timeout": 5,
    "connection_closed": 6,
    "provider_error": 7,
    "stream_ended": 8,
}

_LOGGER = logging.getLogger(__name__)


def fields(shown):
    devices = EntitySelector(EntitySelectorConfig(domain="camera"))
    return {
        vol.Optional(OPTION, default=shown.get(OPTION, {})): ObjectSelector(
            ObjectSelectorConfig(
                translation_key=OPTION,
                fields={
                    "interval": {
                        "selector": NumberSelector(
                            NumberSelectorConfig(
                                min=0,
                                max=120,
                                step=5,
                                mode=NumberSelectorMode.BOX,
                                unit_of_measurement="s",
                            )
                        ),
                        "default": 0,
                    },
                    "mode": {
                        "selector": SelectSelector(
                            SelectSelectorConfig(
                                options=list(MODES), translation_key="panel_playback"
                            )
                        ),
                        "default": "auto",
                    },
                    "primary": {"selector": devices},
                    "alternate": {"selector": devices},
                    "smooth": {"selector": BooleanSelector(), "default": False},
                },
            )
        )
    }


def validate(settings):
    if not isinstance(settings, dict) or settings.keys() - {
        "mode",
        "interval",
        "primary",
        "alternate",
        "smooth",
        "muted",
    }:
        raise ValueError
    if any(type(settings.get(k, False)) is not bool for k in ("smooth", "muted")):
        raise ValueError
    interval = settings.get("interval", 0)
    if (
        type(interval) not in (int, float)
        or not 0 <= interval <= 120
        or interval % 5
        or settings.get("mode", "auto") not in MODES
    ):
        raise ValueError
    pair = [settings.get(k) for k in ("primary", "alternate")]
    if any(pair) and (
        not all(
            isinstance(k, str) and k.startswith("camera.") and valid_entity_id(k)
            for k in pair
        )
        or pair[0] == pair[1]
    ):
        raise ValueError
    return dict(settings)


def still(index, data, expanded):
    """Send a still as baseline JPEG. The panel decodes it to its own size."""
    with Image.open(io.BytesIO(data)) as image:
        if image.width * image.height > 16_777_216:
            raise ValueError
        image.thumbnail((960, 540) if expanded else (400, 180))
        rgb = ImageOps.exif_transpose(image).convert("RGB")
    with io.BytesIO() as jpeg:
        rgb.save(jpeg, "JPEG", quality=78)
        return packet(index, "P", rgb.width, rgb.height, jpeg.getvalue())


def changed_still(index, content, expanded, previous):
    """Keep only a fingerprint for each currently visible still."""
    digest = hashlib.sha256(content).digest()
    return digest, None if digest == previous else still(index, content, expanded)


def demux(source, index, stop, *, verify_ssl=True, resize=False):
    """Forward compressed video directly unless a high-resolution feed needs scaling."""
    scheme = urlsplit(source).scheme.lower()
    if scheme not in ("http", "https", "rtsp", "rtsps", "rtmp", "rtmps"):
        raise ValueError
    options = {"protocol_whitelist": "tcp,tls,rtp,udp,http,https,rtmp,rtmps,crypto"}
    if scheme.startswith("rtsp"):
        options["rtsp_transport"] = "tcp"
        options["allowed_media_types"] = "video+audio"
    if scheme == "rtsps":
        options["tls_verify"] = "0" if verify_ssl is False else "1"
    with av.open(source, options=options, timeout=(4, 3)) as container:
        clock = PictureClock()
        for part, chunk in packets(container, index, stop, resize):
            if isinstance(chunk, Samples):
                yield chunk
                continue
            stamp = part.dts
            yield clock.picture(
                chunk,
                None
                if stamp is None or not part.time_base
                else round(float(stamp * part.time_base) * VIDEO_RATE),
                monotonic(),
            )


def _recorded(hass, clip, index, stop):
    source = open_clip(hass, clip)
    if source is None:
        raise ValueError
    with source, av.open(
        source, format="mp4", options={"enable_drefs": "0"}
    ) as container:
        for part, chunk in packets(container, index, stop, False):
            stamp = part.pts if isinstance(chunk, Samples) or part.dts is None else part.dts
            if isinstance(chunk, Samples) and (stamp is None or not part.time_base):
                continue
            if stamp is None or not part.time_base:
                raise ValueError
            yield float(stamp * part.time_base), chunk


class CameraView:
    def __init__(self, hass, entry, writer):
        self.hass = hass
        self.entry = entry
        self.writer = writer
        self.visitors = Visitors(entry, hass)
        self.settings = validate(entry.options.get(OPTION, {}))
        self.muted = self.settings.get("muted", False)
        self.level = DEFAULT_LEVEL
        self._levels = None
        self.delay = SMOOTH_SECONDS if self.settings.get("smooth") else 0.0
        self._pace = None
        self.task = None
        self.jobs = set()
        self.lock = asyncio.Lock()
        self.failed = asyncio.Event()
        self.report = None
        self.on_start = None
        self.speaker = None
        self.talk = None

    def ended(self, reason):
        if self.report and "end" not in self.report:
            self.report.update(end=reason, seconds=round(monotonic() - self.started, 2))

    def decoder_failed(self, reason=""):
        if reason in {
            "start",
            "memory",
            "read",
            "write",
            "eof",
            "stall",
            "short",
            "queue",
            "format",
        }:
            self.ended(f"decoder_{reason}")
        else:
            self.ended("decoder_failed")
        self.failed.set()

    def select(self, visible, expanded, *, play=False):
        keys = {
            i: key
            for i, key in visible.items()
            if key.startswith(("camera.", "image.", "_visit"))
        }
        if self.task:
            if not self.task.cancelling():
                self.task.cancel()
            self.task = None
        if expanded < 0:
            keys = {i: k for i, k in keys.items() if self.preview_allowed(k)}
            if len(keys) > 1 and not next(iter(keys.values())).startswith("_visit"):
                # A stored entrance still need not wait for a TV stream to start.
                keys = dict(sorted(keys.items(), key=lambda row: self.platform(row[1]) != "bticino_c3x2"))
        if keys:
            self.task = panel_jobs.start(self.jobs, self.run(keys, expanded, play))

    async def close(self):
        self.select({}, -1)
        await asyncio.gather(*self.jobs, return_exceptions=True)

    def platform(self, key):
        row = er.async_get(self.hass).async_get(key)
        return row.platform if row else None

    def preview_allowed(self, key):
        """Skip unsupported previews before allocating a polling task."""
        if not key.startswith("camera."):
            return True
        row = er.async_get(self.hass).async_get(key)
        if row and row.platform == DOMAIN:
            # Both serve retained images without taking the display plane.
            return row.translation_key in ("doorbell_camera", "unit_camera")
        return True

    async def send(self, data):
        if asyncio.current_task() is not self.task:
            raise asyncio.CancelledError
        if isinstance(data, Samples):
            if self.speaker is not None:
                self.speaker.offer(data)
            return
        self.writer.write(data)
        await self.writer.drain()
        if self.report and data[:8].partition(b" ")[2][:1] in (b"H", b"V", b"J"):
            self.report["packets_forwarded"] += 1

    async def pace(self, picture):
        """Hold a live picture until it is due, when smoothing is on."""
        due = self._pace.due(picture) if self._pace else None
        if due is not None and 0 < (wait := due - monotonic()) <= 1:
            await asyncio.sleep(wait)

    async def _restore_volume(self):
        """Read once under the view lock, before the first speaker can play."""
        if self._levels is not None:
            return
        levels = sound_store(self.hass, self.entry.entry_id)
        try:
            saved = await levels.async_load()
        except (HomeAssistantError, OSError):
            # A missing preference must not block live video.
            saved = None
        self._levels = levels
        level = saved.get("level") if isinstance(saved, dict) else None
        if type(level) is int and 1 <= level <= 100:
            self.level = level

    def remember(self, level):
        """Only slider releases write to HA. close() drains these jobs too."""
        if self.level != level:
            self.level = level
            panel_jobs.start(self.jobs, self._levels.async_save({"level": level}))

    def control(self, message):
        """Only the currently expanded video can control its speaker."""
        if self.talk is not None and message.startswith("T "):
            self.talk.control(message)
        elif self.speaker is not None:
            self.speaker.control(message)

    def _protect_sources(self, key, source):
        """Read active tiers from the selected Protect camera without enabling entities."""
        entity = camera.get_camera_from_entity_id(self.hass, key)
        if (
            getattr(entity, "_is_package", None) is not False
            or getattr(entity, "_disable_stream", None) is not False
        ):
            return
        camera_id = getattr(getattr(entity, "_public", None), "id", None)
        get_streams = getattr(getattr(entity, "data", None), "get_rtsps_streams", None)
        if not camera_id or not callable(get_streams):
            return
        streams = get_streams(camera_id)
        if not streams:
            return
        quality = getattr(entity, "_quality", None)
        active = streams.get_active_stream_qualities()
        original = urlsplit(source)
        seen = {source}
        for name in ("LOW", "MEDIUM"):
            tier = getattr(type(quality), name, None)
            if tier is None or tier == quality or tier not in active:
                continue
            url = streams.get_stream_url(tier, srtp=False)
            if not url or url in seen:
                continue
            address = urlsplit(url)
            if (
                address.scheme in ("rtsp", "rtsps")
                and address.scheme == original.scheme
                and address.hostname
                and address.hostname == original.hostname
            ):
                seen.add(url)
                yield url

    async def stream(self, index, key):
        """One live view: its pictures."""
        self._pace = Pace(self.delay)
        await self._stream(index, key)

    async def _stream(self, index, key):
        platform = self.platform(key)
        if platform == "bticino_c3x2":
            return await panel_c3x2.play(self, index, key)
        if platform == DOMAIN:
            # The station's own pictures need the plane this panel draws on.
            raise CameraClosed("no_stream_source")
        provider = None
        if "stream" in self.hass.config.components:
            entity = camera.get_camera_from_entity_id(self.hass, key)
            if camera.StreamType.HLS in entity.camera_capabilities.frontend_stream_types:
                provider = entity
        if provider and provider.stream and "hls" in provider.stream.outputs():
            if await self._shared(index, provider, provider.stream):
                return
            provider = None  # Do not retry the same failed output via the playlist.
        async with asyncio.timeout(15):
            source = await camera.async_get_stream_source(self.hass, key)
        if (
            provider
            and panel_hls.use_provider(provider, source)
            and await self._shared(index, provider)
        ):
            return
        await self._direct(index, key, source)

    async def _shared(self, index, provider, stream=None):
        try:
            if stream is None:
                async with asyncio.timeout(15):
                    stream = await provider.async_create_stream()
                if stream is None:
                    return False
            await panel_hls.play(self, stream, index)
        except (HomeAssistantError, OSError, ValueError, av.error.FFmpegError):
            if self.failed.is_set() or (self.report and self.report["packets_forwarded"]):
                raise
            return False
        return True

    async def _direct(self, index, key, source):
        if self.report is not None:
            self.report["transport"] = "direct"
        if not source:
            raise CameraClosed("no_stream_source")
        protect = self.platform(key) == "unifiprotect"
        automatic = self.settings.get(
            "mode", "auto"
        ) == "auto" and key != self.settings.get("alternate")
        # A device may group several lenses. Only Protect exposes quality
        # tiers directly on the selected camera, without guessing a sibling.
        if not automatic or not protect:
            await self._forward(index, key, source, resize=True)
            return

        async def forward(url):
            try:
                await self._forward(index, key, url)
            except CameraClosed as err:
                if err.reason != "unsupported_resolution" or (
                    self.report and self.report["packets_forwarded"]
                ):
                    raise
                return False
            return True

        # A stream that fits is passed on as it is. Scaling is the last resort.
        if await forward(source):
            return
        for url in self._protect_sources(key, source):
            if self.report is not None:
                self.report["substream"] = True
            if await forward(url):
                return
        if self.report is not None:
            self.report.pop("substream", None)
            self.report["resize_fallback"] = True
        await self._forward(index, key, source, resize=True)

    async def _forward(self, index, key, source, *, resize=False):
        stop = Event()
        verify = True
        if urlsplit(source).scheme.lower() == "rtsps":
            entity = camera.get_camera_from_entity_id(self.hass, key)
            verify = entity.stream_options.get(CONF_VERIFY_SSL, True)
        iterator = demux(
            source, index, stop, verify_ssl=verify, resize=resize
        )
        pending = reader = None

        async def pictures():
            nonlocal pending
            while not self.failed.is_set():
                pending = self.hass.async_add_executor_job(next, iterator, None)
                async with asyncio.timeout(9):
                    chunk = await asyncio.shield(pending)
                if chunk is None or self.failed.is_set():
                    return
                yield chunk

        async def fill(held):
            try:
                async for chunk in pictures():
                    await held.put(chunk)
                await held.put(None)
            except Exception as err:  # noqa: BLE001 - raised again by the view
                await held.put(err)

        try:
            if not self.delay:
                async for chunk in pictures():
                    await self.send(chunk)
                return
            # Reading goes on while a picture waits, so each keeps its arrival.
            held = asyncio.Queue(maxsize=64)
            reader = asyncio.create_task(fill(held))
            while (chunk := await held.get()) is not None:
                if isinstance(chunk, Exception):
                    raise chunk
                if not isinstance(chunk, Samples):
                    await self.pace(chunk)
                await self.send(chunk)
        finally:
            if reader is not None:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
            stop.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)
            await self.hass.async_add_executor_job(iterator.close)

    async def _play(self, index):
        """Play the visit's pictures and samples against a common clock."""
        clip = self.visitors.recording(index)
        stop = Event()
        frames = _recorded(self.hass, clip, index, stop)
        pending = origin = None
        success = shown = False
        try:
            while clip and not self.failed.is_set():
                pending = self.hass.async_add_executor_job(next, frames, None)
                frame = await asyncio.shield(pending)
                if frame is None:
                    if shown:
                        await asyncio.sleep(0.25)
                        success = not self.failed.is_set()
                    break
                stamp, data = frame
                now = monotonic()
                if origin is None:
                    origin = now - stamp
                delay = origin + stamp - now
                if delay > 5:
                    break
                if delay > 0:
                    await asyncio.sleep(delay)
                if self.failed.is_set() or self.visitors.recording(index) != clip:
                    break
                await self.send(data)
                shown = True
        except (ValueError, OSError, av.error.FFmpegError):
            pass
        finally:
            stop.set()
            if pending is not None:
                await asyncio.gather(pending, return_exceptions=True)
            await self.hass.async_add_executor_job(frames.close)
        await self.send(f"CLIP_END {index} {int(success)}\n".encode())

    async def run(self, keys, expanded, play=False):
        try:
            async with self.lock:
                if expanded < 0 and not next(iter(keys.values())).startswith("_visit"):
                    await asyncio.sleep(panel_jobs.PAGE_SETTLE_SECONDS)
                self.report = None
                self.failed.clear()
                api = getattr(getattr(self.entry, "runtime_data", None), "api", None)
                if expanded in keys and api is not None:
                    await self._restore_volume()
                    self.speaker = Speaker(api, expanded, self)
                try:
                    if play and expanded in keys and keys[expanded].startswith("_visit"):
                        await self._play(expanded)
                    else:
                        await self._run(keys, expanded)
                finally:
                    speaker, self.speaker = self.speaker, None
                    if speaker is not None:
                        await speaker.close()
        except Exception as err:  # noqa: BLE001 - isolate camera provider failures
            _LOGGER.debug("Panel camera closed (%s)", type(err).__name__)

    async def _thumbnail(self, index, key, expanded, previous):
        """Release the source image before awaiting a write or the next poll."""
        if key.startswith("image."):
            image = await ha_image.async_get_image(self.hass, key, timeout=4)
        else:
            image = await camera.async_get_image(
                self.hass, key, timeout=4, width=960 if expanded else 400
            )
        return await self.hass.async_add_executor_job(
            changed_still, index, image.content, expanded, previous
        )

    async def _run(self, keys, expanded):
        live = expanded >= 0
        if next(iter(keys.values())).startswith("_visit"):
            for index in keys:
                key = self.visitors.photo_key(index)
                if not live and key in self.visitors.sent:
                    continue
                data = await self.visitors.image(self.hass, index, live, still)
                if data:
                    await self.send(data)
                    if not live:
                        self.visitors.sent.add(key)
            return
        mode = self.settings.get("mode", "auto")
        interval = self.settings.get("interval", 0)
        if live and not keys[expanded].startswith("image."):
            key = keys[expanded]
            if key == self.settings.get("primary"):
                key = self.settings["alternate"]
            # The station needs the display for its own entrance sessions.
            state = self.hass.states.get(keys[expanded])
            if not state or state.state in ("unavailable", "unknown"):
                return
            platform = self.platform(key)
            if mode != "still" and platform != DOMAIN:
                self.started = monotonic()
                self.report = {"packets_forwarded": 0, "source": "camera"}
                if self.on_start:
                    self.on_start(self.report)
                try:
                    await self.stream(expanded, key)
                    self.ended("queue_full" if self.failed.is_set() else "stream_ended")
                except CameraClosed as err:
                    self.ended(err.reason)
                except asyncio.CancelledError:
                    self.ended("cancelled")
                    raise
                except Exception as err:  # noqa: BLE001 - isolate camera provider failures
                    self.ended(
                        "timeout"
                        if isinstance(err, TimeoutError)
                        else "connection_closed"
                        if isinstance(err, ConnectionError)
                        else "provider_error"
                    )
                    _LOGGER.warning("Panel stream unavailable (%s)", type(err).__name__)
            # A closed station session must not turn into polling retained stills.
            protect = platform == "unifiprotect" or (
                key != keys[expanded] and self.platform(keys[expanded]) == "unifiprotect"
            )
            if platform != DOMAIN and (mode == "stream" or (mode == "auto" and protect)):
                reason = (self.report or {}).get("end")
                code = LIVE_ERRORS.get(reason, 9) if protect else 0
                await self.send(packet(expanded, "E", 0, 0, b"", code))
                return
        image_versions = {}
        fingerprints = {}
        errors = set()
        while True:
            for index, key in keys.items():
                state = self.hass.states.get(key)
                if not state or state.state in ("unavailable", "unknown"):
                    fingerprints.pop(index, None)
                    image_versions.pop(index, None)
                    continue
                # HA image states carry the last update time. Camera states do not.
                is_image = key.startswith("image.")
                if is_image and image_versions.get(index) == state.state:
                    continue
                try:
                    if not live and not self.preview_allowed(key):
                        continue
                    digest, data = await self._thumbnail(
                        index, key, live, fingerprints.get(index)
                    )
                    if is_image:
                        image_versions[index] = state.state
                    if data is None:
                        continue
                    errors.discard(index)
                    fingerprints[index] = digest
                except Exception as err:  # noqa: BLE001 - isolate camera provider failures
                    _LOGGER.debug("Panel image unavailable (%s)", type(err).__name__)
                    fingerprints.pop(index, None)
                    image_versions.pop(index, None)
                    if index in errors:
                        continue
                    errors.add(index)
                    data = packet(index, "E", 0, 0, b"")
                await self.send(data)
            if not live and not interval:
                keys = {i: k for i, k in keys.items() if k.startswith("image.")}
                if not keys:
                    return
            await asyncio.sleep(5 if live else interval or 15)
