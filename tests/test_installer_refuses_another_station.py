"""Ownership is established on the SSH connection that would make the first write."""

import asyncio

import pytest
from installer_station import WLAN_ID, WLAN_MAC, WLAN_READ
from station_e2e import AGENT_DIR, Network, Station, bundle

from custom_components.bticino_c300x.device_installer import (
    C300XDeviceInstallError,
    C300XDeviceInstallRequest,
    async_install_device_agent,
)
from custom_components.bticino_c300x.install_identity import (
    UNCERTAIN,
    InstallBinding,
    InstallIntent,
    InstallOwner,
)
from custom_components.bticino_c300x.station_identity import (
    STATION_UNREADABLE,
    WRONG_STATION,
    agent_station_id,
)

PIN = "c300x-000350810210"
KEYS = ("a" * 40, "m" * 40)
OWNER = InstallOwner("existing-entry", PIN, *KEYS)


def _station(tmp_path, monkeypatch, firmware="1.7.19"):
    network = Network(monkeypatch, bundle(tmp_path / "package"))
    station = network.add(Station.with_agent(tmp_path, firmware, device_id=PIN, keys=KEYS,
                                             wifi=WLAN_MAC, current_bundle=network.component))
    station.write("/sys/class/net/usb0/address", "00:03:50:81:02:10\n")
    return network, station


def _install(station, intent, *, confirmed=False):
    user, account = next(iter(station.accounts.items()))
    request = C300XDeviceInstallRequest(
        host=station.ip, ssh_username=user, ssh_password=account.password, c100x_confirmed=confirmed,
        identity=intent,
    )
    return asyncio.run(async_install_device_agent(request, api_token="n" * 40, maintenance_token="t" * 40))


@pytest.mark.parametrize("firmware", ["1.7.19", "c100x-1.5.8"])
def test_add_reattaches_to_the_actual_owner_without_installing(tmp_path, monkeypatch, firmware):
    network, station = _station(tmp_path, monkeypatch, firmware)
    before = station.files()
    result = _install(station, InstallIntent((OWNER,)))
    assert result.binding == InstallBinding(OWNER.entry_id, PIN, True, WLAN_ID)
    assert result.installed_files == result.changed_files == ()
    assert not result.display_pending and not result.display_kind
    assert network.ssh_hosts == [station.ip] and station.commands[-1] == WLAN_READ
    assert len(station.commands) == 5  # uid, config, vendor folder, model and wlan0
    assert station.files() == before and station.log("init") == ["start"]
    assert station.log("firewall") == station.log("display") == []


@pytest.mark.parametrize("restart_fails", [False, True])
def test_targeted_install_commits_the_same_binding_to_config_and_result_or_error(tmp_path, monkeypatch, restart_fails):
    network, station = _station(tmp_path, monkeypatch)
    intent = InstallIntent((OWNER,), OWNER.entry_id)
    if restart_fails:
        station.fail_next("restart")
        with pytest.raises(C300XDeviceInstallError) as raised:
            _install(station, intent)
        assert raised.value.keys_written
        binding = raised.value.binding
    else:
        result = _install(station, intent)
        assert result.installed_files and f"{AGENT_DIR}/config.json" in result.changed_files
        binding = result.binding
    assert binding == InstallBinding(OWNER.entry_id, PIN, wlan_id=WLAN_ID)
    assert station.held_keys() == ("n" * 40, "t" * 40)
    assert station.config()["device"]["stationId"] == PIN and station.loaded()["device"]["stationId"] == PIN
    assert network.ssh_hosts == [station.ip] and station.commands.index(WLAN_READ) < next(
        i for i, cmd in enumerate(station.commands) if cmd.startswith("mkdir ")
    )


@pytest.mark.parametrize(("case", "reason"), [
    ("wrong-target", WRONG_STATION), ("competing-owner", UNCERTAIN),
    ("one-key-on-add", UNCERTAIN), ("unreadable-on-reset", STATION_UNREADABLE),
    ("shared-usb-on-reset", STATION_UNREADABLE), ("unreadable-on-add", UNCERTAIN),
])
def test_ambiguous_or_unproven_install_leaves_station_untouched(tmp_path, monkeypatch, case, reason):
    network, station = _station(tmp_path, monkeypatch)
    other = InstallOwner("other-entry", WLAN_ID, "b" * 40, "c" * 40)
    intent = InstallIntent((OWNER, other), other.entry_id)
    if case == "wrong-target":
        intent = InstallIntent((OWNER,), other.entry_id)
    elif case == "one-key-on-add":
        intent = InstallIntent((InstallOwner(OWNER.entry_id, PIN, KEYS[0], "z" * 40),))
    elif case in ("unreadable-on-reset", "shared-usb-on-reset", "unreadable-on-add"):
        station.run_init("stop")
        station.path(f"{AGENT_DIR}/config.json").unlink()
        station.write("/proc/sys/kernel/hostname", PIN.removeprefix("c300x-") + "\n")
        if case != "shared-usb-on-reset":
            station.path("/sys/class/net/wlan0/address").unlink()
        intent = InstallIntent() if case == "unreadable-on-add" else InstallIntent((OWNER,), OWNER.entry_id)
    before, init = station.files(), station.log("init")
    with pytest.raises(C300XDeviceInstallError, match=reason) as raised:
        _install(station, intent)
    assert not raised.value.keys_written and raised.value.binding is None
    assert network.ssh_hosts == [station.ip] and station.commands[-1] == WLAN_READ
    assert len(station.commands) == 5
    assert station.files() == before and station.log("init") == init
    assert station.log("firewall") == station.log("display") == []


@pytest.mark.parametrize("label", [PIN, PIN.replace("-", ""), "C300X-00:03:50:81:02:10"])
def test_only_station_label_spellings_are_normalized(label):
    assert agent_station_id(label) == PIN


@pytest.mark.parametrize("label", ["c30-0x000350810210", "c300x--000350810210", "c300x-000:350:810210",
                                   "c300x-000350810210\n", "c300x-door", "c300x-agent", "", None])
def test_punctuation_and_hostnames_cannot_create_station_ids(label):
    assert agent_station_id(label) is None
