"""Contract of the single pre-write SSH ownership decision."""

from dataclasses import replace
from types import SimpleNamespace

import pytest

from custom_components.bticino_c300x.install_identity import (
    CONF_STATION_WLAN_ID,
    UNCERTAIN,
    InstallBinding,
    InstallIdentityError,
    InstallIntent,
    InstallOwner,
    decide_install,
    install_intent,
    read_wlan_id,
)
from custom_components.bticino_c300x.station_identity import (
    STATION_UNREADABLE,
    WRONG_STATION,
)

USB = "c300x-000350810210"
WIFI = "c300x-001122334455"
OTHER = "c300x-001122334466"
A, M, B, N = (s * 32 for s in "ambn")
OWNER = InstallOwner("entry-a", USB.replace("-", ""), A, M)


def config(pin=USB, api=A, admin=M):
    return {"device": {"stationId": pin}, "api": {"token": api}, "maintenance": {"adminToken": admin}}


def test_existing_keys_plus_pin_are_read_only_when_adding_and_writable_only_for_selected_entry():
    assert decide_install(InstallIntent((OWNER,)), config(), WIFI) == InstallBinding("entry-a", USB, True, WIFI)
    assert decide_install(InstallIntent((OWNER,), "entry-a"), config(), WIFI) == InstallBinding(
        "entry-a", USB, False, WIFI,
    )
    assert decide_install(InstallIntent((OWNER,)), None, WIFI) == InstallBinding(None, WIFI, False, WIFI)


@pytest.mark.parametrize(("owners", "remote", "wlan", "wanted"), [
    ((OWNER,), None, WIFI, "entry-a"),
    ((OWNER,), config(USB, B, N), WIFI, None),
    ((OWNER,), config(OTHER), WIFI, "entry-a"),
    ((OWNER,), config(api=B), WIFI, None),
    ((OWNER,), config(pin=""), WIFI, None),
    ((OWNER,), config(), WIFI, "removed"),
    ((OWNER, replace(OWNER, entry_id="clone")), config(), WIFI, None),
    ((OWNER, InstallOwner("entry-b", WIFI, B, N)), config(), WIFI, None),
    ((replace(OWNER, wlan_id=OTHER),), config(), WIFI, "entry-a"),
    ((replace(OWNER, saved_id=OTHER),), config(), WIFI, "entry-a"),
    ((replace(OWNER, unique_id=WIFI, wlan_id=OTHER),), None, WIFI, None),
    ((replace(OWNER, disabled=True),), config(), WIFI, None),
    ((replace(OWNER, api_token="short", maintenance_token=""),), config(USB, "short", ""), WIFI, None),
    ((), {}, None, None),
    ((), {"device": None}, WIFI, None),
    ((OWNER,), config(pin=["invalid"]), WIFI, None),
])
def test_uncertain_or_wrong_evidence_never_authorizes_a_write(owners, remote, wlan, wanted):
    with pytest.raises(InstallIdentityError):
        decide_install(InstallIntent(owners, wanted), remote, wlan)


def test_independent_hardware_can_both_restore_and_distinguish_two_usb_labelled_stations():
    recorded = replace(OWNER, wlan_id=WIFI)
    assert decide_install(InstallIntent((recorded,), "entry-a"), None, WIFI).station_id == USB
    assert decide_install(InstallIntent((recorded,)), config(USB, B, N), OTHER) == InstallBinding(
        None, OTHER, wlan_id=OTHER,
    )
    with pytest.raises(InstallIdentityError, match=WRONG_STATION):
        decide_install(InstallIntent((recorded,), "entry-a"), None, OTHER)
    with pytest.raises(InstallIdentityError, match=STATION_UNREADABLE):
        decide_install(InstallIntent((OWNER,), "entry-a"), None, OTHER)


def test_current_wlan_id_itself_is_a_hardware_binding_even_if_both_keys_were_lost():
    owner = replace(OWNER, unique_id=WIFI)
    assert decide_install(InstallIntent((owner,), owner.entry_id), config(WIFI, B, N), WIFI).entry_id == owner.entry_id
    with pytest.raises(InstallIdentityError, match=UNCERTAIN):
        decide_install(InstallIntent((owner,)), config(WIFI, B, N), WIFI)


@pytest.mark.parametrize(("raw", "expected"), [
    ("00:11:22:33:44:55\n", WIFI), ("00:11:22:33:44:5A", "c300x-00112233445a"),
    ("", None), ("00:11:22:33:44:55x", None), ("00:00:00:00:00:00", None),
    ("03:11:22:33:44:55", None), ("02:11:22:33:44:55", None), ("01:11:22:33:44:55", None),
])
def test_no_other_interface_or_hostname_can_substitute_for_hardware(raw, expected):
    def run(command):
        assert "/sys/class/net/wlan0/address" in command
        assert "*" not in command and "usb" not in command and "hostname" not in command
        return raw
    assert read_wlan_id(run) == expected


def test_intent_snapshots_effective_credentials_privately_and_does_not_count_ignored_discovery():
    entry = SimpleNamespace(entry_id="entry-a", unique_id=USB, data={"agent_token": A, "maintenance_token": M,
                            CONF_STATION_WLAN_ID: WIFI}, options={"agent_token": B})
    ignored = SimpleNamespace(entry_id="ignore", source="ignore")
    intent = install_intent([entry, ignored], "entry-a")
    entry.options["agent_token"] = A
    assert intent.owners == (InstallOwner("entry-a", USB, B, M, WIFI),)
    assert B not in repr(intent) and M not in repr(intent)
