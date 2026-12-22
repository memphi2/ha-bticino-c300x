from __future__ import annotations

import pytest

from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    DEFAULT_NAME,
)
from custom_components.bticino_c300x.discovery import (
    discovery_connection_updates,
    discovery_display_name,
    discovery_matches_entry,
    discovery_unique_id,
)


def test_discovery_unique_id_accepts_txt_properties() -> None:
    assert discovery_unique_id({b"serialno": b"C300X-001"}) == "c300x001"


def test_discovery_unique_id_prefers_stable_identity_keys() -> None:
    assert discovery_unique_id({"name": "Panel", "mac": "AA:BB:CC:00:11:22"}) == (
        "aabbcc001122"
    )


def test_discovery_unique_id_rejects_unidentified_advertisement() -> None:
    assert discovery_unique_id({"name": "Panel"}) is None


def test_discovery_display_name_strips_service_suffix() -> None:
    assert (
        discovery_display_name(
            {},
            "C300X Agent._bticino-c300x-agent._tcp.local.",
        )
        == DEFAULT_NAME
    )


def test_discovery_display_name_prefers_txt_friendly_name() -> None:
    assert (
        discovery_display_name(
            {b"friendly_name": b"Front door"},
            "C300X Agent._bticino-c300x-agent._tcp.local.",
        )
        == "Front door"
    )


def test_discovery_display_name_uses_default_for_generic_model() -> None:
    assert discovery_display_name({"model": "C300X"}, "") == DEFAULT_NAME


def test_discovery_connection_updates_validates_network_target() -> None:
    assert discovery_connection_updates(" c300x-agent.local ", 8091) == {
        CONF_AGENT_HOST: "c300x-agent.local",
        CONF_AGENT_PORT: 8091,
    }


@pytest.mark.parametrize(("host", "port"), [("", 8091), ("host", 0), ("host", 70000)])
def test_discovery_connection_updates_rejects_invalid_targets(
    host: str,
    port: int,
) -> None:
    with pytest.raises(ValueError):
        discovery_connection_updates(host, port)


def test_discovery_matches_entry_normalizes_identity() -> None:
    assert discovery_matches_entry("AA-BB-CC", "aa:bb:cc")


def test_discovery_unique_id_of_separators_only_is_no_identity() -> None:
    assert discovery_unique_id({"id": b"-:-"}) is None
    # The next identity key still counts.
    assert discovery_unique_id({"id": "::", "mac": "AA:BB:CC:00:11:22"}) == "aabbcc001122"


def test_each_model_has_its_own_zeroconf_type() -> None:
    import json
    from pathlib import Path

    from custom_components.bticino_c300x.discovery import (
        C100X_ZEROCONF_TYPE,
        C300X_ZEROCONF_TYPE,
        discovery_model,
    )

    assert C100X_ZEROCONF_TYPE == "_bticino-c100x-agent._tcp.local."
    assert C300X_ZEROCONF_TYPE == "_bticino-c300x-agent._tcp.local."
    manifest = json.loads((Path(__file__).resolve().parents[1]
                           / "custom_components/bticino_c300x/manifest.json").read_text())
    assert manifest["zeroconf"] == [C100X_ZEROCONF_TYPE, C300X_ZEROCONF_TYPE]
    assert discovery_model(C100X_ZEROCONF_TYPE) == "C100X"
    assert discovery_model(C300X_ZEROCONF_TYPE) == "C300X"
    assert discovery_model(None, "Door._bticino-c100x-agent._tcp.local.") == "C100X"
    assert discovery_model("", "Door._bticino-c300x-agent._tcp.local.") == "C300X"
    assert discovery_model("_other._tcp.local.", "Door") == ""


def test_discovery_display_name_strips_the_c100x_suffix() -> None:
    assert discovery_display_name({}, "Front door 334455._bticino-c100x-agent._tcp.local.") == (
        "Front door 334455"
    )


@pytest.mark.parametrize(
    ("live", "stored", "announced", "conflicts"),
    [
        ({"model": "C100X"}, None, "C300X", True),
        # The agent does not answer: the model it named last still counts.
        (None, "C100X", "C300X", True),
        (None, "C300X", "C300X", False),
        (None, None, "C100X", False),
    ],
)
def test_a_discovery_of_the_other_model_never_moves_a_known_entry(live, stored, announced, conflicts) -> None:
    from types import SimpleNamespace

    from custom_components.bticino_c300x.device_profile import STATION_MODEL
    from custom_components.bticino_c300x.discovery import discovery_model_conflicts

    entry = SimpleNamespace(
        data={STATION_MODEL: stored} if stored else {},
        runtime_data=SimpleNamespace(agent_info=live) if live else None,
    )
    assert discovery_model_conflicts(entry, announced) is conflicts
