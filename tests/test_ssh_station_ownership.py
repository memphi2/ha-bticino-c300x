"""A bootstrap may only change the installation it can identify on its SSH session."""

import asyncio

import pytest
import test_station_reinstall_e2e as fixture

from custom_components.bticino_c300x import config_flow
from custom_components.bticino_c300x.const import CONF_AGENT_HOST

network = fixture.network


def test_add_reattaches_the_existing_station_without_reinstalling(network, tmp_path):
    station = network.add(fixture.Station.with_agent(tmp_path, "1.7.19", ip=fixture.SECOND_IP,
                          device_id=fixture.SHARED, wifi=fixture.SECOND_WIFI, keys=fixture.KEYS,
                          current_bundle=network.component))
    entry = fixture._entry_with_the_keys(fixture.IP)
    ha = fixture.HA([entry])
    before = station.files()

    _, result = asyncio.run(ha.setup(fixture.SECOND_IP))

    fixture._nothing_written(station, before)
    assert (result["type"], result["reason"]) == ("abort", "station_entry_updated")
    assert ha.entries == [entry] and entry.data[CONF_AGENT_HOST] == fixture.SECOND_IP
    assert station.held_keys() == fixture.KEYS


def test_a_freshly_reset_monitor_is_not_claimed_by_a_shared_usb_label(network, tmp_path):
    station = fixture._station(network, tmp_path, "2.0.2", device_id=fixture.SHARED, wifi=fixture.SECOND_WIFI)
    fixture._reflash(station)
    entry = fixture._saved_entry(fixture.SHARED_UNIQUE_ID, fixture.IP)
    ha = fixture.HA([entry])
    ha.station = station
    files, saved = station.files(), dict(entry.data)

    _, result = asyncio.run(fixture._readd_with_install(ha))

    assert station.files() == files and station.loaded() is None
    assert entry.data == saved and ha.entries == [entry] and not ha.registry.reloaded
    assert result.get("reason") in {"reinstall_station_unreadable", "address_of_another_station"}


def test_changed_target_cannot_rotate_another_owned_monitors_keys(network, tmp_path, monkeypatch):
    first = network.add(fixture.Station.with_agent(tmp_path, "2.0.2", ip=fixture.SECOND_IP,
                        device_id=fixture.SECOND, keys=fixture.SECOND_KEYS, current_bundle=network.component))
    owned = fixture.Station.with_agent(tmp_path / "replacement", "2.0.2", ip=fixture.SECOND_IP,
                                      device_id=fixture.SHARED, wifi=fixture.SECOND_WIFI, keys=fixture.KEYS,
                                      current_bundle=network.component)
    before = first.files(), owned.files()
    install = config_flow.async_install_device_agent

    async def arriving_on_owned_monitor(request, **kwargs):
        network.add(owned)
        return await install(request, **kwargs)

    monkeypatch.setattr(config_flow, "async_install_device_agent", arriving_on_owned_monitor)
    entry = fixture._entry_with_the_keys(fixture.IP)
    ha = fixture.HA([entry])
    _, result = asyncio.run(ha.setup(fixture.SECOND_IP))

    fixture._nothing_written(first, before[0], keys=fixture.SECOND_KEYS)
    fixture._nothing_written(owned, before[1])
    assert ha.entries == [entry] and owned.held_keys() == fixture.KEYS
    assert result["type"] != "create_entry"


@pytest.mark.parametrize("firmware", ["1.7.19", "2.0.2", "3.0.6"])
def test_reflash_recovers_usb_entry_from_previously_recorded_wlan(network, tmp_path, firmware):
    station = fixture._station(network, tmp_path, firmware, device_id=fixture.SHARED, wifi=fixture.SECOND_WIFI)
    fixture._reflash(station)
    entry = fixture._saved_entry(fixture.SHARED_UNIQUE_ID, fixture.IP)
    entry.data["station_wlan_id"] = fixture.SECOND
    ha = fixture.HA([entry])
    ha.station = station
    _, result = asyncio.run(fixture._readd_with_install(ha))

    assert result["reason"] == "reinstall_entry_updated" and ha.entries == [entry]
    assert station.config()["device"]["stationId"] == fixture.SHARED
    assert station.held_keys() == (entry.data["agent_token"], entry.data["maintenance_token"])
