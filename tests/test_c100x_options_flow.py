"""The settings of a C100X open through Home Assistant's own flow manager.

Home Assistant refuses a form or menu whose step the flow does not have, so
every ``_c100x`` twin of a text needs a step of that name.
"""

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant import data_entry_flow

from custom_components.bticino_c300x.config_flow import (
    BticinoC300XConfigFlow,
    BticinoC300XOptionsFlow,
)
from custom_components.bticino_c300x.model_names import C100X_STEPS


class OptionsManager(data_entry_flow.FlowManager):
    """Home Assistant's flow manager with one options flow."""

    def __init__(self, hass, entry):
        super().__init__(hass)
        self.entry = entry

    async def async_create_flow(self, handler_key, *, context=None, data=None):
        return BticinoC300XOptionsFlow(self.entry)

    async def async_finish_flow(self, flow, result):
        return result


C100X = {"model": "C100X", "display_kind": "qt5_ondisk"}
C300X = {"model": "C300X", "display_kind": "qt4_ondisk"}
CONFIRMED = {"c100x_display": {"confirmed": True}, "display_bridge": {"supported": True}}


@pytest.mark.parametrize(("info", "capabilities", "suffix", "area"), [
    (C100X, {}, "_c100x", "dashboard_alarm"),
    (C100X, CONFIRMED, "_c100x", "display"),
    (C300X, {}, "", "display"),
], ids=["c100x", "c100x-display-pages", "c300x"])
def test_the_settings_open(info, capabilities, suffix, area):
    entry = SimpleNamespace(
        data={"agent_host": "station.invalid"}, options={}, entry_id="entry",
        runtime_data=SimpleNamespace(agent_info=info, capabilities=capabilities),
    )

    async def open_settings():
        hass = SimpleNamespace(loop=asyncio.get_running_loop(), data={}, config=SimpleNamespace(components=set()))
        manager = OptionsManager(hass, entry)
        menu = await manager.async_init("entry", context={})
        assert (menu["type"], menu["step_id"]) == ("menu", f"init{suffix}")
        assert area in menu["menu_options"]
        if area != "display":
            return
        display = await manager.async_configure(menu["flow_id"], {"next_step_id": "display"})
        assert (display["type"], display["step_id"]) == ("menu", f"display{suffix}")
        back = await manager.async_configure(menu["flow_id"], {"next_step_id": "init"})
        assert (back["type"], back["step_id"]) == ("menu", f"init{suffix}")

    asyncio.run(open_settings())


def test_every_c100x_text_step_exists():
    for step in C100X_STEPS:
        flows = [flow for flow in (BticinoC300XConfigFlow, BticinoC300XOptionsFlow) if hasattr(flow, f"async_step_{step}")]
        assert flows, step
        for flow in flows:
            assert hasattr(flow, f"async_step_{step}_c100x"), (flow.__name__, step)
