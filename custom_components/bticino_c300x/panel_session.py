"""One bounded Smart Home window on the station, over the agent's panel session.

The station's Home Assistant button asks the agent for the panel; the agent
tells Home Assistant with its ``display.panel_open`` event. Home Assistant
then opens one upgraded HTTP connection to the agent, which runs the panel
binary on it. The line protocol on that connection is the panel's own; the
agent adds the final ``END <rc>`` line when the panel process ended.
"""

import asyncio
import contextlib
import logging
import re
import socket
from time import monotonic, time
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_state_change_event

from . import (
    panel_camera,
    panel_design,
    panel_energy,
    panel_entry,
    panel_language,
    panel_pages,
    panel_scripts,
    panel_tiles,
)
from .api_errors import C300XAgentApiConnectionError, C300XAgentApiError
from .const import SIGNAL_PANEL_HELD_CHANGED
from .exceptions import home_assistant_error, service_validation_error
from .panel_access import Access, shortcut_action
from .panel_agent import PanelBinary, binary_present, panel_supported
from .panel_boards import Boards, visible_tabs
from .panel_catalog import Catalog
from .panel_conditions import dependencies
from .panel_details import WEATHER, header
from .panel_extras import POWER, Agenda, TileForecasts
from .panel_history import Charts
from .panel_options import ALARM_ACTION, PANEL_KEYS, wanted
from .panel_upgrade import bring_qml_pages, migrate_panel_options
from .panel_visitors import Visitors
from .panel_voice import PanelVoice
from .smart_home import (
    DEFAULT_RETURN,
    ONLINE_MAPS,
    OPTION,
    RETURN_AFTER,
    RETURN_TIMES,
    VISITORS,
    _text,
    detail_rows,
    dispatch,
    slots,
    tile,
    wall_edit_enabled,
)

VISITOR_PAGE = panel_pages.VISITOR
HEADER_SLOT = panel_pages.first_slot(panel_pages.PAGE_COUNT) + 1
_LOGGER = logging.getLogger(__name__)
# How long the window waits for an action before it takes the next press.
ACTION_SECONDS = 5
# How long a request of the station's button stays valid while HA connects.
REQUEST_SECONDS = 10
# Pauses in seconds after the first and further failed starts in a row.
PAUSES = (2, 5, 15, 30, 60)
# Bytes queued for the panel before a write waits for the station.
WRITE_BUFFER = 256 * 1024
# Refusals of the agent for a station that is busy, not broken.
BUSY_REFUSALS = frozenset({"panel_busy", "panel_livecam_active", "panel_video_busy"})
# A notice from Home Assistant: its length and how long the panel shows it.
NOTICE_CHARACTERS = 48
NOTICE_SECONDS = 12
# How long a woken panel may take: the agent's request window and the start.
WAKE_SECONDS = REQUEST_SECONDS + 15


# The panel shows a notice as it comes, and its fonts carry the degree sign.
_DEGREE = "~deg~"


def notice_text(message):
    """One panel line: no tab, newline or control character, at most 48 bytes."""
    if not isinstance(message, str) or len(message.strip()) > NOTICE_CHARACTERS:
        raise service_validation_error("panel_message_invalid")
    text = _text(message.replace("°", _DEGREE), 4 * NOTICE_CHARACTERS)
    # _text shows "-" for text the panel fonts cannot show at all.
    if text == "-" and message.strip() != "-":
        raise service_validation_error("panel_message_invalid")
    return panel_entry.clipped(text.replace(_DEGREE, "°"), NOTICE_CHARACTERS).rstrip()


def _exit_reason(line):
    if not line.startswith(b"END ") or not line.endswith(b"\n"):
        return None
    code = line[4:-1]
    if not code.isdigit() or len(code) > 3:
        return "invalid_exit"
    return {
        0: "back",
        1: "start_failed",
        5: "idle_timeout",
        6: "invalid_snapshot",
        7: "heartbeat_timeout",
        8: "input_closed",
        9: "display_not_ready",
        16: "station_video_busy",
        142: "panel_stalled",
        127: "spawn_failed",
        137: "killed",
        139: "segmentation_fault",
        143: "terminated",
    }.get(int(code), f"exit_{int(code)}")


def _press_kind(message):
    """Name a panel press by its kind only, without any value it carries."""
    command = message.partition(" ")[2]
    for prefix, kind in (
        ("=", "entry"), ("!", "inline"), ("^", "style"), ("gesture", "gesture"), ("range ", "range"),
    ):
        if command.startswith(prefix):
            return kind
    return command if command in ("press", "step-", "step+") else "other"


def _clocked(key, style):
    """Timers, relative times and a playing position change between events."""
    content = str((style or {}).get("state_content", ""))
    return key.startswith("timer.") or "last_" in content or "media_position" in content


def _area(hass, key):
    if not key.startswith("cover.") or not isinstance(hass, HomeAssistant):
        return None
    if not (entity := er.async_get(hass).async_get(key)):
        return None
    area_id = entity.area_id
    if (
        not area_id
        and entity.device_id
        and (device := dr.async_get(hass).async_get(entity.device_id))
    ):
        area_id = dr.async_get_effective_area_id(hass, device)
    if area_id and (area := ar.async_get(hass).async_get_area(area_id)):
        return area.name
    return None


async def async_setup_panel(hass: Any, entry: Any) -> PanelSession | None:
    """Own the panel where the agent runs it and the package carries it.

    Without either, nothing of the panel exists for this entry: no switch on
    the agent, no options menu, and the station's button keeps its page.
    """
    runtime = entry.runtime_data
    if not panel_supported(getattr(runtime, "capabilities", None)):
        return None
    if not await hass.async_add_executor_job(binary_present):
        return None
    migrate_panel_options(hass, entry)
    bring_qml_pages(hass, entry)
    panel = runtime.smart_home = PanelSession(hass, entry)
    entry.async_on_unload(panel.stop)
    panel.sync()
    return panel


class _Input:
    """The panel's input side of the upgraded connection."""

    def __init__(self, writer):
        self._writer = writer

    def write(self, data):
        self._writer.write(data)

    async def drain(self):
        await self._writer.drain()

    def close(self):
        """End the panel's input. Its output and END still arrive."""
        if self._writer.can_write_eof() and not self._writer.is_closing():
            self._writer.write_eof()


class PanelLink:
    """One panel process on the station: what it reads and what it writes."""

    def __init__(self, reader, writer):
        self.stdout = reader
        self.stdin = _Input(writer)
        self._writer = writer
        # A silent Wi-Fi drop need not produce EOF. The regular HA heartbeat
        # bounds unacknowledged writes without any extra polling.
        if (
            hasattr(socket, "TCP_USER_TIMEOUT")
            and hasattr(writer, "get_extra_info")
            and (sock := writer.get_extra_info("socket"))
        ):
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT, 12000)
        # The agent ends a panel whose output backs up, so the loop that reads
        # it must not wait on its own short answers: only a camera backlog
        # beyond this limit makes a write wait.
        transport = writer.transport
        if hasattr(transport, "set_write_buffer_limits"):
            transport.set_write_buffer_limits(high=WRITE_BUFFER)

    def close(self):
        self._writer.close()

    async def wait_closed(self):
        with contextlib.suppress(OSError):
            await self._writer.wait_closed()


class _LightDrag:
    """Keep only the newest target while a light is still responding."""

    def __init__(self, session):
        self.session = session
        self.task = self.pending = self.control = None

    async def submit(self, visible, message, expanded):
        match = re.fullmatch(
            r"([0-9]{1,3}) (set|hs|\^?range|\?[a-f0-9]{10}) [0-9]{1,4}(?: [0-9]{1,3})?",
            message,
        )
        if not match or not visible.get(int(match[1]), "").startswith("light."):
            await self.flush()
            return False
        control = (visible[int(match[1])], match[2], expanded)
        if self.control != control:
            await self.flush()
        self.control = control
        self.pending = (visible, message, expanded)
        if not self.task or self.task.done():
            self.task = self.session.hass.async_create_task(self._run())
        return True

    async def _run(self):
        while self.pending and self.session.idle():
            current, self.pending = self.pending, None
            try:
                async with asyncio.timeout(ACTION_SECONDS):
                    await self.session._act(*current)
            except TimeoutError:
                _LOGGER.debug("Light adjustment timed out")

    async def flush(self):
        if self.task:
            await self.task
            self.task = None
        self.pending = None


class PanelSession:
    def __init__(self, hass, entry):
        self.hass = hass
        self.entry = entry
        self.binary = PanelBinary(
            hass,
            changed=lambda: async_dispatcher_send(
                hass, SIGNAL_PANEL_HELD_CHANGED, entry.entry_id
            ),
        )
        self.last_exit = None
        self.last_camera = None
        self._camera = None
        self.last_seconds = None
        self.last_heartbeat = None
        self.notice = None
        self._layout()
        self.changed = asyncio.Event()
        # Set while the window is shown, for a message that waits for it.
        self._shown = asyncio.Event()
        self.energy = None
        self.charts = Charts(self.hass, self.changed)
        # Failed starts in a row, and when the next start may follow.
        self.failures = 0
        self.retry_at = 0.0
        self.requested_at = None
        self.enabled = None
        self.started = None
        self.task = None
        self._sync = None
        self._registered = asyncio.Event()
        self._closed = False
        self._busy = False

    def _layout(self):
        self._layout_options = self.entry.options
        self.weather = self.entry.options.get(WEATHER)
        self.mapping = slots(self.entry.options.get(OPTION, {}))
        self.tabs, self.labels, self.custom = panel_pages.navigation(
            self.entry.options, self.mapping, self.hass
        )
        if self.entry.options.get(POWER):
            self.mapping[panel_pages.first_slot(panel_pages.PAGE_COUNT)] = "_power"
        if self.entry.options.get(VISITORS, True):
            for slot in range(4):
                self.mapping[panel_pages.first_slot(VISITOR_PAGE) + slot] = (
                    f"_visit{slot}"
                )

        self.tabs = [
            n
            for n in panel_pages.with_special(self.tabs, self.entry.options)
            if panel_pages.first_slot(n) in self.mapping
        ]

    @property
    def api(self):
        return getattr(getattr(self.entry, "runtime_data", None), "api", None)

    def idle(self):
        """Whether this entry may run the panel: loaded, connected, supported."""
        runtime = getattr(self.entry, "runtime_data", None)
        connection = getattr(runtime, "connection_state", None)
        return bool(
            not self._closed
            and runtime is not None
            and runtime.api is not None
            and (connection is None or connection.available)
            and panel_supported(getattr(runtime, "capabilities", None))
        )

    @callback
    def check(self):
        """Release the HA link. Only a verified sync may reclaim an offline window."""
        if not self.idle():
            if self._camera:
                self._camera.ended("station_not_idle")
            self.lost()

    @callback
    def lost(self):
        if self.task:
            self.task.cancel()

    @callback
    def refresh(self, event):
        self.changed.set()

    @callback
    def stop(self):
        """The entry unloads: end the window and forget pending work."""
        self._closed = True
        if self._sync:
            self._sync.cancel()
        self.lost()

    async def close(self):
        self.stop()
        tasks = [t for t in (self.task, self._sync) if t is not None]
        await asyncio.gather(*tasks, return_exceptions=True)

    @callback
    def sync(self):
        """Tell the agent again whether its button opens the panel.

        At setup, after the agent reconnected (it keeps the choice in RAM
        only) and after the panel options changed.
        """
        if self._closed:
            return
        if self._sync and not self._sync.done():
            self._sync.cancel()
        self._sync = self.entry.async_create_background_task(
            self.hass, self._async_sync(), "C300X Smart Home setup"
        )

    async def _ensure_binary(self, api):
        try:
            return await self.binary.async_ensure(api)
        except (C300XAgentApiError, OSError, ValueError):
            # A previous upload may have left the button waiting for HA.
            # Disabling it also releases any pending request on the station.
            self.enabled = None
            if self.idle() and self.api is api:
                with contextlib.suppress(C300XAgentApiError, OSError, ValueError):
                    await api.async_configure_panel(False)
                    self.enabled = False
            raise

    async def _async_sync(self):
        api = self.api
        if api is None or not self.idle():
            return
        enabled = wanted(self.entry)
        try:
            if enabled:
                await self._ensure_binary(api)
            self.enabled = None
            configured = await api.async_configure_panel(enabled)
        except (C300XAgentApiError, OSError, ValueError) as err:
            _LOGGER.warning(
                "C300X Smart Home not set up on the station (%s)", type(err).__name__
            )
            return
        if configured.reported:
            self.binary.note_held(configured.held)
        self.enabled = enabled
        self._registered.set()
        if enabled and configured.offline and self.task is None and self.idle() and self.api is api:
            self.requested_at = None
            self._start(alarm=False, reconnect=True)
        # A confirmed agent registration should accept the next physical press.
        self.failures = 0
        self.retry_at = 0.0

    @callback
    def requested(self, *, alarm=False):
        """The station's Home Assistant button asked for the panel."""
        if self._closed or self.task or not self.idle():
            return
        if not wanted(self.entry):
            return
        if monotonic() < self.retry_at:
            _LOGGER.debug("Smart Home request ignored while starts fail")
            return
        self.requested_at = monotonic()
        self._busy = False
        self._start(alarm=alarm)

    def shown(self):
        """Whether the window is open on the station now."""
        started = self.started
        return bool(
            self.task is not None
            and started is not None
            and started.done()
            and not started.cancelled()
            and started.result()
        )

    async def notify(self, message, wake):
        """Show one line from Home Assistant in the open window.

        With ``wake`` a closed window is opened the way the **Open Smart
        Home on display** button opens it: the station's display asks the
        agent for the panel, as a press of its Home Assistant button does.
        """
        text = notice_text(message)
        if not self.shown():
            if not wake:
                raise home_assistant_error("panel_closed", entry=self.entry)
            await self._wake()
        self.notice = (text, monotonic() + NOTICE_SECONDS)
        self.changed.set()

    async def _wake(self):
        api = self.api
        if api is None or not self.idle() or not wanted(self.entry):
            raise home_assistant_error("panel_closed", entry=self.entry)
        if self.task is None:
            try:
                await api.async_open_smart_home()
            except (C300XAgentApiError, OSError, ValueError) as err:
                raise home_assistant_error("panel_not_opened", entry=self.entry) from err
        try:
            async with asyncio.timeout(WAKE_SECONDS):
                await self._shown.wait()
        except TimeoutError:
            pass
        if not self.shown():
            # A call, a busy station or another page kept the panel closed.
            raise home_assistant_error("panel_not_opened", entry=self.entry)

    def _start(self, *, alarm, reconnect=False):
        started = self.started = asyncio.get_running_loop().create_future()
        self.task = self.entry.async_create_background_task(
            self.hass, self._run(started, alarm=alarm, reconnect=reconnect), "C300X Smart Home"
        )

        @callback
        def ended(task):
            self.notice = None
            self._shown.clear()
            self.task = None
            self.started = None
            if not started.done():
                started.set_result(False)
            if started.result() or self._busy:
                # A busy station takes the next press at once.
                self.retry_at = 0.0
            else:
                self.retry_at = monotonic() + PAUSES[
                    min(max(self.failures, 1), len(PAUSES)) - 1
                ]

        self.task.add_done_callback(ended)
        return started

    def _failed(self, message, *args):
        """Warn once, then wait longer before each further start."""
        self.failures += 1
        _LOGGER.log(
            logging.WARNING if self.failures == 1 else logging.DEBUG, message, *args
        )

    async def _open_link(self):
        api = self.api
        digest = await self.binary.async_verified_digest()
        if digest and self.idle():
            try:
                return PanelLink(*await api.async_open_panel_session(digest))
            except C300XAgentApiConnectionError as err:
                if err.http_status != 409 or err.agent_state != "panel_binary_mismatch":
                    raise
        if not self.idle():
            return None
        digest = await self._ensure_binary(api)
        if not self.idle():
            return None
        reader, writer = await api.async_open_panel_session(digest)
        return PanelLink(reader, writer)

    async def _resume_link(self):
        api = self.api
        digest = await self.binary.async_verified_digest()
        attempt = 0
        while digest and self.idle() and wanted(self.entry) and self.api is api:
            self._registered.clear()
            try:
                return PanelLink(*await api.async_resume_panel_session(digest))
            except C300XAgentApiConnectionError as err:
                # The child may not yet have seen the old socket close.
                if err.http_status and not (
                    err.agent_state == "panel_busy" and attempt < 3
                ):
                    return None
            delay = PAUSES[min(attempt, len(PAUSES) - 1)]
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._registered.wait(), delay)
            attempt += 1
        return None

    async def _run(self, started, *, alarm, reconnect=False):
        try:
            if not self.idle():
                return
            if (
                self.requested_at is not None
                and monotonic() - self.requested_at > REQUEST_SECONDS
            ):
                return
            link = await self._resume_link() if reconnect else await self._open_link()
            while link is not None:
                try:
                    if not self.idle() or not wanted(self.entry):
                        return
                    self._layout()
                    try:
                        await self.exchange(link, started, alarm=alarm)
                    except (OSError, asyncio.IncompleteReadError):
                        if not started.done():
                            raise
                    except asyncio.CancelledError:
                        if self._closed:
                            with contextlib.suppress(OSError, RuntimeError):
                                link.stdin.write(b"STOP\n")
                        raise
                finally:
                    link.close()
                    await link.wait_closed()
                if self.last_exit != "connection_lost" or not started.done():
                    return
                self.notice = None
                alarm = False
                link = await self._resume_link()
        except C300XAgentApiConnectionError as err:
            if err.http_status == 409 and err.agent_state in BUSY_REFUSALS:
                # The station is busy with video or another window: no fault.
                self.last_exit = err.agent_state
                self._busy = True
                return
            if err.agent_state:
                self.last_exit = err.agent_state
            self._failed("Smart Home closed (%s)", type(err).__name__)
        except (C300XAgentApiError, ValueError, HomeAssistantError, OSError) as err:
            self._failed("Smart Home closed (%s)", type(err).__name__)
        except Exception:
            self.failures += 1
            _LOGGER.exception("Smart Home closed unexpectedly")


    def _layout_current(self):
        options = self.entry.options
        return options is self._layout_options or all(
            options.get(k) == self._layout_options.get(k)
            for k in PANEL_KEYS | {RETURN_AFTER}
        )

    async def _act(self, visible, message, expanded=None, catalog=None, agenda=None):
        """One press. Whatever fails here belongs to the entity, not the window."""
        if not self._layout_current():
            return
        try:
            if message == "EXTRA":
                if (
                    expanded is None
                    or expanded not in visible
                    or panel_pages.page_for(expanded) != panel_pages.ALARM
                    or not visible[expanded].startswith("alarm_control_panel.")
                ):
                    return
                key = self.entry.options.get(ALARM_ACTION)
                if action := shortcut_action(self.hass, key):
                    await self.hass.services.async_call(
                        action[1], action[2], {"entity_id": key}, blocking=True
                    )
                return
            slot, _, command = message.partition(" ")
            if (
                expanded == -1
                and slot.isdecimal()
                and int(slot) in visible
                and (
                    command.startswith(("gesture", "range ", "!", "^"))
                    or command in ("step-", "step+", "press")
                )
            ):
                return await panel_tiles.activate(
                    self.hass, self.entry.options, visible[int(slot)], command
                )
            await dispatch(
                self.hass,
                visible,
                message,
                expanded=expanded,
                scripts=self.entry.options.get(panel_scripts.SCRIPTS, ()),
                catalog=catalog,
            )
            if (
                agenda
                and agenda.key
                and agenda.key == visible.get(expanded)
                and message.startswith(f"{expanded} =")
            ):
                agenda.select(agenda.key, agenda.preferred)
                self.changed.set()
        except ValueError as err:
            # The state changed since the panel drew the control. The text of
            # the error can quote what was typed on the panel: never log it.
            _LOGGER.debug(
                "Smart Home press ignored (%s, %s)", type(err).__name__, _press_kind(message)
            )
        except Exception as err:  # noqa: BLE001 - somebody else's code
            _LOGGER.warning("Smart Home action failed (%s)", type(err).__name__)

    async def exchange(self, proc, started, *, alarm=False):
        clock = asyncio.get_running_loop().time
        start = clock()
        self._assist_announced = False
        try:
            resume = None
            while True:
                result = await self._exchange(proc, started, resume, alarm=alarm)
                if not isinstance(result, tuple):
                    self.last_exit = result or "invalid_message"
                    break
                self._layout()
                if not self.idle():
                    self.last_exit = "station_not_idle"
                    break
                if not self.tabs:
                    self.last_exit = "no_pages"
                    break
                resume = result if result[0] in self.tabs else (self.tabs[0], 0)
        except asyncio.CancelledError:
            self.last_exit = "cancelled" if self.idle() else "station_not_idle"
            raise
        except TimeoutError:
            # TCP_USER_TIMEOUT on an established link is a disconnect, not a failed launch.
            self.last_exit = "connection_lost" if started.done() else "request_failed"
            raise
        except (ValueError, HomeAssistantError):
            self.last_exit = "request_failed"
            raise
        except (ConnectionError, asyncio.IncompleteReadError, OSError):
            self.last_exit = "connection_lost"
            raise
        finally:
            self.last_seconds = round(clock() - start, 1)
            if (
                self.last_camera
                and self.last_camera.get("end") == "panel_exit"
                and "exit" not in self.last_camera
            ):
                self.last_camera["exit"] = self.last_exit

    async def _exchange(self, proc, started, resume=None, *, alarm=False):
        if resume is None and (
            self.entry.options is not self._layout_options
            or any(
                room.get("area")
                for room in self.entry.options.get(panel_pages.ROOMS, ())
            )
        ):
            self._layout()
        by_page = [[] for _ in range(VISITOR_PAGE + 1)]
        for slot in self.mapping:
            by_page[panel_pages.page_for(slot)].append(slot)
        counts = [len(group) for group in by_page]
        # Conditional pages leave the tab bar while their condition fails.
        conditions = {
            key
            for room in self.custom.values()
            if room.get("card") == "conditional"
            for key in dependencies(room["settings"])
        }
        styles = panel_tiles.settings(self.entry.options)
        shown = visible_tabs(self.tabs, self.custom, self.hass.states, styles)
        if resume is not None:
            page = resume[0]
        elif alarm and panel_pages.ALARM in shown:
            page = panel_pages.ALARM
        else:
            page = shown[0]
        if page in self.tabs and page not in shown:
            page = shown[0]
        extra = self.entry.options.get(ALARM_ACTION)
        de = panel_language.german(self.hass)
        agenda = Agenda(self.hass, self.changed, de)
        forecasts = TileForecasts(self.hass, self.changed, de)
        catalog = Catalog(self.hass, self.changed, de, self.mapping.values())
        previous_choices = previous_page = None
        energy = None
        charts = self.charts
        cameras = panel_camera.CameraView(self.hass, self.entry, proc.stdin)
        voice = PanelVoice(self.entry, proc.stdin)

        def announce_assist():
            if not self._assist_announced and voice.enabled:
                proc.stdin.write(b"ASSIST ON\n")
                self._assist_announced = True

        custom = self.custom
        grids = {
            n: spec
            for n, room in custom.items()
            if (spec := panel_pages.grid(room, counts[n]))
        }

        for n in (0, 4):
            if counts[n] > 8:
                grids[n] = panel_pages.grid({}, counts[n])
        for n in (1, 2):
            if counts[n] > 4:
                grids[n] = (4, 2)
        if counts[panel_pages.CAMERAS] > 4:
            grids[panel_pages.CAMERAS] = (2, 2)

        def valid_offset(page, offset):
            if page in grids:
                cols, rows = grids[page]
                return 0 <= offset < counts[page] and offset % (cols * rows) == 0
            if page == panel_pages.CLIMATE:
                return 0 <= offset < max(1, counts[page] - 1) and offset % 4 == 0
            return page == VISITOR_PAGE or offset == 0

        boards = Boards(
            self.hass,
            styles,
            self.changed,
            de,
            {n: room for n, room in custom.items() if room.get("card")},
            statistics=charts.statistics,
            online_maps=self.entry.options.get(ONLINE_MAPS, False),
        )
        self._camera = cameras

        def remember_camera(report):
            self.last_camera = report

        cameras.on_start = remember_camera
        expanded = -1
        access = Access(self.hass, self.entry.options, self.changed)
        visible = {}
        unsubscribe = None
        last = {}
        rendered = {}

        def previews():
            if boards.room:
                return {}
            if expanded >= 0:
                return visible
            return {
                i: key
                for i, key in visible.items()
                if key.startswith(("camera.", "image.", "_visit"))
                and (
                    key not in styles
                    or (
                        styles[key].get("show_entity_picture")
                        and panel_tiles.visible(styles[key], self.hass.states.get(key))
                    )
                )
            }

        last_controls_state = None
        cached_details = b""
        units = getattr(getattr(self.hass, "config", None), "units", None)
        unit = getattr(units, "temperature_unit", "°C")

        active_page = None
        playback = False
        visit_offset = 0

        refresh_seconds = 4

        def next_refresh():
            # A clock with seconds wakes at each new second while visible.
            return max(0.25, 1 - time() % 1) if boards.seconds else refresh_seconds

        def pause_page():
            nonlocal unsubscribe
            if unsubscribe:
                unsubscribe()
                unsubscribe = None
            cameras.select({}, -1)
            charts.select({})
            forecasts.select(())
            boards.select(None, {})
            agenda.select(None)
            catalog.select(None)
            access.select(None)
            if energy:
                energy.stop()

        def watch_page():
            boards.select(active_page if expanded < 0 else None, visible)
            if expanded >= 0:
                boards.location(visible)
            detail_key = visible.get(expanded)
            detail_style = styles.get(detail_key, {})
            forecasts.select(visible.values() if expanded < 0 and not boards.room else ())
            access.select(detail_key, modes=detail_style.get("alarm_modes"))
            agenda.select(detail_key, detail_style.get("forecast_type", "auto"))
            catalog.select(visible.get(expanded))
            subscribe()
            rendered.clear()
            last.clear()
            self.changed.set()

        def subscribe():
            nonlocal unsubscribe, refresh_seconds
            if unsubscribe:
                unsubscribe()
            keys = {key for key in visible.values() if not key.startswith("_")}
            refresh_seconds = 2 if (
                boards.room or expanded >= 0 or any(
                    key.startswith("weather.") or _clocked(key, styles.get(key))
                    for key in keys
                )
            ) else 4
            keys.update(conditions)
            keys.update(boards.keys())
            if "_power" in visible.values() and energy:
                keys.update(energy.watched())
            if self.weather:
                keys.add(self.weather)
            if extra and active_page == panel_pages.ALARM and expanded in self.mapping:
                keys.add(extra)
            unsubscribe = (
                async_track_state_change_event(self.hass, list(keys), self.refresh)
                if keys
                else None
            )

        def select(page, offset, room, detail, *, play=False):
            nonlocal visible, expanded, active_page, playback
            nonlocal visit_offset
            visit_offset = offset
            playback = play
            expanded = detail
            indices = by_page[page].copy() if 0 <= page < len(by_page) else []
            if not indices or not valid_offset(page, offset):
                raise ValueError("Invalid panel page")
            if (
                detail == HEADER_SLOT
                and self.weather
                and self.weather.startswith(("weather.", "sensor."))
            ):
                indices = [HEADER_SLOT]
            elif detail >= 0:
                if detail not in indices or self.mapping[detail] in (
                    "_power",
                    "_empty",
                ):
                    raise ValueError("Invalid panel detail")
                indices = [detail]
            elif page in grids:
                cols, rows = grids[page]
                indices = indices[offset : offset + cols * rows]
            elif page == 3:
                if room not in indices:
                    raise ValueError("Invalid panel room")
                indices.remove(room)
                indices = [room, *indices[offset : offset + 4]]
            if not indices:
                raise ValueError("Empty panel page")
            visible = {
                i: self.weather if i == HEADER_SLOT else self.mapping[i]
                for i in indices
            }
            if detail < 0 and custom.get(page, {}).get("card") in ("clock", "date"):
                visible = {}
            if page == VISITOR_PAGE:
                cameras.visitors.load(
                    offset, refresh=active_page != page, overview=detail < 0
                )
                if detail < 0 and cameras.visitors.total > 4:
                    first = panel_pages.first_slot(page)
                    visible.update({first + i: f"_visit{i}" for i in range(4, 8)})
            if page == panel_pages.ENERGY and active_page != page and energy:
                energy.select(energy.start)
            active_page = page
            cameras.ended("navigation")
            pause_page()
            watch_page()

        sent = None
        stage = "starting"
        layout_stopped = False

        async def send():
            nonlocal previous_page, energy, shown, layout_stopped
            nonlocal sent, stage, last_controls_state, cached_details, previous_choices
            while self.idle():
                if design is not None:
                    proc.stdin.write(b".\n")
                    await proc.stdin.drain()
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(editor_closed.wait(), 2)
                    continue
                if not self._layout_current():
                    # The panel options changed while the window is open, also
                    # untouched: end it, so removed pages, a switched-off online
                    # map and every other change apply at the next open.
                    layout_stopped = True
                    proc.stdin.write(b"STOP\n")
                    await proc.stdin.drain()
                    return
                announce_assist()
                stage = "rendering"
                self.changed.clear()
                pending = []
                snapshot = not last
                if conditions:
                    tabs = visible_tabs(self.tabs, custom, self.hass.states, styles)
                    if tabs != shown or snapshot:
                        shown = tabs
                        pending.append(
                            ("TABS " + "".join(f"{n:X}" for n in shown) + "\n").encode()
                        )
                if "_power" in visible.values() and energy is None:
                    current_view = visible
                    sources = await panel_energy.sources(self.hass)
                    if current_view is not visible or design is not None:
                        continue
                    if self.energy is None or self.energy.sources != sources:
                        self.energy = panel_energy.Energy(self.hass, self.changed, sources)
                    energy = self.energy
                    energy.configure(self.entry.options, de)
                    subscribe()
                if active_page == panel_pages.ALARM and expanded in self.mapping:
                    # "-" clears an action the wall editor removed.
                    action = shortcut_action(self.hass, extra) if extra else None
                    label = _text(action[0]) if action else "-"
                    if last.get("alarm_action") != label:
                        last["alarm_action"] = label
                        pending.append(f"EXTRA {label}\n".encode())
                if snapshot and active_page == VISITOR_PAGE:
                    current_view = visible
                    await cameras.visitors.check_recordings(self.hass, visible)
                    if visible is not current_view:
                        continue
                    pending.append(f"VISITS {cameras.visitors.total}\n".encode())
                if boards.room:
                    if snapshot:
                        if boards.room["card"] == "map":
                            label = ""
                            if expanded >= 0:
                                state = self.hass.states.get(visible[expanded])
                                label = _text(state.name) if state else "-"
                            pending.append(f"MAP {active_page}\t{label}\n".encode())
                        else:
                            pending.append(f"BOARD {active_page}\n".encode())
                    frame = boards.update()
                    if frame:
                        if boards.room["card"] != "map" and boards.paged != last.get(
                            "paged", False
                        ):
                            last["paged"] = boards.paged
                            pending.append(
                                b"BOARD_PAGES\n" if boards.paged else b"BOARD_SINGLE\n"
                            )
                        pending.append(
                            panel_camera.packet(
                                panel_pages.first_slot(active_page),
                                "B",
                                988,
                                424,
                                frame,
                                boards.serial,
                            )
                        )
                    elif frame == b"":
                        pending.append(b"BOARD_ERROR\n")
                # Fullscreen navigation needs picture metadata across all banks,
                # but only the selected source belongs in previews and subscriptions.
                if snapshot and visible.get(expanded, "").startswith(("camera.", "image.")):
                    for i in by_page[active_page]:
                        key = self.mapping[i]
                        if i != expanded and key.startswith(("camera.", "image.")):
                            pending.append(tile(
                                i, key, self.hass.states.get(key), unit,
                                style=styles.get(key), de=de, hass=self.hass,
                            ))
                for index, key in visible.items() if not boards.room else ():
                    if key.startswith("_visit"):
                        if not snapshot:
                            continue
                        row = cameras.visitors.row(index, de)
                    elif key == "_power":
                        row = energy.line()
                        extra_rows = energy.extras()
                        if extra_rows != last.get("energy"):
                            pending.append(extra_rows)
                            last["energy"] = extra_rows
                    elif key == "_empty":
                        label = (
                            "Keine passenden Geräte" if de else "No matching devices"
                        )
                        row = tile(index, "empty.room", None, de=de).replace(
                            b"empty.room", label.encode()
                        )
                    else:
                        state = self.hass.states.get(key)
                        style = styles.get(key) if expanded < 0 else None
                        if (
                            expanded >= 0
                            and key.startswith("sensor.")
                            and "unit" in styles.get(key, {})
                        ):
                            style = {"entity": key, "unit": styles[key]["unit"]}
                        forecast = (
                            panel_tiles.forecast_enabled(style, state)
                            if key.startswith("weather.")
                            else None
                        )
                        if not forecast and key in forecasts.feeds:
                            forecasts.select(forecasts.feeds.keys() - {key})
                        area = _area(self.hass, key)
                        # HA replaces state objects. Timers also change between events.
                        if (
                            not forecast
                            and not _clocked(key, style)
                            and index in rendered
                            and rendered[index][0] is state
                            and rendered[index][1] == area
                        ):
                            continue
                        rendered[index] = (state, area)
                        row = tile(
                            index,
                            key,
                            state,
                            unit,
                            area,
                            style=style,
                            de=de,
                            hass=self.hass,
                            forecasts=forecasts if forecast else None,
                        )
                    if row != last.get(index):
                        pending.append(row)
                        last[index] = row
                if not boards.room and (snapshot or (styles and pending)):
                    plots = {
                        i: k
                        for i, k in visible.items()
                        if k.startswith("sensor.")
                        and (
                            expanded >= 0
                            or k not in styles
                            or (
                                panel_tiles.needs_plot(styles[k])
                                and panel_tiles.visible(
                                    styles[k], self.hass.states.get(k)
                                )
                            )
                        )
                    }
                    if snapshot or plots != last.get("plots"):
                        charts.select(plots, styles)
                        last["plots"] = plots
                for index, plot in charts.update().items():
                    if last.get(("plot", index)) != plot:
                        pending.append(plot)
                        last["plot", index] = plot
                if self.notice or last.get("notice"):
                    text = (
                        self.notice[0]
                        if self.notice and monotonic() < self.notice[1]
                        else ""
                    )
                    if text != last.get("notice"):
                        pending.append((">" + text + "\n").encode())
                        last["notice"] = text
                    if not text:
                        self.notice = None
                if (
                    expanded >= 0
                    and not boards.room
                    and not visible[expanded].startswith("_")
                ):
                    agenda_rows = agenda.update()
                    if agenda_rows != last.get("agenda"):
                        pending.append(agenda_rows or b"=\n")
                        last["agenda"] = agenda_rows
                    current = self.hass.states.get(visible[expanded])
                    choices = catalog.update(current)
                    if (
                        snapshot
                        or current is not last_controls_state
                        or choices is not previous_choices
                        or previous_page != catalog.page
                    ):
                        previous_choices = choices
                        cached_details = detail_rows(
                            current,
                            hass=self.hass,
                            de=de,
                            catalog=catalog,
                            scripts=self.entry.options.get(panel_scripts.SCRIPTS, ()),
                        )
                        previous_page = catalog.page
                        last_controls_state = current
                    controls = cached_details + access.rows(_text, de=de)
                    if controls != last.get(-2):
                        pending.append(controls)
                        last[-2] = controls
                top = header(
                    self.hass.states.get(self.weather) if self.weather else None
                )
                if top != last.get(-1):
                    pending.append(top)
                    last[-1] = top
                remaining = refresh_seconds - (monotonic() - sent) if sent is not None else 0
                if not pending and not snapshot and remaining > 0:
                    stage = "waiting"
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(
                            self.changed.wait(), min(next_refresh(), remaining)
                        )
                    continue
                if design is not None:
                    continue
                pending.append(b"+\n" if snapshot else b".\n")
                proc.stdin.write(b"".join(pending))
                if not resuming and (snapshot or (styles and expanded < 0)):
                    sources = previews()
                    if snapshot or sources != last.get("previews"):
                        cameras.select(sources, expanded, play=playback)
                        last["previews"] = sources
                stage = "draining"
                await proc.stdin.drain()
                sent = monotonic()
                stage = "waiting"
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.changed.wait(), next_refresh())

        design = None
        editor_closed = asyncio.Event()
        delay = self.entry.options.get(RETURN_AFTER, DEFAULT_RETURN)
        if delay not in RETURN_TIMES:
            delay = DEFAULT_RETURN

        def layout(resume=""):
            proc.stdin.write(
                (
                    ("!D" if de else "!E")
                    + "".join("0123456789ABCDEFG"[n] for n in counts)
                    + ":"
                    + "".join(
                        f"{tab:X}"
                        for tab in [*shown, *(k for k in self.tabs if k not in shown)]
                    )
                    + ":"
                    + delay
                    + "\n"
                    + self.labels
                    + "".join(
                        f"GRID {n} {cols} {rows}\n" for n, (cols, rows) in grids.items()
                    )
                    + ("DESIGN ON\n" if wall_edit_enabled(self.entry.options) else "")
                    + resume
                ).encode()
            )

        resuming = False
        start_offset = 0
        if resume is not None:
            proc.stdin.write(b"DESIGN SAVED\n")
            if page in grids:
                cols, rows = grids[page]
                size = cols * rows
                start_offset = min(resume[1], counts[page] - 1) // size * size
            suffix = f" {start_offset}" if start_offset else ""
            layout(f"APPLY {page}{suffix}\n")
        else:
            layout(f"START {page}\n" if alarm and page == panel_pages.ALARM else "")
        select(
            page,
            start_offset,
            panel_pages.first_slot(panel_pages.CLIMATE),
            panel_pages.first_slot(page) if page == panel_pages.ALARM else -1,
        )
        writer = asyncio.create_task(send())
        self.last_heartbeat = None
        lights = _LightDrag(self)

        async def run_action(message):
            # A longer action goes on, also when the window closes.
            task = self.hass.async_create_task(
                self._act(visible, message, expanded, catalog, agenda)
            )
            done, _ = await asyncio.wait([task], timeout=ACTION_SECONDS)
            if done and not task.cancelled() and (action := task.result()):
                if action == "assist":
                    announce_assist()
                    voice.start()
                    return
                pages = tuple(panel_pages.PAGES)
                for target in shown:
                    key = pages[target] if target < len(pages) else target
                    if action == panel_pages.destination(key, self.custom):
                        proc.stdin.write(f"JUMP {active_page} {target}\n".encode())
                        await proc.stdin.drain()
                        break

        async def read():
            line = await proc.stdout.readline()
            if line == b"END 7\n":
                self.last_heartbeat = {
                    "phase": stage,
                    "seconds_since_drain": round(monotonic() - sent, 2)
                    if sent is not None
                    else None,
                    "view": "detail" if expanded >= 0 else "overview",
                    "sender": "running",
                }
                if writer.done():
                    error = None if writer.cancelled() else writer.exception()
                    self.last_heartbeat["sender"] = (
                        type(error).__name__ if error else "stopped"
                    )
            return line

        try:
            async with asyncio.timeout(12):
                line = await read()
            if not line and started.done():
                return "connection_lost"
            if line != (b"APPLIED\n" if resume is not None else b"READY\n"):
                return _exit_reason(line) or "startup_failed"
            if not self.idle():
                return "station_not_idle"
            if resume is None and not started.done():
                started.set_result(True)
                self._shown.set()
            self.failures = 0
            while True:
                line = await read()
                if layout_stopped:
                    return "layout_changed"
                if reason := _exit_reason(line):
                    return reason
                if writer.done():
                    writer.result()
                    return "sender_stopped"
                if not line:
                    return "connection_lost"
                if not self.idle():
                    return "station_not_idle"
                if line.startswith(b"D "):
                    await voice.stop()
                    if not wall_edit_enabled(self.entry.options):
                        return "invalid_message"
                    if line in (b"D OPEN\n", b"D ADD\n") and design is None:
                        insert = line == b"D ADD\n"
                        if insert and (
                            active_page not in custom
                            or custom[active_page].get("card")
                            or tuple(visible.values()) != ("_empty",)
                        ):
                            return "invalid_message"
                        if expanded >= 0 and active_page != panel_pages.ALARM:
                            return "invalid_message"
                        words = await self.hass.async_add_executor_job(
                            panel_design.labels, de
                        )
                        if not self.idle() or not wall_edit_enabled(self.entry.options):
                            return "station_not_idle"
                        editor_closed.clear()
                        design = panel_design.Design(self.hass, self.entry, de, words)
                        pause_page()
                        response = design.start(
                            active_page, visit_offset, custom.get(active_page)
                        )
                        if (
                            insert
                            and design.view == design.preview
                            and design.room
                            and not design.ids
                            and not design.extras()
                        ):
                            design.go(design.insert)
                            response = design.render()
                    elif design is not None and not design.closed:
                        response = design.handle(line)
                        if design.saved:
                            return design.page_index, design.grid_offset
                        if design.closed:
                            if not self._layout_current():
                                # Discarded draft positions do not identify saved rooms.
                                previous = custom.get(active_page)
                                if previous:
                                    rooms = self.entry.options.get(
                                        panel_pages.ROOMS, []
                                    )
                                    for index, room in enumerate(
                                        rooms, len(panel_pages.PAGES)
                                    ):
                                        if room["name"].strip() == previous["name"]:
                                            return index, visit_offset
                                    return -1, 0
                                return active_page, visit_offset
                            design = None
                            watch_page()
                            editor_closed.set()
                    else:
                        return "invalid_message"
                    proc.stdin.write(response)
                    await proc.stdin.drain()
                    continue
                if design is not None:
                    continue
                if not self._layout_current():
                    # The old slots cannot be served. EOF alone would leave
                    # the child waiting for a reconnect that HA never requests.
                    proc.stdin.write(b"STOP\n")
                    await proc.stdin.drain()
                    return "layout_changed"
                if line.startswith(b"A ") and len(line) <= 72 and line.endswith(b"\n"):
                    if line.isascii():
                        access.perform(line[:-1].decode("ascii"))
                    del line
                    continue
                message = panel_entry.command(line)
                if message is None:
                    return
                if message in ("H 0", "H 1"):
                    if message == "H 0":
                        await voice.stop()
                    elif expanded < 0 or active_page == panel_pages.ALARM:
                        announce_assist()
                        voice.start()
                    continue
                if message.startswith("Q "):
                    fields = message.split()[1:]
                    if (
                        active_page not in shown
                        or len(fields) not in (1, 2)
                        or not all(v.isdecimal() and len(v) <= 2 for v in fields)
                    ):
                        continue
                    target = int(fields[0])
                    at = shown.index(active_page)
                    start = 0
                    if len(fields) == 2:
                        start = int(fields[1])
                        cols, height = grids.get(target, (1, 4))
                        if (
                            target != active_page
                            or expanded >= 0
                            or (target not in grids and target != panel_pages.CLIMATE)
                            or abs(start - visit_offset) != cols * height
                            or not valid_offset(target, start)
                        ):
                            continue
                    elif target == active_page or target not in (
                        shown[at - 1],
                        shown[(at + 1) % len(shown)],
                    ):
                        continue
                    rows = []
                    if target == panel_pages.PAGE_COUNT:
                        if energy:
                            rows.append(energy.line(visible=False))
                    elif target in grids or not custom.get(target, {}).get("card"):
                        journal = None
                        if target == VISITOR_PAGE:
                            journal = Visitors(self.entry, self.hass)
                            journal.load()
                        limit = counts[target]
                        if target in grids:
                            cols, height = grids[target]
                            limit = cols * height
                        elif target == panel_pages.CLIMATE:
                            limit = 5
                        indices = by_page[target]
                        if target == panel_pages.CLIMATE and len(fields) == 2:
                            selected = next(iter(visible))
                            indices = [i for i in indices if i != selected]
                            limit = 4
                        for i in indices[start : start + limit]:
                            key = self.mapping[i]
                            if journal:
                                row = journal.row(i, de)
                            elif key.startswith("_"):
                                continue
                            else:
                                row = tile(
                                    i,
                                    key,
                                    self.hass.states.get(key),
                                    unit,
                                    _area(self.hass, key),
                                    style=styles.get(key),
                                    de=de,
                                    hass=self.hass,
                                )
                            rows.append(b"PEEK " + row)
                    proc.stdin.write(
                        b"".join(rows) + f"SHOW {' '.join(fields)}\n".encode()
                    )
                    await proc.stdin.drain()
                    continue
                if message.startswith("TURN "):
                    parts = message.split()
                    if (
                        len(parts) == 3
                        and parts[1].isdecimal()
                        and parts[2] in ("1", "-1")
                    ):
                        boards.turn(int(parts[1]), int(parts[2]))
                    continue
                if message.startswith("M "):
                    parts = message.split()
                    if len(parts) == 7 and all(
                        v.removeprefix("-").isdecimal() and len(v) <= 6
                        for v in parts[1:]
                    ):
                        boards.gesture(*map(int, parts[1:]))
                    continue
                if message.startswith("B "):
                    parts = message.split()
                    if (
                        not boards.room
                        or len(parts) != 4
                        or not all(v.isdecimal() for v in parts[1:])
                    ):
                        continue
                    selected = boards.touch(*map(int, parts[1:]))
                    if isinstance(selected, tuple) and selected[0] == "power":
                        await self._act(visible, f"{selected[1]} power", expanded)
                    elif selected in visible and expanded < 0:
                        key = visible[selected]
                        # A page card entry follows the tile's own tap action.
                        style = styles.get(key, {})
                        action = panel_tiles.gesture_value(
                            key, style.get("tap_action", "default")
                        )
                        if action == "none":
                            continue
                        if action not in ("default", "more-info"):
                            state = self.hass.states.get(key)
                            if (
                                not state
                                or not panel_tiles.visible(style, state)
                                or not panel_tiles.supported_gesture(
                                    key, style["tap_action"]
                                )
                            ):
                                continue
                            await run_action(
                                f"{selected} "
                                + ("power" if action == "toggle" else "gesture0")
                            )
                            continue
                        role = "CAM" if key.startswith("camera.") else "ROW"
                        proc.stdin.write(f"OPEN {selected} {role}\n".encode())
                        await proc.stdin.drain()
                    continue
                if message.startswith(("S ", "T ")):
                    cameras.control(message)
                    continue
                if boards.room and not message.startswith("V "):
                    continue
                if message.partition(" ")[0] == "CAMERA_ERROR":
                    cameras.decoder_failed(message.partition(" ")[2])
                    continue
                if message.startswith("W "):
                    # Only move the thumbnail window. Keep the page subscription
                    # and the header intact throughout a continuous scroll.
                    requested = message[2:]
                    if (
                        active_page == VISITOR_PAGE
                        and expanded < 0
                        and requested.isdecimal()
                        and len(requested) <= 4
                        and int(requested) % 2 == 0
                        and int(requested) <= 2 * ((cameras.visitors.total - 3) // 2)
                        and cameras.visitors.total > 4
                    ):
                        cameras.select({}, -1)
                        visit_offset = int(requested)
                        cameras.visitors.load(
                            visit_offset, refresh=False, overview=True
                        )
                        await cameras.visitors.check_recordings(self.hass, visible)
                        rows = b"".join(cameras.visitors.row(i, de) for i in visible)
                        proc.stdin.write(b"VISIT_ROW\n" + rows + b"+\n")
                        cameras.select(previews(), -1)
                        await proc.stdin.drain()
                    continue
                if message.startswith("E "):
                    parts = message.split()
                    if (
                        energy
                        and "_power" in visible.values()
                        and len(parts) == 3
                        and all(k.isdecimal() for k in parts[1:])
                        and energy.select(int(parts[1]), int(parts[2]))
                    ):
                        watch_page()
                        self.changed.set()
                    continue
                if message.startswith("L "):
                    if catalog.key and catalog.key == visible.get(expanded):
                        requested_page = message.removeprefix(f"L {expanded} ")
                        if requested_page.isdecimal():
                            catalog.turn(int(requested_page))
                    continue
                if message.startswith("P "):
                    if agenda.key and agenda.key == visible.get(expanded):
                        requested_page = message.removeprefix(f"P {expanded} ")
                        if requested_page.isdecimal():
                            agenda.turn(int(requested_page))
                    continue
                if message.startswith("F "):
                    if agenda.key and agenda.key == visible.get(expanded):
                        for period in (1, 2, 4):
                            if message == f"F {expanded} {period}":
                                agenda.choose(period)
                    continue
                if message.startswith(("V ", "R ")):
                    parts = message.split()
                    if len(parts) != 5:
                        return
                    target, offset, room, detail = map(int, parts[1:])
                    if self.mapping.get(detail, "").startswith(("camera.", "_visit")):
                        await voice.stop()
                    if parts[0] == "R":
                        if (
                            target == active_page == VISITOR_PAGE
                            and detail in visible
                            and visible[detail].startswith("_visit")
                            and offset == visit_offset
                        ):
                            select(target, offset, room, detail, play=True)
                        continue
                    select(target, offset, room, detail)
                    continue
                if await lights.submit(visible, message, expanded):
                    continue
                await run_action(message)
        finally:
            writer.cancel()
            await voice.close()
            self._camera = None
            cameras.ended("panel_exit")
            # Stop the camera even if another disconnect interrupts cleanup.
            pause_page()
            await asyncio.gather(writer, return_exceptions=True)
            await lights.flush()
            if energy:
                await energy.close()
            await boards.close()
            await catalog.close()
            await forecasts.close()
            await agenda.close()
            # Release the display before waiting on a slow remote camera.
            if cameras.jobs and not self.idle():
                proc.stdin.close()
            await cameras.close()
            await charts.close()
