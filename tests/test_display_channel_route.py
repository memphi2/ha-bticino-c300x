"""Exercise the local maintenance handler and the exported diagnostic fields."""

from types import SimpleNamespace

import pytest
from test_native_agent_maintenance_jobs import binary as binary
from test_native_agent_maintenance_jobs import lab as lab
from test_native_agent_maintenance_jobs import (
    maintenance_options as maintenance_options,
)
from test_native_agent_maintenance_jobs import response

from custom_components.bticino_c300x._api_normalize import normalize_device_user_status
from custom_components.bticino_c300x.diagnostics import _device_user_diagnostics
from native_agent.test.smoke import TOKEN

PATH = "/api/v1/maintenance/display-channel"


def test_channel_maintenance_contract(lab):
    payload = {"confirm": "set_display_channel", "enabled": True}
    for data in (None, payload):
        response(lab.request(PATH, data, headers={}), 401)
        response(lab.request(PATH, data, headers={"Authorization": "Bearer " + TOKEN}), 403)
    assert response(lab.request(PATH)) == {
        "ok": True, "supported": False, "enabled": False, "changed": False,
        "state": "skipped", "reason": "not_supported",
    }
    for invalid in ({"enabled": True}, {**payload, "enabled": "true"}):
        response(lab.request(PATH, invalid), 400)
    assert response(lab.request(PATH, payload), 409)["error"] == "not_supported"


@pytest.mark.parametrize(("state", "reason"), [
    ("active", ""), ("off", ""), ("unconfirmed", ""), ("skipped", "anchor_mismatch"),
    ("skipped", "not_applied"), ("skipped", "not_supported"),
])
def test_channel_diagnostic_codes(state, reason):
    raw = {"display_channel_state": state, "display_channel_reason": reason}
    status = normalize_device_user_status(raw)
    assert _device_user_diagnostics(SimpleNamespace(device_user_status=status)).items() >= raw.items()


def test_channel_diagnostics_do_not_export_unknown_device_text():
    raw = {"display_channel_state": "private text", "display_channel_reason": ["private"]}
    result = _device_user_diagnostics(SimpleNamespace(device_user_status=raw))
    assert not raw.keys() & result.keys()
