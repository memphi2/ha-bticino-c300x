"""History read for graphs on page cards and in grids or stacks."""

from datetime import UTC, datetime, timedelta

from homeassistant.core import State

from custom_components.bticino_c300x import panel_boards

NOW = datetime(2026, 3, 4, 18, 0, tzinfo=UTC)


def recorder(monkeypatch, states):
    """Answer like the Recorder: newest rows first, cut at the limit."""
    from homeassistant.components.recorder import history

    calls = []

    def changes(hass, start, end, key, **kw):
        calls.append(kw)
        rows = sorted(
            (s for s in states if start <= s.last_updated <= end),
            key=lambda s: s.last_updated,
            reverse=True,
        )
        return {key: rows[: kw["limit"]]}

    monkeypatch.setattr(history, "state_changes_during_period", changes)
    monkeypatch.setattr(panel_boards.dt, "utcnow", lambda: NOW)
    return calls


def test_graph_covers_the_chosen_hours_not_only_the_newest_states(monkeypatch):
    # 223 changes over twelve hours, as a CPU sensor reports them.
    step = 12 * 3600 / 223
    states = [
        State(
            "sensor.attic_cpu",
            str(20 + i % 17),
            last_updated=NOW - timedelta(seconds=12 * 3600 - (i + 0.5) * step),
        )
        for i in range(223)
    ]
    states[5] = State("sensor.attic_cpu", "95", last_updated=states[5].last_updated)
    recorder(monkeypatch, states)
    shown = panel_boards._history(None, ["sensor.attic_cpu"], 12, False, True)[
        "sensor.attic_cpu"
    ]
    assert shown[0] is states[0]
    assert shown[-1] is states[-1]
    # The peak in the first hour survives thinning.
    assert states[5] in shown
    assert len(shown) <= 4 * panel_boards.GRAPH_SLOTS
    assert shown == sorted(shown, key=lambda s: s.last_updated)


def test_graph_keeps_both_motion_pulses_in_one_slot():
    start = NOW - timedelta(days=1)
    states = [
        State("binary_sensor.motion", value, last_updated=start + timedelta(minutes=m + offset))
        for m in range(0, 1440, 20)
        for offset, value in [(0, "on"), (3, "off"), (7, "on"), (10, "off")]
    ]
    assert panel_boards._thin(states, start, NOW) == states


def test_graph_keeps_sensor_gap_and_first_recovered_value():
    start = NOW - timedelta(days=1)
    states = [
        State("sensor.power", "unavailable" if m == 3 else str(m),
              last_updated=start + timedelta(minutes=m))
        for m in range(1440) if not 4 <= m < 9
    ]
    shown = panel_boards._thin(states, start, NOW)
    assert shown[:4] == [states[i] for i in (0, 2, 3, 4)]
    assert len(shown) < len(states)


def test_activity_still_lists_only_the_newest_states(monkeypatch):
    states = [
        State("input_select.hall_mode", f"m{i}", last_updated=NOW - timedelta(minutes=i))
        for i in range(200)
    ]
    calls = recorder(monkeypatch, states)
    shown = panel_boards._history(None, ["input_select.hall_mode"], 12, False)[
        "input_select.hall_mode"
    ]
    assert calls[0]["limit"] == 128
    assert [s.state for s in shown] == [f"m{i}" for i in range(127, -1, -1)]


def test_short_graph_history_is_kept_whole(monkeypatch):
    states = [
        State("sensor.shed_power", str(i), last_updated=NOW - timedelta(hours=i))
        for i in range(3)
    ]
    calls = recorder(monkeypatch, states)
    shown = panel_boards._history(None, ["sensor.shed_power"], 6, False, True)
    assert calls[0]["limit"] == panel_boards.GRAPH_STATES + 1
    assert shown["sensor.shed_power"] == states[::-1]
