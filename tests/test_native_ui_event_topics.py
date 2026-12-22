"""The display's long poll names its topics; the agent's HTTP answers follow them."""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.error
import urllib.request

import pytest
from native_build import default_host_agent

from native_agent.test.smoke import (
    TOKEN,
    api_get,
    api_post,
    free_tcp_ports,
    wait_for_health,
)

EVENTS = "/api/v1/display-bridge/events"


@pytest.fixture(scope="module")
def native_binary(tmp_path_factory):
    return default_host_agent(tmp_path_factory)


@pytest.fixture
def agent(native_binary, tmp_path):
    api, ui = free_tcp_ports(2)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "listen": {"host": "127.0.0.1", "apiPort": api, "uiPort": ui},
        "api": {"token": TOKEN}, "displayBridge": {"enabled": True},
        "events": {"udp": {"enabled": False}}, "mdns": {"enabled": False},
        "video": {"enabled": False}, "mqtt": {"enabled": False},
    }))
    process = subprocess.Popen([str(native_binary), "--config", str(config)], cwd=tmp_path)
    try:
        wait_for_health(api)
        api_post(api, "/api/v1/display-bridge", {
            "webhook_url": "http://127.0.0.1:1/webhook", "shared_secret": "secret",
        })
        yield api, ui
    finally:
        process.terminate()
        process.wait(timeout=5)


class Waiter(threading.Thread):
    """One long poll of a display page."""

    def __init__(self, ui: int, query: str) -> None:
        super().__init__(daemon=True)
        self.url = f"http://127.0.0.1:{ui}/ui/events/next?{query}"
        self.answer: dict | None = None
        self.start()

    def run(self) -> None:
        with urllib.request.urlopen(self.url, timeout=10) as response:
            self.answer = json.loads(response.read())

    def result(self) -> dict:
        self.join(timeout=10)
        assert self.answer is not None, "the long poll was not answered"
        return self.answer


def _waiters(ui: int) -> int:
    return api_get(ui, "/ui/events/status", authorized=False)["waiters"]


def _sleeping(ui: int, count: int) -> None:
    for _ in range(200):
        if _waiters(ui) == count:
            return
        threading.Event().wait(0.01)
    raise AssertionError(f"{_waiters(ui)} waiters, expected {count}")


def test_waiter_is_woken_for_its_topics_and_the_sender_is_told(agent) -> None:
    api, ui = agent
    home = Waiter(ui, "since=0&topics=memos,notifications")
    _sleeping(ui, 1)

    # Nobody shows the alarm: the waiter sleeps on and Home Assistant learns it.
    for number in range(1, 4):
        assert api_post(api, EVENTS, {"topic": "alarm"}, expected_status=202) == {
            "ok": True, "revision": number, "topic": "alarm", "listening": False,
        }
    status = api_get(ui, "/ui/events/status", authorized=False)
    assert (status["revision"], status["waiters"], status["waiters_woken"]) == (3, 1, 0)

    told = api_post(api, EVENTS, {"topic": "notifications"}, expected_status=202)
    assert told["listening"] is True
    assert home.result() == {
        "ok": True, "changed": True, "revision": 4, "topics": ["notifications"], "reset": False,
    }
    assert api_get(ui, "/ui/events/status", authorized=False)["waiters_woken"] == 1

    # The next long poll of the same page: answered at once for what came in
    # between, asleep when that was nothing of its own.
    api_post(api, EVENTS, {"topic": "alarm"}, expected_status=202)
    asleep = Waiter(ui, "since=4&topics=memos,notifications")
    _sleeping(ui, 1)
    dashboard = Waiter(ui, "since=4&topics=alarm,notifications")
    assert dashboard.result() == {
        "ok": True, "changed": True, "revision": 5, "topics": ["alarm"], "reset": False,
    }
    # A revision from before an agent restart cannot be compared.
    assert Waiter(ui, "since=900&topics=memos").result() == {
        "ok": True, "changed": True, "revision": 5, "topics": [], "reset": True,
    }
    assert _waiters(ui) == 1
    api_post(api, EVENTS, {"topic": "memos"}, expected_status=202)
    assert asleep.result()["topics"] == ["memos"]


def test_topics_must_be_a_list_of_event_names(agent) -> None:
    _api, ui = agent
    for topics in ("memos%22", "Memos", "a" * 200):
        with pytest.raises(urllib.error.HTTPError) as refused:
            urllib.request.urlopen(f"http://127.0.0.1:{ui}/ui/events/next?since=0&topics={topics}", timeout=5)
        assert refused.value.code == 400
        assert json.loads(refused.value.read()) == {"ok": False, "error": "invalid_topics"}
    assert _waiters(ui) == 0
