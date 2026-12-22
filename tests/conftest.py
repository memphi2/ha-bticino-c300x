"""Keep shared HA validation aliases and exception types stable across tests."""

import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import homeassistant.components.camera  # noqa: F401
import homeassistant.const  # noqa: F401
import homeassistant.core as _ha_core
import homeassistant.exceptions  # noqa: F401
import homeassistant.helpers.aiohttp_client  # noqa: F401
import homeassistant.helpers.selector  # noqa: F401
import pytest


def _curl_include_dir() -> str | None:
    """Resolve the libcurl headers exactly as native_agent/Makefile does."""

    configured = os.environ.get("CURL_INCLUDE_DIR", "").strip()
    if configured:
        return configured
    pkg_config = shutil.which("pkg-config")
    if pkg_config is None:
        return None
    result = subprocess.run(
        [pkg_config, "--variable=includedir", "libcurl"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() or None


def _compiler_finds_curl_header() -> bool:
    """Report whether the compiler already resolves curl/curl.h on its own."""

    compiler = shutil.which("cc") or shutil.which("gcc")
    if compiler is None:
        return False
    probe = subprocess.run(
        [compiler, "-fsyntax-only", "-xc", "-"],
        input="#include <curl/curl.h>\n",
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def _export_curl_include_path() -> None:
    """Let the in-test C compiles find curl/curl.h without a system dev package.

    native_agent/Makefile resolves the directory from CURL_INCLUDE_DIR, falling
    back to pkg-config, but the tests that compile https_client.c assemble their
    own command lines and would miss it. CPATH reaches every one of them,
    present and future, without repeating include flags at each call site.

    The Makefile applies the directory with -idirafter, so it only ever acts as
    a fallback behind the system include path. CPATH instead behaves like -I and
    would take precedence, which would let the suite validate a different curl
    ABI than the shipped build compiles against. The probe below keeps the two
    paths equivalent: when the compiler already finds the header, nothing is
    exported and the system headers win here too.
    """

    if _compiler_finds_curl_header():
        return
    directory = _curl_include_dir()
    if directory is None:
        return
    if not os.path.exists(os.path.join(directory, "curl", "curl.h")):
        # pkg-config answers from libcurl.pc, which can outlive the headers. A
        # stale answer is usually a plain system directory, and putting one of
        # those on CPATH makes GCC warn that it is changing the search order for
        # a system directory and drop it from the system chain - which under the
        # tests' -Werror would fail every native compile far from the cause.
        return
    parts = [part for part in os.environ.get("CPATH", "").split(os.pathsep) if part]
    if directory not in parts:
        os.environ["CPATH"] = os.pathsep.join([*parts, directory])


_export_curl_include_path()


# Tests that run the host panel executable from the build cache.
HOST_PANEL_TESTS = (
    "test_panel_boards.py", "test_panel_build.py", "test_panel_camera.py", "test_panel_design.py",
    "test_panel_domain_matrix.py", "test_panel_entry.py", "test_panel_layout_options.py",
    "test_panel_tiles.py", "test_smart_home.py",
)


def _needs_host_panel(args: list[str]) -> bool:
    paths = [arg for arg in args if not arg.startswith("-")]
    return not paths or any(name in arg or arg.rstrip("/").endswith("tests") for arg in paths for name in HOST_PANEL_TESTS)


def _refresh_host_panel(args: list[str]) -> None:
    """Bring the cached host panel up to date with panel/, so no test runs an older build."""

    cache = os.environ.get("C300X_PANEL_CACHE", os.path.expanduser("~/.cache/c300x-panel"))
    lvgl = os.environ.get("C300X_PANEL_LVGL", os.path.join(cache, "lvgl"))
    if not _needs_host_panel(args) or not os.path.isdir(os.path.join(lvgl, ".git")):
        return
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    subprocess.run(["make", "-s", "-j4", "-C", os.path.join(root, "panel"), f"CACHE={cache}", f"LVGL={lvgl}", "dev"],
                   check=True, stdout=subprocess.DEVNULL)


def pytest_configure(config):
    # Once per run: the xdist workers start after the controller has built.
    if not hasattr(config, "workerinput"):
        _refresh_host_panel(list(config.invocation_params.args))

_HA_EXCEPTIONS = homeassistant.exceptions
_ERROR_TYPES = (
    _HA_EXCEPTIONS.HomeAssistantError,
    _HA_EXCEPTIONS.ServiceValidationError,
)


class StateChangeTracker:
    """Stand-in for async_track_state_change_event.

    Like Home Assistant it hands a state change only to the trackers of its
    entity.
    """

    def __init__(self) -> None:
        self.tracked: list[dict] = []

    def __call__(self, _hass, entity_ids, action):
        item = {"entity_ids": list(entity_ids), "action": action, "active": True}
        self.tracked.append(item)

        def unsubscribe() -> None:
            item["active"] = False

        return unsubscribe

    @property
    def active(self) -> list[dict]:
        return [item for item in self.tracked if item["active"]]

    def fire(self, data) -> None:
        for item in self.active:
            if data["entity_id"] in item["entity_ids"]:
                item["action"](SimpleNamespace(data=data))


@pytest.fixture
def state_changes(monkeypatch):
    """Record the entities tracked through async_track_state_change_event."""
    from homeassistant.helpers import event

    tracker = StateChangeTracker()
    monkeypatch.setattr(event, "async_track_state_change_event", tracker)
    return tracker


@pytest.fixture
def entity_ha_boundary(monkeypatch):
    """Replace only HA I/O for entity unit tests, never HA modules or classes."""
    from homeassistant.helpers import dispatcher, entity_registry, event, issue_registry

    from custom_components.bticino_c300x.entity import C300XEntity

    monkeypatch.setattr(C300XEntity, "async_write_ha_state", lambda self: setattr(self, "wrote_state", True))
    monkeypatch.setattr(C300XEntity, "async_on_remove", lambda self, cancel: setattr(self, "_remove_callback", cancel))
    monkeypatch.setattr(dispatcher, "async_dispatcher_connect", lambda *_: lambda: None)
    monkeypatch.setattr(dispatcher, "async_dispatcher_send", lambda *_: None)
    monkeypatch.setattr(event, "async_call_later", lambda *_: lambda: None)
    monkeypatch.setattr(issue_registry, "async_create_issue", lambda *args, **kwargs: None)
    monkeypatch.setattr(issue_registry, "async_delete_issue", lambda *args, **kwargs: None)
    monkeypatch.setattr(entity_registry, "async_get", lambda _: SimpleNamespace(async_get=lambda _: None))
    for name in (
        "entity", "binary_sensor", "button", "number", "select", "sensor",
        "switch", "switch_display", "services", "agent_diagnostics", "use_cases.common", "webhook",
    ):
        module = sys.modules.get(f"custom_components.bticino_c300x.{name}")
        if module is None:
            continue
        for attr, replacement in (
            ("async_dispatcher_connect", lambda *_: lambda: None),
            ("async_dispatcher_send", lambda *_: None),
            ("async_call_later", lambda *_: lambda: None),
        ):
            if hasattr(module, attr):
                monkeypatch.setattr(module, attr, replacement)


@pytest.fixture(autouse=True)
def event_device_registry_boundary(monkeypatch):
    """Stand-in for the device lookup of fired bus events: most tests run on a
    fake hass without registries. unit_entity.event_device_id itself stays real."""
    from custom_components.bticino_c300x import webhook

    monkeypatch.setattr(
        webhook, "event_device_id",
        lambda _hass, _entry, unit: f"device-unit-{unit}" if unit else "device-station",
    )


@pytest.fixture(autouse=True)
def no_home_assistant_of_an_earlier_test():
    """Each test starts without a current Home Assistant.

    homeassistant.core keeps the last HomeAssistant object made in a thread as
    that thread's current one, also after the test that made it has ended and
    closed its event loop. Code that looks it up, such as the translations of a
    flow's form, would then wait on that loop's unfinished work forever; which
    test ran before depends on how pytest-xdist shares out the tests.
    """
    _ha_core._hass.hass = None
    yield
    _ha_core._hass.hass = None


@pytest.fixture(autouse=True)
def no_deprecated_device_info_mapping(caplog):
    """HA reports dict-style DeviceInfo access through its log, not warnings.warn."""
    yield
    for phase in ("setup", "call", "teardown"):
        for record in caplog.get_records(phase):
            if record.name in ("homeassistant.helpers.device_registry", "homeassistant.helpers.frame"):
                message = record.getMessage()
                if "deprecated as device infos are dataclasses" in message:
                    pytest.fail(message)


@pytest.fixture(autouse=True)
def stable_home_assistant_exceptions():
    """Legacy entity stubs must not replace shared exception classes."""
    _check_exception_types()
    yield
    _check_exception_types()


def _check_exception_types():
    assert sys.modules["homeassistant.exceptions"] is _HA_EXCEPTIONS
    assert (
        _HA_EXCEPTIONS.HomeAssistantError,
        _HA_EXCEPTIONS.ServiceValidationError,
    ) == _ERROR_TYPES


@pytest.fixture(scope="session", autouse=True)
def native_build_directories(tmp_path_factory):
    """Tell tests/native_build.py where this run shares its agent builds."""
    import native_build

    native_build.use_run_directories(tmp_path_factory)


@pytest.fixture(scope="session", autouse=True)
def station_network(tmp_path_factory):
    """Agents started by tests read the station's wlan0 from here, not the host's interfaces."""
    from native_agent.test.smoke import fake_station_network

    root = fake_station_network(tmp_path_factory.mktemp("station-net"))
    previous = os.environ.get("C300X_NET_CLASS_ROOT")
    os.environ["C300X_NET_CLASS_ROOT"] = str(root)
    yield root
    if previous is None:
        os.environ.pop("C300X_NET_CLASS_ROOT", None)
    else:
        os.environ["C300X_NET_CLASS_ROOT"] = previous
