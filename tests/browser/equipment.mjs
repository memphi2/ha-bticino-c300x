import assert from "node:assert/strict";
import {resolve} from "node:path";

export async function checkEquipment(page, artifacts) {
  for (const width of [320, 720]) {
    await page.setViewport({width, height:720});
    const result = await page.evaluate(async () => {
      const mount = document.createElement("div");
      mount.style.cssText = "position:fixed;inset:0;z-index:10000;background:white;padding:12px;display:grid;align-content:start;gap:10px";
      document.body.append(mount);
      const specs = [["camera","tvcc","44","Courtyard <west>"],["intercom","external_intercom","13","Reception"],
        ["actuator","actuator","21","Courtyard output"]];
      const cards = [], calls = [];
      for (const [type,kind,address,name] of specs) {
        const domain = "bticino_c300x", station = "station-one", entry = "entry-one", device = kind+"-device";
        const id = "sensor.address_"+kind, base = {platform:domain,device_id:device,config_entry_id:entry};
        const h = {...lab.hass, language:"en", devices:{
          [station]:{config_entries:[entry], identifiers:[[domain,station]]},
          [device]:{config_entries:[entry], identifiers:[[domain,station+":accessory:"+kind+":"+address]],via_device_id:station,name}},
          entities:{[id]:{...base,entity_id:id,translation_key:"bus_address",unique_id:station+"_accessory_"+kind+"_"+address+"_bus_address"}},
          states:{[id]:{state:address,attributes:{}}},callService:(...args)=>calls.push(args)};
        if (type === "actuator") {
          const button = "button.output", aid = "station_actuator_21";
          h.entities[button] = {...base,entity_id:button,unique_id:station+"_device_activation_"+aid};
          h.states[button] = {state:"unknown",attributes:{activation_type:kind,activation_id:aid,address,source:"station",unit:null}};
          h.callWS = async msg => Object.fromEntries(msg.entity_ids.map(id => [id,h.entities[id]]));
        }
        const card = document.createElement("c300x-doorbell-call-card");
        card.setConfig({card_type:type,entity:id,entry_id:entry}); mount.append(card); card.hass=h; cards.push(card);
      }
      await new Promise(requestAnimationFrame);
      window.equipmentPanel = mount;
      cards[2]._actionButtonEl.click();
      await new Promise(requestAnimationFrame);
      return {calls, rows:cards.map(card => {
        const root = card.shadowRoot, visible = el => el.getBoundingClientRect().width > 0;
        return [root.querySelector(".title").textContent,root.querySelector(".secondary").textContent,
          root.querySelector(".row-action").title,visible(root.querySelector(".media")),
          visible(root.querySelector(".door-action")),visible(root.querySelector(".mic-action")),
          root.querySelector(".body").scrollWidth <= root.querySelector(".body").clientWidth];
      })};
    });
    assert.deepEqual(result.rows.map(r=>[r[0],r[2],...r.slice(3)]),[
      ["Courtyard <west>","Device details",false,false,false,true],["Reception","Device details",false,false,false,true],
      ["Courtyard output","Activate",false,false,false,true]]);
    assert.ok(result.rows.every(row=>row[1].includes("Bus address:")));
    assert.deepEqual(result.calls,[["button","press",{entity_id:"button.output"}]]);
    await page.screenshot({path:resolve(artifacts,"equipment-"+width+".png")});
    await page.evaluate(()=>{ window.equipmentPanel.remove(); delete window.equipmentPanel; });
  }
}
