import assert from "node:assert/strict";
import test from "node:test";

import { C300XCardActions } from "../../custom_components/bticino_c300x/frontend/c300x-card-actions.js";

test("assigned entrance actions cannot fall through to a raw press or another owner", () => {
  const id = "button.gate", target = {entity_id:id, entry_id:"front", unit:"20", kind:"lock",
    reference:"front_unit_20_door/20/20"};
  const attrs = {default_unit:"20", entrance_actions:{door_unlock:target}};
  const h = {states:{[id]:{state:"unknown"}}, entities:{[id]:{platform:"bticino_c300x",config_entry_id:"front"}},
    callWS:async () => {}};
  const actions = new C300XCardActions({_hass:h, _sourceRole:() => "media", _entryId:() => "front",
    _cameraEntity:() => ({attributes:attrs})});
  const command = () => actions.deviceCommand("door_unlock",id);
  assert.deepEqual(command(), {type:"bticino_c300x/entrance/action",...target});
  h.entities[id].config_entry_id = "other";
  assert.equal(command(),null);
  h.entities[id].config_entry_id = "front";
  Object.assign(attrs,{call_kind:"ring",call_id:"ring",call_unit:"21",call_attribution:"caller_frame",door_entity_id:id});
  assert.equal(command(),null);
  attrs.call_unit = "20";
  assert.deepEqual(command(), {type:"bticino_c300x/entrance/action",...target,call_id:"ring"});
  attrs.entrance_actions.door_unlock = null;
  assert.equal(command(),null);
});

test("card sends the displayed assignment once and never falls back to a button press", async () => {
  const id = "button.gate";
  const target = {entity_id:id, entry_id:"front", unit:"20", kind:"lock", reference:"front_unit_20_door/20/20"};
  const attrs = {default_unit:"20", entrance_actions:{door_unlock:target}};
  const sent = [];
  const card = {
    _hass: {
      states:{[id]:{state:"unknown"}},
      entities:{[id]:{platform:"bticino_c300x",config_entry_id:"front"}},
      callService:async (...args) => sent.push(args),
      callWS:async command => { sent.push(command); throw new Error("unauthorized"); },
    },
    _sourceRole:() => "media", _entryId:() => "front", _cameraEntity:() => ({attributes:attrs}),
    _deviceActionEntity:() => id, _clearNotice() {}, _updateState() {},
  };
  const actions = new C300XCardActions(card);
  const expected = {type:"bticino_c300x/entrance/action", ...target};
  card._renderedDeviceCommands = {door_unlock: JSON.stringify(expected)};
  await actions.handleDeviceAction("door_unlock");
  assert.equal(card._error, "unauthorized");
  target.reference = "replacement";
  await actions.handleDeviceAction("door_unlock");
  assert.deepEqual(sent, [expected]);
});
