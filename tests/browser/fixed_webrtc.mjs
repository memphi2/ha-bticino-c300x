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
            if (lab.isOffer(message)) offers.push([message.entity_id, options?.resubscribe]);
            return lab.hass.connection.subscribeMessage(callback, message);
          }},
        };
        card.setConfig({entity: id, show_media_history: false});
        card.hass = hass;
        document.querySelector("#mount").append(card);
        const peersBefore = lab.peers.size;
        const withAudio = lab.withAudio;
        // The outdoor unit's stream carries its sound.
        lab.withAudio = true;
        try {
          await new Promise(requestAnimationFrame);
          card._actionButtonEl.click();
          // The card applies the picture ratio from the player's metadata
          // and resize events, which can come after the first frame size.
          const ratioErrorOf = (video) => {
            const box = card._mediaEl.getBoundingClientRect();
            return Math.abs(box.width / box.height - video?.videoWidth / video?.videoHeight);
          };
          const timeout = performance.now() + 7000;
          while ((!offers.length || (card._unitPlayer && !(card._unitPlayer.player.videoWidth
            && ratioErrorOf(card._unitPlayer.player) < 0.02)))
            && performance.now() < timeout) {
            await new Promise(resolve => setTimeout(resolve, 25));
          }
          const {player, client} = card._unitPlayer || {};
          const pc = client?.pc;
          const ratioError = ratioErrorOf(player);
          const picture = [player?.videoWidth, player?.videoHeight];
          const transceivers = pc?.getTransceivers().map(t => [t.receiver.track.kind, t.direction, !!t.sender.track]);
          const listening = {muted: player?.muted, audio: player?.srcObject?.getAudioTracks().length,
            controls: card.shadowRoot.querySelector("c300x-media-controls").config.hasAudio};
          const microphone = card._micStream?.getAudioTracks()[0];
          const talking = {button: !card._micButtonEl.classList.contains("hidden"), live: microphone?.readyState};
          const peersPlaying = lab.peers.size;
          if (player) card._actionButtonEl.click();
          await new Promise(resolve => setTimeout(resolve, 40));
          talking.released = microphone?.readyState === "ended" && !card._micStream
            && card._micButtonEl.classList.contains("hidden");
          return {requests, offers, picture, ratioError, transceivers, listening, talking, peersBefore, peersPlaying,
            peersAfter: lab.peers.size, closed: pc?.signalingState === "closed", removed: !player?.isConnected};
        } finally { card.remove(); lab.withAudio = withAudio; }
      });
      assert.deepEqual(evidence.offers, [["camera.fixed_test", false]], JSON.stringify(evidence));
      assert.ok(evidence.requests.includes("camera/webrtc/get_client_config"));
      assert.ok(evidence.requests.every(command =>
        command.startsWith("camera/webrtc/") || command === "bticino_c300x/debug/status"), JSON.stringify(evidence));
      assert.ok(evidence.picture.every(px => px > 0) && evidence.ratioError < 0.02, JSON.stringify(evidence));
      // It receives picture and sound and, like the station's view, sends the microphone until it stops.
      assert.deepEqual(evidence.transceivers, [["video", "recvonly", false], ["audio", "sendrecv", true]]);
      assert.deepEqual(evidence.talking, {button: true, live: "live", released: true}, JSON.stringify(evidence));
      assert.deepEqual(evidence.listening, {muted: false, audio: 1, controls: true}, JSON.stringify(evidence));
      assert.equal(evidence.peersPlaying, evidence.peersBefore + 1);
      assert.equal(evidence.peersAfter, evidence.peersBefore);
      assert.ok(evidence.closed && evidence.removed);
    }
  } finally { await page.setViewport(viewport); }
}
