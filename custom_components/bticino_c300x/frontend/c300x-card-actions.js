import { handleEquipmentAction, handleUnitAction } from "./c300x-source-view.js?v=82a1dc044d9c4c5f";

export class C300XCardActions {
  constructor(card) {
    this._card = card;
    this._pendingDeviceActions = new Set();
  }

  deviceActionPending(key) {
    return this._pendingDeviceActions.has(key);
  }

  deviceCommand(key, entityId) {
    if (!entityId) return null;
    const card = this._card;
    const attrs = card._actionCameraAttributes?.() || card._cameraEntity?.()?.attributes || {};
    const ring = attrs.call_kind === "ring" || ["ringing", "answered"].includes(attrs.call_state)
      || attrs.media_state?.startsWith("ring_");
    if (key === "door_unlock" && ring) {
      if (attrs.call_kind !== "ring" || attrs.call_attribution !== "caller_frame"
        || !["ringing", "answered"].includes(attrs.call_state)
        || !attrs.call_id || !attrs.call_unit || attrs.door_entity_id !== entityId
        || attrs.call_unit !== card._hass.states[entityId]?.attributes?.unit_id
        || !card._hass.services?.bticino_c300x?.unlock_call) return null;
      return ["bticino_c300x", "unlock_call", {entity_id: entityId, call_id: attrs.call_id, unit: attrs.call_unit}];
    }
    return ["button", "press", { entity_id: entityId }];
  }

  _currentAction(includeMedia = false) {
    const card = this._card;
    const generation = card._resourceGeneration;
    const lifecycle = card._lifecycle;
    const mediaGeneration = card._mediaGeneration;
    return () => !card._disposed && card._resourceGeneration === generation
      && card._lifecycle === lifecycle
      && (!includeMedia || card._mediaGeneration === mediaGeneration);
  }

  async handleDeviceAction(key) {
    const card = this._card;
    if (card._disposed || card._config?.[`show_${key}`] === false) {
      return;
    }
    const entityId = card._deviceActionEntity(key);
    const command = this.deviceCommand(key, entityId);
    if (!command || (card._renderedDeviceCommands &&
      card._renderedDeviceCommands[key] !== JSON.stringify(command))) return;
    if (!entityId || !card._hass?.callService || this.deviceActionPending(key)
      || card._hass.states?.[entityId]?.state === "unavailable") {
      return;
    }
    this._pendingDeviceActions.add(key);
    const isCurrent = this._currentAction();
    card._error = "";
    card._clearNotice();
    card._updateState();
    try {
      await card._hass.callService(...command);
    } catch (err) {
      if (isCurrent()) card._error = err?.message || `${err}`;
    } finally {
      this._pendingDeviceActions.delete(key);
      if (isCurrent()) card._updateState();
    }
  }

  _ringData(action) {
    const card = this._card;
    const data = card._callData();
    if (!data?.call_id || (action === "hang_up" && card._lifecycle.answeredRingKey !==
      `${card._resolvedCameraEntityId()}#${data.call_id}`)) {
      throw new Error(card._label("unavailable"));
    }
    return data;
  }

  ringControl(action) {
    // null is a non-ring control; an empty key disables an unverified ring action.
    if (action !== "answer" && !(action === "hang_up" && this.hasDoorbellRingCallSession())) return null;
    try { return JSON.stringify([action, this._ringData(action)]); }
    catch { return ""; }
  }

  async handlePrimaryAction(renderedRingControl) {
    const card = this._card;
    const lifecycle = card._lifecycle;
    if (card._disposed || lifecycle.hangupInProgress) {
      return;
    }
    if (card._sourceRole && card._sourceRole() !== "media") {
      if (card._sourceRole() === "equipment") return handleEquipmentAction(card);
      if (card._sourceRole() === "unit") {
        return handleUnitAction(card);
      }
      if (card._sourceRole() === "independent" && !card._actionButtonEl.disabled) {
        card.dispatchEvent(new CustomEvent("hass-more-info", {
          detail: {entityId: card._resolvedCameraEntityId()}, bubbles: true, composed: true,
        }));
      }
      return;
    }
    if (card._renderedSourceAction != null) return;
    if (!card._isHomeCallMode()) {
      if (card._lifecycle.activeHomeCallSession) {
        return;
      }
      const view = card._doorstationView();
      const action = view.action;
      if (card._handoff && (!card._currentHandoff() || !["answer", "hang_up"].includes(action))) return;
      if (renderedRingControl !== undefined &&
        (renderedRingControl === "" || this.ringControl(action) !== renderedRingControl)) return;
      if (view.actionDisabled || action === "external_call") {
        return;
      }
      if (action === "hang_up") {
        await this.hangupDoorstation();
        return;
      }
      // A pending microphone prompt must not prevent the user from hanging up.
      // Keep repeated answer/start actions coalesced after handling cancellation.
      if (lifecycle.answeringDoorbell) {
        return;
      }
      if (action === "answer") {
        const isCurrent = this._currentAction(true);
        const sameCard = this._currentAction();
        lifecycle.answeringDoorbell = true;
        try {
          const answered = await this.answerDoorbellCall();
          if (!isCurrent()) return;
          const current = this._ringData("answer");
          if (answered.call_id !== current.call_id || answered.device_id !== current.device_id) return;
          lifecycle.doorbellAnswered = true;
          card._rememberAnsweredRing?.();
          if (lifecycle.previewStarting && !lifecycle.ringPreviewActive) card._retireDoorbellPreview();
          if (lifecycle.ringPreviewActive && card._webrtc.pc) {
            await card._startAnsweredDoorbellStream();
          } else {
            const started = await card._startTalkback();
            // The call is answered on the device even when the stream does
            // not start. A failed start reports its error and closes the
            // peer, which resets the peer state and ends the media
            // generation; keep the call answered so the user can still hang
            // up. A hang-up in the meantime is not such a failure.
            const startFailed = started === false && sameCard()
              && !lifecycle.hangupInProgress && (isCurrent() || !!card._error);
            if (startFailed) {
              lifecycle.doorbellAnswered = true;
              if (!isCurrent()) card._updateState();
            }
          }
        } catch (err) {
          if (isCurrent()) card._error = err?.message || `${err}`;
        } finally {
          if (isCurrent()) {
            lifecycle.answeringDoorbell = false;
            card._updateState();
          }
        }
        return;
      }
      await card._startTalkback();
      return;
    }
    if (card._isConfiguredCallActive() || card._lifecycle.startingCall) {
      await this.hangup();
      return;
    }
    await this.startHomeCallAudio();
  }

  async handleHomeCallAction() {
    const card = this._card;
    if (card._disposed || !card._isAutoMode() || card._lifecycle.hangupInProgress) {
      return;
    }
    if (
      card._isConfiguredCallActive()
      || card._lifecycle.activeHomeCallSession
      || card._lifecycle.startingCall
    ) {
      await this.hangupHomeCall();
      return;
    }
    await this.startHomeCallAudio();
  }

  async startHomeCallAudio() {
    const card = this._card;
    const lifecycle = card._lifecycle;
    const isCurrent = this._currentAction(true);
    if (card._disposed || card._webrtc.running || card._talkbackStarting
      || card._transitionWebrtc || lifecycle.answeringDoorbell
      || lifecycle.hangupInProgress || lifecycle.startingCall) {
      return;
    }
    card._lifecycle.startingCall = true;
    card._lifecycle.activeHomeCallSession = true;
    card._error = "";
    card._clearNotice();

    try {
      await card._startTalkback({ homeCall: true });
    } finally {
      if (isCurrent()) {
        lifecycle.startingCall = false;
        card._updateState();
      }
    }
  }

  async _withHangupGuard(run) {
    const card = this._card;
    const lifecycle = card._lifecycle;
    if (card._disposed || lifecycle.hangupInProgress) {
      return;
    }
    card._cancelPendingMediaStart?.();
    const isCurrent = this._currentAction(true);
    lifecycle.hangupInProgress = true;
    lifecycle.startingCall = false;
    let ok = true;
    try {
      ok = await run(isCurrent);
    } finally {
      if (isCurrent()) {
        lifecycle.hangupInProgress = false;
        card._closePeer(ok);
      }
    }
  }

  async hangup() {
    const card = this._card;
    const homeCallMode = card._lifecycle.activeHomeCallSession || card._isHomeCallMode();
    await this._withHangupGuard(async (isCurrent) => {
      try {
        await (homeCallMode ? this.stopHomeCall() : this.stopDoorbellVideo());
        return true;
      } catch (err) {
        console.error("C300X hangup failed", err);
        if (isCurrent()) card._error = err?.message || `${err}`;
        return false;
      }
    });
  }

  async hangupDoorstation() {
    const card = this._card;
    const hadDoorbellRingCallSession = this.hasDoorbellRingCallSession();
    const handoff = card._handoff;
    // Asked to hang up: no new connection for this call, even if this fails.
    if (hadDoorbellRingCallSession) card._lifecycle.answeredRingHangup = true;
    await this._withHangupGuard(async (isCurrent) => {
      // The call-scoped service owns ring teardown, including HA media.
      // A station-wide stop afterwards could close a replacement session.
      if (hadDoorbellRingCallSession) return this.hangupDoorbellCall({ closePeer: false });
      try {
        if (!handoff) await this.stopDoorbellVideo();
        return true;
      } catch (err) {
        console.error("C300X doorbell video stop failed", err);
        if (isCurrent()) card._error = err?.message || `${err}`;
        return false;
      }
    });
  }

  hasDoorbellRingCallSession() {
    const card = this._card;
    return card._lifecycle.doorbellAnswered || !!card._answeredRingHere?.();
  }

  async stopHomeCall() {
    const card = this._card;
    if (!card._hass) {
      return;
    }
    await card._hass.callService("bticino_c300x", "stop_home_call", card._serviceData());
  }

  async hangupHomeCall() {
    const card = this._card;
    await this._withHangupGuard(async (isCurrent) => {
      try {
        await this.stopHomeCall();
        return true;
      } catch (err) {
        console.error("C300X home-call hangup failed", err);
        if (isCurrent()) card._error = err?.message || `${err}`;
        return false;
      }
    });
  }

  // The Stop doorbell video button, or null when it is disabled or missing.
  _stopTarget() {
    try {
      return this._card._stopVideoData();
    } catch (_error) {
      return null;
    }
  }

  async stopDoorbellVideo() {
    const card = this._card;
    const hass = card._hass;
    if (!hass) {
      return;
    }
    const stop = this._stopTarget();
    if (stop) {
      await hass.callService("button", "press", stop);
      return;
    }
    // Without the button an on-demand view, a call of its own, ends by its call.
    // A ring is never hung up here: closing its preview leaves it ringing.
    const data = card._callData();
    if (!data?.call_id || card._cameraEntity?.()?.attributes?.call_state !== "viewing") {
      return;
    }
    try {
      await hass.callService("bticino_c300x", "hangup_call", data);
    } catch (err) {
      if (err?.translation_key !== "call_not_current") throw err;
    }
  }

  async answerDoorbellCall() {
    const card = this._card;
    const data = this._ringData("answer");
    await card._hass.callService("bticino_c300x", "answer_call", data);
    return data;
  }

  async hangupDoorbellCall({ closePeer = true } = {}) {
    const card = this._card;
    const isCurrent = this._currentAction(true);
    const hass = card._hass;
    if (!hass) {
      return false;
    }
    let ok = true;
    try {
      await hass.callService("bticino_c300x", "hangup_call", this._ringData("hang_up"));
    } catch (err) {
      // The station target leaves the check to the call id: the call ended.
      if (err?.translation_key === "call_not_current") return ok;
      console.error("C300X ring-call hangup failed", err);
      if (isCurrent()) card._error = err?.message || `${err}`;
      ok = false;
    } finally {
      if (closePeer && isCurrent()) {
        card._closePeer(ok);
      }
    }
    return ok;
  }
}
