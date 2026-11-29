import assert from "node:assert/strict";

export async function checkFixedWebRTC(page) {
  const viewport = page.viewport();
  try {
    for (const width of [320, 1024]) {
      await page.setViewport({width, height: 760});
      const evidence = await page.evaluate(async () => {
        const id = "camera.fixed_test";
        const card = document.createElement("c300x-doorbell-call-card");
        const requests = [], offers = [];
        const state = {entity_id: id, state: "idle", attributes: {unit_id: "20", supported_features: 2}};
        const hass = {
          ...lab.hass,
          entities: {...lab.hass.entities, [id]: {device_id: "front-unit", platform: "bticino_c300x", translation_key: "unit_camera"}},
          states: {...lab.hass.states, [id]: state},
          callWS: (message) => {
            requests.push(message.type);
            return lab.hass.callWS(message);
          },
          connection: {...lab.hass.connection, subscribeMessage: (callback, message, options) => {
            offers.push([message.entity_id, options?.resubscribe]);
            return lab.hass.connection.subscribeMessage(callback, message);
          }},
        };
        card.setConfig({entity: id, show_media_history: false});
        card.hass = hass;
        document.querySelector("#mount").append(card);
        const peersBefore = lab.peers.size;
        try {
          await new Promise(requestAnimationFrame);
          card._actionButtonEl.click();
          const timeout = performance.now() + 7000;
          while ((!offers.length || (card._unitPlayer && !card._unitPlayer.player.videoWidth))
            && performance.now() < timeout) {
            await new Promise(resolve => setTimeout(resolve, 25));
          }
          const {player, client} = card._unitPlayer || {};
          const pc = client?.pc;
          const box = card._mediaEl.getBoundingClientRect();
          const ratioError = Math.abs(box.width / box.height - player?.videoWidth / player?.videoHeight);
          const picture = [player?.videoWidth, player?.videoHeight];
          const videoOnly = pc?.getTransceivers().every(t => t.direction === "recvonly" && t.receiver.track.kind === "video");
          const peersPlaying = lab.peers.size;
          if (player) card._actionButtonEl.click();
          await new Promise(resolve => setTimeout(resolve, 40));
          return {requests, offers, picture, ratioError, videoOnly, peersBefore, peersPlaying,
            peersAfter: lab.peers.size, closed: pc?.signalingState === "closed", removed: !player?.isConnected};
        } finally { card.remove(); }
      });
      assert.deepEqual(evidence.offers, [["camera.fixed_test", false]], JSON.stringify(evidence));
      assert.ok(evidence.requests.includes("camera/webrtc/get_client_config"));
      assert.ok(evidence.requests.every(command =>
        command.startsWith("camera/webrtc/") || command === "bticino_c300x/debug/status"), JSON.stringify(evidence));
      assert.ok(evidence.picture.every(px => px > 0) && evidence.ratioError < 0.02, JSON.stringify(evidence));
      assert.equal(evidence.videoOnly, true);
      assert.equal(evidence.peersPlaying, evidence.peersBefore + 1);
      assert.equal(evidence.peersAfter, evidence.peersBefore);
      assert.ok(evidence.closed && evidence.removed);
    }
  } finally { await page.setViewport(viewport); }
}
