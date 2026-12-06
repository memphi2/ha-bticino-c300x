import assert from "node:assert/strict";
import test from "node:test";
import {handleEquipmentAction, sourceView} from "../../custom_components/bticino_c300x/frontend/c300x-source-view.js";

const first = "aabbccdd-1", next = "aabbccdd-2";
function fixture(address = "18") {
  const command = [], peer = "sensor.peer", button = "button.hangup", event = "event.intercom";
  const row = (entity_id, device_id) => ({entity_id, device_id, platform:"bticino_c300x", config_entry_id:"A", unique_id:entity_id});
  const rows = {[peer]:row(peer, "child"), [button]:row(button, "station")};
  const route = {entry:"A", id:peer, address, kind:"internal_intercom", device:"child", stationDevice:"station",
    identity:"this peer", button:"button.call", intercom:{event, call:"button.call", hangup:button, hangupReady:true}};
  const card = {_hass:{callService:(...args) => command.push(args), callWS:async msg => {
    if (msg.type === "config/entity_registry/get_entries") { await card.onLookup?.(); return rows; }
    command.push(msg);
  }}, _sourceRole:() => "equipment", _equipmentRoute:() => route, _equipmentRegistry:{read:(_h, id) => rows[id]},
  _label:k => k, _updateState:() => {}, _entitySnapshot:() => ({state:new Date().toISOString(),
    attributes:{phase:"ringing", direction:"incoming", kind:"internal", peer:address, intercom_call_id:card.id}})};
  const render = id => { card.id = id; card._renderedSourceAction = JSON.stringify(sourceView(card).action); };
  return {card, command, render, button};
}

for (const when of ["before click", "during registry check", "agent restart"]) {
  test("a replacement intercom call to the same peer is not ended: " + when, async () => {
    const {card, command, render} = fixture();
    render(first);
    if (when === "during registry check") card.onLookup = () => { card.id = next; };
    else card.id = when === "agent restart" ? "ee112233-1" : next;
    await handleEquipmentAction(card);
    assert.deepEqual(command, []);
  });
}

test("hangup carries exactly the displayed call, never a station-wide button press", async () => {
  const {card, command, render, button} = fixture();
  for (const id of [first, next]) { render(id); await handleEquipmentAction(card); }
  assert.deepEqual(command, [first, next].map(intercom_call_id => ({
    type:"bticino_c300x/intercom/hangup", entity_id:button, entry_id:"A", intercom_call_id})));
  command.length = 0;
  for (const id of [null, 2, "18", "bad", "aabbccdd-1\n"]) { render(id); await handleEquipmentAction(card); }
  assert.deepEqual(command, []);
});

test("the card of a station at the own address hangs up its call", async () => {
  // Two stations at where 11: the other one is the unit at 11, and its call is that unit's.
  const {card, command, render, button} = fixture("11");
  render(first);
  await handleEquipmentAction(card);
  assert.deepEqual(command, [{type:"bticino_c300x/intercom/hangup", entity_id:button, entry_id:"A", intercom_call_id:first}]);
});
