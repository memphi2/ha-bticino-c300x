import { renderDiagnostics } from "./c300x-diagnostics.js?v=3ca5d9804039d01c";
import {
  C300X_TRANSLATIONS,
  c300xLocalize,
  c300xModelLabel,
} from "./c300x-translations.js?v=3ca5d9804039d01c";
import {
  C300X_CAMERA_KEY,
  C300X_CARD_TAG,
  C300X_CARD_TYPE,
  C300X_DEFAULT_CONFIG,
  C300X_MEDIA_READINESS_KEY,
  C300X_UNIT_CARD_TYPES,
  c300xDeviceActionEntity,
  c300xCameraRole,
  c300xDeviceModel,
  c300xDocumentationUrlOfPage,
  c300xEntryId,
  c300xRegistryEntityMatches,
  c300xRelatedEntity,
  c300xResolveEntity,
  c300xStationDeviceId,
} from "./c300x-entity-resolver.js?v=3ca5d9804039d01c";
import {
  C300X_CARD_EDITOR_TAG,
  c300xDoorbellCardStubConfig,
} from "./c300x-card-editor.js?v=3ca5d9804039d01c";
import { C300XCardActions } from "./c300x-card-actions.js?v=3ca5d9804039d01c";
import {
  C300XCardLifecycleState,
  c300xAnsweredRingKey,
} from "./c300x-card-lifecycle.js?v=3ca5d9804039d01c";
import { c300xRingLifecycleActive } from "./c300x-ring-preview-state.js?v=3ca5d9804039d01c";
import { C300X_DOORBELL_CARD_TEMPLATE } from "./c300x-card-template.js?v=3ca5d9804039d01c";
import {
  C300X_NOTICE_TIMEOUT_MS,
  c300xCardViewModel,
  c300xIsHomeCallActive,
  c300xMediaEntityAvailable,
  c300xMediaReadinessHasRepair,
  c300xMediaReadinessLabelKey,
  c300xMediaState,
} from "./c300x-state-model.js?v=3ca5d9804039d01c";
import { C300XRingbackTone } from "./c300x-ringback-tone.js?v=3ca5d9804039d01c";
import { C300XWebrtcClient } from "./c300x-webrtc-client.js?v=3ca5d9804039d01c";
import { C300XStreamSnapshots } from "./c300x-stream-snapshots.js?v=3ca5d9804039d01c";
import { C300XCardMedia } from "./c300x-card-media.js?v=3ca5d9804039d01c";
import { c300xFollowPictureSize } from "./c300x-picture-frame.js?v=3ca5d9804039d01c";
import { mediaLocalize, mediaStamp } from "./c300x-media-translations.js?v=3ca5d9804039d01c";

import { handleEquipmentAction, sourceView, renderSource } from "./c300x-source-view.js?v=3ca5d9804039d01c";
import { syncIntercomExpiry } from "./c300x-intercom.js?v=3ca5d9804039d01c";
import { stopUnitPlayer, syncUnitPlayer } from "./c300x-unit-player.js?v=3ca5d9804039d01c";
import {
  callUnitAudioOnly, fixedPinIdentity, joinedAfterStart, joinsRunningView, stationMediaId, unitRoute,
} from "./c300x-unit-route.js?v=3ca5d9804039d01c";
import { CameraObservations } from "./c300x-camera-observations.js?v=3ca5d9804039d01c";
import { equipmentRoute } from "./c300x-equipment.js?v=3ca5d9804039d01c";
import { C300XHassChanges } from "./c300x-hass-changes.js?v=3ca5d9804039d01c";
import { C300XQuickReplies } from "./c300x-quick-replies.js?v=3ca5d9804039d01c";
import { C300XEventHistory } from "./c300x-event-history.js?v=3ca5d9804039d01c";
import { c300xSubscribeStateChanged } from "./c300x-state-events.js?v=3ca5d9804039d01c";

// Dashboard edits may resend an unchanged card with newly allocated grid or
// visibility options. Only an actual change should dispose its manual viewer.
function sameConfig(a, b) {
  if (a === b) return true;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) !== Array.isArray(b)) return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every(k => Object.hasOwn(b,k) && sameConfig(a[k],b[k]));
}
const C300X_RING_ANSWER_LAUNCH_PARAM = "c300x_ring_answer";
const C300X_RING_ANSWER_LAUNCH_CLAIMS_KEY = "__c300xRingAnswerLaunchClaims";
const C300X_ANSWERED_RING_OWNERS_KEY = "__c300xAnsweredRingOwners";
const C300X_ANSWERED_RING_STORAGE_PREFIX = "c300x_answered_ring:";

function c300xRingAnswerLaunchClaims() {
  const existing = globalThis[C300X_RING_ANSWER_LAUNCH_CLAIMS_KEY];
  if (existing instanceof Set) {
    return existing;
  }
  const claims = new Set();
  globalThis[C300X_RING_ANSWER_LAUNCH_CLAIMS_KEY] = claims;
  return claims;
}

// One card per page carries the call this browser answered; a reload finds it
// again in sessionStorage, keyed to the ring.
function c300xAnsweredRingOwners() {
  const existing = globalThis[C300X_ANSWERED_RING_OWNERS_KEY];
  if (existing instanceof Map) {
    return existing;
  }
  const owners = new Map();
  globalThis[C300X_ANSWERED_RING_OWNERS_KEY] = owners;
  return owners;
}

function c300xClaimAnsweredRing(entityId, card, force = false) {
  const owners = c300xAnsweredRingOwners();
  const owner = owners.get(entityId);
  if (!force && owner && owner !== card && !owner._disposed && owner.isConnected !== false) {
    return false;
  }
  owners.set(entityId, card);
  return true;
}

function c300xAnsweredRingStorage(run) {
  try {
    return globalThis.sessionStorage ? run(globalThis.sessionStorage) : null;
  } catch (_err) {
    return null;
  }
}

function c300xStoredAnsweredRing(entityId) {
  return c300xAnsweredRingStorage((storage) =>
    storage.getItem(C300X_ANSWERED_RING_STORAGE_PREFIX + entityId)) || "";
}

function c300xStoreAnsweredRing(entityId, key) {
  if (c300xStoredAnsweredRing(entityId) === key) return;
  c300xAnsweredRingStorage((storage) =>
    storage.setItem(C300X_ANSWERED_RING_STORAGE_PREFIX + entityId, key));
}

function c300xForgetStoredAnsweredRing(entityId) {
  c300xAnsweredRingOwners().delete(entityId);
  c300xAnsweredRingStorage((storage) =>
    storage.removeItem(C300X_ANSWERED_RING_STORAGE_PREFIX + entityId));
}

class C300XDoorbellCallCard extends HTMLElement {
  static getStubConfig(hass, entityId) {
    return c300xDoorbellCardStubConfig(hass, entityId);
  }

  static getConfigElement() {
    return document.createElement(C300X_CARD_EDITOR_TAG);
  }

  static getEntitySuggestion(hass, entityId) {
    if (entityId && [C300X_CAMERA_KEY, "unit_camera"].some(key =>
      c300xRegistryEntityMatches(entityId, hass?.entities?.[entityId], "camera", key))) {
      return [
        {
          label: c300xLocalize(hass, "doorstation_card"),
          config: {
            type: C300X_CARD_TYPE,
            ...C300XDoorbellCallCard.getStubConfig(hass, entityId),
          },
        },
      ];
    }

    return null;
  }

  getGridOptions() {
    // The event list opens below the footer: the card takes the height it needs.
    if (this._config?.card_type === "diagnostics" || this._eventHistoryShown()) return { columns: 12, min_columns: 6, rows: "auto" };
    if (this._isHomeCallMode() || ["actuator","intercom"].includes(this._config?.card_type)) {
      return {
        rows: 2,
        columns: 6,
        min_rows: 2,
        max_rows: 2,
        min_columns: 3,
      };
    }
    return {
      columns: 12,
      min_rows: 6,
      max_rows: 10,
      min_columns: 6,
    };
  }

  setConfig(config, handoff = null, force = false) {
    const next = {...C300X_DEFAULT_CONFIG, ...config};
    if (!force && !handoff && !this._disposed && this._handoff
      && sameConfig(next, this._handoff.original)) return;
    if (!force && !handoff && !this._handoff && !this._disposed && this._config && !this._lifecycle?.hangupInProgress
      && sameConfig(next,this._config)) return;
    if (!handoff && this._handoff?.original !== config && (!this._config
      || ["card_type","entry_id","entity","device_id"].some(k => this._config[k] !== next[k]))) {
      this._equipmentIdentity = ""; this._equipmentRegistry = null; this._equipmentPending = null;
    }
    if (!handoff && this._handoff?.original !== config) this._observations = new CameraObservations();
    this._disposeResources();
    const samePin = this._config?.entity === config.entity && this._config?.entry_id === config.entry_id
      && this._config?.unit_id === config.unit_id;
    this._fixedPin = this._handoff?.original === config ? this._handoff.fixedPin : samePin ? this._fixedPin : "";
    this._handoff = handoff;
    this._disposed = !this._visible();
    this._config = {
      ...C300X_DEFAULT_CONFIG,
      ...config,
    };
    this._lastRole = this._sourceRole();
    this._micStream = null;
    // Muting belongs to the card, not to the current WebRTC connection.
    this._micMuted = false;
    this._playbackVolume = 1;
    this._playbackMuted = false;
    this._lifecycle = new C300XCardLifecycleState();
    this._actions = new C300XCardActions(this);
    this._webrtc = this._createWebrtcClient();
    this._transitionWebrtc = null;
    this._stateSubscriptionConnection = null;
    this._stateSubscriptionEntityId = "";
    this._stateSubscriptionIds = "";
    this._unsubscribeStateEvents = null;
    this._updateFrame = null;
    this._lastRenderSignature = null;
    this._sourcePicture = null;
    this._pinCameraId = "";
    this._ringAnswerLaunchClaimKey = "";
    this._ringAnswerLaunchPending = false;
    this._ringAnswerLaunchStarting = false;
    this._error = "";
    this._notice = "";
    this._noticeTimer = null;
    this._ringbackTone = new C300XRingbackTone({
      getEnabled: () => this._config?.ringback_tone !== false,
      getVolume: () => this._config?.ringback_volume,
    });
    this._ensureRendered();
    const diagnostics = this._config.card_type === "diagnostics";
    this.shadowRoot.querySelector("dialog").hidden = diagnostics;
    const panel = this.shadowRoot.querySelector(".session-panel");
    if (panel) panel.hidden = !diagnostics;
    if (diagnostics) return this._scheduleUpdate();
    this._pictureFrame?.sync();
    this._snapshots = new C300XStreamSnapshots({
      getHass: () => this._hass,
      onRefused: () => this._cardMedia?.controls?.deactivate?.(),
      showPreview: (url, capturedAt) => {
        const changed = this._snapshotUrl !== url || this._snapshotCapturedAt !== capturedAt;
        this._snapshotUrl = url;
        this._snapshotCapturedAt = capturedAt;
        if (this._snapshotEl) {
          if (url) this._snapshotEl.src = url;
          else this._snapshotEl.removeAttribute("src");
        }
        if (changed) this._scheduleUpdate();
      },
    });
    if (this._hass) {
      this._syncCameraEntityFromHass();
      this._ensureStateSubscription();
      this._ensureLocationChangeListener();
      this._scheduleUpdate();
    }
  }

  _createWebrtcClient({ onClosed, onTrack } = {}) {
    return new C300XWebrtcClient({
      getHass: () => this._hass,
      getEntityId: () => this._resolvedCameraEntityId(),
      isHomeCallMode: () => this._lifecycle.activeHomeCallSession || this._isHomeCallMode(),
      onClosed: onClosed || ((reason) => this._handleWebrtcClosed(reason)),
      onTrack: onTrack || (() => this._scheduleUpdate()),
      getPlayback: () => ({ volume: this._playbackVolume, muted: this._playbackMuted }),
      onPlaybackBlocked: () => this._scheduleUpdate(),
    });
  }

  set hass(hass) {
    const previous = this._hass;
    this._hass = hass;
    if (this._disposed) return;
    if (this._config?.card_type === "diagnostics") return this._scheduleUpdate();
    // Everything below is derived from what the card reads of `hass` and from
    // the card's own state, which schedules its own updates.
    if (!this._hassChanges().relevant(previous, hass, () => [this._config, this._handoff?.original])) return;
    syncUnitPlayer(this);
    // The start joined a fixed view: no microphone, no mute button.
    if (this._hasMicrophoneTrack() && joinedAfterStart(this)) this._releaseMicrophone();
    this._restoreEndedHandoff();
    const role = this._sourceRole();
    if (this._lastRole === "media" && role !== "media" && this._config) {
      this.setConfig(this._config, null, true);
    }
    this._lastRole = role;
    this._syncCameraEntityFromHass();
    this._ensureStateSubscription();
    this._ensureLocationChangeListener();
    this._ensureRendered();
    this._pictureFrame?.sync();
    this._cardMedia?.configure();
    this._scheduleUpdate();
  }

  _hassChanges() {
    return (this._hassChangeFilter ||= new C300XHassChanges());
  }

  static get observedAttributes() { return ["hidden"]; }

  attributeChangedCallback() {
    this._visibilityChanged?.();
  }

  _visible() {
    return this.isConnected !== false && !this.hidden && !document.hidden
      && this.checkVisibility?.({visibilityProperty: true}) !== false;
  }

  _syncVisibility() {
    if (!this._visible()) {
      if (!this._disposed && this._config) this._detached();
    } else if (this._disposed) {
      this._activate();
    }
  }

  connectedCallback() {
    this._visibilityChanged ||= () => this._syncVisibility();
    document.addEventListener?.("visibilitychange", this._visibilityChanged);
    // Lovelace can hide a conditional ancestor without detaching its cards.
    if (typeof ResizeObserver === "function") {
      this._visibilityObserver ||= new ResizeObserver(this._visibilityChanged);
      this._visibilityObserver.observe(this);
    }
    this._detachGeneration = (this._detachGeneration || 0) + 1;
    if (!this._visible()) return this._syncVisibility();
    this._activate();
  }

  _activate() {
    this._hassChanges().reset();
    // A window left open by a detach is no longer modal; the call goes on in the card.
    if (!this._disposed) this._cardMedia?.reattached();
    this._disposed = false;
    this._lastRenderSignature = null;
    if (this._config?.card_type === "diagnostics") return this._scheduleUpdate();
    this._ensureLocationChangeListener();
    if (this._config && this._hass) {
      this._syncCameraEntityFromHass();
      this._ensureStateSubscription();
      this._scheduleUpdate();
    }
  }

  disconnectedCallback() {
    // A dashboard that rebuilds its columns (window resized, full screen)
    // detaches the card and attaches it again in the same step. Ending the
    // call is decided only after that step. A move in one DOM call reports
    // the removal when the card is already attached again.
    if (this.isConnected === true) return;
    this._visibilityObserver?.disconnect();
    document.removeEventListener?.("visibilitychange", this._visibilityChanged);
    if (this.isConnected === false && typeof queueMicrotask === "function") {
      const generation = (this._detachGeneration = (this._detachGeneration || 0) + 1);
      queueMicrotask(() => {
        if (generation === this._detachGeneration && !this.isConnected) this._detached();
      });
      return;
    }
    this._detached();
  }

  _detached() {
    this._disposeResources();
    if (!this._lifecycle) return;
    // The same element can be attached again while the ring is still pending
    // (another view and back, edit mode). "Preview already started" belongs
    // to the peer that was just closed; an explicit stop by the user is kept
    // in ringPreviewSuppressed and still prevents a restart.
    this._lifecycle.ringPreviewStarted = false;
    // A ring end is not seen while detached; the next state must match the
    // answered ring exactly. A reattached card may connect once more.
    this._lifecycle.answeredRingWatched = false;
    this._lifecycle.answeredRingReconnected = false;
  }

  _disposeResources() {
    this._disposed = true;
    this._hassChanges().reset();
    stopUnitPlayer(this, {resetPreview: true});
    this._snapshots?.dispose();
    this._cardMedia?.deactivate();
    this._eventHistory?.reset();
    this._resourceGeneration = (this._resourceGeneration || 0) + 1;
    this._cancelScheduledUpdate();
    this._clearStateSubscription();
    this._clearLocationChangeListener();
    this._releaseRingAnswerLaunchClaim();
    this._clearNoticeTimer();
    syncIntercomExpiry(this);
    window.clearTimeout(this._intercomErrorTimer);
    this._intercomError = null;
    this._ringbackTone?.dispose();
    this._closePeer(false, { updateState: false });
    const owners = c300xAnsweredRingOwners();
    for (const [entityId, owner] of owners) {
      if (owner === this) owners.delete(entityId);
    }
  }

  getCardSize() {
    if (["actuator","intercom"].includes(this._config?.card_type)) return 2;
    // The folded event list adds one row.
    if (this._eventHistoryShown()) return this._isHomeCallMode() ? 3 : 8;
    return this._isHomeCallMode() ? 2 : 7;
  }

  _eventHistoryShown() {
    return this._config?.show_event_history === true
      && (this._hass ? this._sourceRole() === "media" : [undefined, "station"].includes(this._config.card_type));
  }

  _ensureRendered() {
    if (!this._config || this.shadowRoot) {
      return;
    }

    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = C300X_DOORBELL_CARD_TEMPLATE;

    this._videoEl = root.querySelector("video");
    this._transitionVideoEl = root.querySelector(".transition-video");
    this._audioEl = root.querySelector("audio");
    this._mediaEl = root.querySelector(".media");
    this._emptyEl = root.querySelector(".empty");
    this._snapshotEl = root.querySelector(".snapshot-preview");
    // The still gives way to the stream with its first picture, not before.
    for (const type of ["loadeddata", "playing", "resize", "emptied"]) {
      this._videoEl.addEventListener(type, () => this._scheduleUpdate());
    }
    this._snapshotEl.addEventListener("load", () => {
      const { naturalWidth, naturalHeight } = this._snapshotEl;
      if (naturalHeight && naturalWidth) this.style.setProperty("--snapshot-ratio", String(naturalWidth / naturalHeight));
    });
    this._bodyEl = root.querySelector(".body");
    this._quickReplies = new C300XQuickReplies(this, root.querySelector(".quick-replies"));
    this._eventHistory = new C300XEventHistory(this, root.querySelector(".event-history"));
    this._actionButtonEl = root.querySelector(".row-action");
    this._detailsEl = root.querySelector(".details-action");
    this._detailsEl?.addEventListener("click", () => handleEquipmentAction(this, true));
    this._actionIconEl = root.querySelector(".action-icon");
    this._homeActionButtonEl = root.querySelector(".home-action");
    this._homeActionIconEl = root.querySelector(".home-action-icon");
    this._micButtonEl = root.querySelector(".mic-action");
    this._micIconEl = root.querySelector(".mic-icon");
    this._doorButtonEl = root.querySelector(".door-action");
    this._lightButtonEl = root.querySelector(".light-action");
    this._assignedActuator = root.querySelector(".assigned-actuator");
    this._assignedActuator?.addEventListener("click", event => {
      event.stopPropagation();
      return this._actions.handleDeviceAction("actuator");
    });
    this._deviceActionsEl = root.querySelector(".device-actions");
    this._titleEl = root.querySelector(".title");
    this._secondaryEl = root.querySelector(".secondary");
    this._readinessEl = root.querySelector(".readiness");
    this._readinessIconEl = root.querySelector(".readiness-icon");
    this._readinessTextEl = root.querySelector(".readiness-text");

    this._actionButtonEl.addEventListener("click", () => this._actions.handlePrimaryAction(this._renderedRingControl));
    this._homeActionButtonEl.addEventListener("click", () => this._actions.handleHomeCallAction());
    this._doorButtonEl.addEventListener("click", (event) => {
      event.stopPropagation();
      return this._actions.handleDeviceAction("door_unlock");
    });
    this._lightButtonEl.addEventListener("click", (event) => {
      event.stopPropagation();
      return this._actions.handleDeviceAction("stair_light");
    });
    this._readinessEl.addEventListener("click", () => {
      if (c300xMediaReadinessHasRepair(this._mediaReadinessEntity())) {
        this._openRepairs();
      }
    });
    this._readinessEl.addEventListener("keydown", (event) => {
      if ((event.key === "Enter" || event.key === " ")
        && c300xMediaReadinessHasRepair(this._mediaReadinessEntity())) {
        event.preventDefault();
        this._openRepairs();
      }
    });
    this._micButtonEl.addEventListener("click", (event) => {
      event.stopPropagation();
      this._toggleMicMuted();
    });
    // Any tap in the card is the gesture a sound refused at autoplay needs.
    root.addEventListener("click", () => this._resumeBlockedPlayback(), true);
    this._cardMedia = new C300XCardMedia(this);
    this._pictureFrame = c300xFollowPictureSize(this, this._videoEl, () => this._resolvedCameraEntityId());
    this._updateState();
  }

  _renderSignature() {
    const entity = this._cameraEntity();
    const attributes = entity?.attributes || {};
    const readiness = this._mediaReadinessEntity();
    const readinessAttributes = readiness?.attributes || {};
    return JSON.stringify({
      cameraEntityId: this._resolvedCameraEntityId(),
      source: this._sourceRole() === "media" ? null : sourceView(this),
      cameraState: entity?.state || "",
      ringKey: c300xAnsweredRingKey(this._resolvedCameraEntityId(), entity),
      deviceActions: ["door_unlock", "stair_light", "actuator"].map((key) => {
        const id = this._deviceActionEntity(key);
        const state = this._hass?.states?.[id];
        return [this._actions.deviceCommand(key, id), state?.state, state?.attributes?.friendly_name, state?.attributes?.lock_name, this._actions.deviceActionPending(key),
          this._config?.[`show_${key}`] !== false,
          key === "stair_light" && state?.attributes?.stair_light_on === true];
      }),
      language: this._hass?.language || this._hass?.locale?.language || "en",
      error: this._error || "",
      externalMediaActive: attributes.external_media_active === true,
      externalOwner: attributes.external_owner || "",
      friendlyName: attributes.friendly_name || "",
      call: [attributes.call_id || "", attributes.call_state || "", attributes.call_unit_name || ""],
      stationAudioLabel: this._sourceRole() === "media" && this._stationAudioLabel(),
      hasMicrophone: this._hasMicrophoneTrack(),
      hasRemoteStream: !!this._webrtc?.remoteStream,
      hasRemoteAudio: !!this._webrtc?.remoteStream?.getAudioTracks?.().length,
      hasRemoteVideo: !!this._webrtc?.remoteStream?.getVideoTracks?.().length,
      livePicture: this._livePictureShown(),
      soundBlocked: this._soundBlocked(),
      lifecycle: {
        activeHomeCallSession: this._lifecycle.activeHomeCallSession,
        answeredRingKey: this._lifecycle.answeredRingKey,
        answeringDoorbell: this._lifecycle.answeringDoorbell,
        doorbellAnswered: this._lifecycle.doorbellAnswered,
        hangupInProgress: this._lifecycle.hangupInProgress,
        lastMediaState: this._lifecycle.lastMediaState,
        passiveAnsweredPreviewStarted: this._lifecycle.passiveAnsweredPreviewStarted,
        previewStarting: this._lifecycle.previewStarting,
        ringPreviewActive: this._lifecycle.ringPreviewActive,
        ringPreviewStarted: this._lifecycle.ringPreviewStarted,
        ringPreviewSuppressed: this._lifecycle.ringPreviewSuppressed,
        startingCall: this._lifecycle.startingCall,
      },
      mediaPrimaryAction: attributes.media_primary_action || "",
      mediaState: attributes.media_state || "",
      pictureSession: this._cardMedia?.pictureSession(entity),
      micMuted: this._micMuted,
      mode: this._config?.mode || "",
      name: this._config?.name || "",
      notice: this._notice || "",
      quickReplies: [this._config?.quick_replies, !!this._hass?.services?.bticino_c300x?.reply_to_call,
        attributes.quick_reply_supported === true],
      readinessFailedChecks: readinessAttributes.failed_checks || [],
      readinessForwardingHomeassistant: readinessAttributes.forwarding_homeassistant,
      readinessWarnings: readinessAttributes.warnings || [],
      readinessState: readiness?.state || "",
      ringAnswerLaunchMarker: this._ringAnswerLaunchMarker(),
      ringbackTone: this._config?.ringback_tone !== false,
      ringbackVolume: this._config?.ringback_volume,
      showMediaReadiness: this._config?.show_media_readiness !== false,
      transitionActive: !!this._transitionWebrtc,
      transitionHasRemoteStream: !!this._transitionWebrtc?.remoteStream,
      transitionRunning: !!this._transitionWebrtc?.running,
      videoOwner: attributes.video_owner || "",
      streamSnapshots: attributes.stream_snapshots,
      snapshotEntryId: this._entryId(),
      snapshotLatest: attributes.snapshot_latest,
      snapshotRetention: attributes.snapshot_retention_days,
      snapshotCapturedAt: attributes.snapshot_captured_at,
      snapshotUrl: this._snapshotUrl,
      mediaHistory: this._config?.show_media_history !== false,
      eventHistory: this._eventHistory?.key() || "",
      archiveBrowsing: this._cardMedia?.browsing,
      webrtcRunning: !!this._webrtc?.running,
    });
  }

  _scheduleUpdate() {
    if (this._disposed) {
      return;
    }
    if (this._updateFrame !== null && this._updateFrame !== undefined) {
      return;
    }

    const runUpdate = () => {
      this._updateFrame = null;
      if (this._config?.card_type === "diagnostics") {
        renderDiagnostics(this.shadowRoot.querySelector(".session-panel"), this._hass, this._config);
        return;
      }
      const signature = this._renderSignature();
      if (signature === this._lastRenderSignature) {
        return;
      }
      this._lastRenderSignature = signature;
      this._updateState();
    };
    const requestFrame = globalThis.requestAnimationFrame;
    if (typeof requestFrame === "function") {
      this._updateFrame = requestFrame.call(globalThis, runUpdate);
      return;
    }
    this._updateFrame = -1;
    runUpdate();
  }

  _ensureLocationChangeListener() {
    // Listeners and subscriptions run only while the card is attached;
    // connectedCallback starts them, so a detached card never revives them.
    if (this._disposed || this.isConnected === false || this._locationChangeHandler || typeof globalThis.addEventListener !== "function") {
      return;
    }
    this._locationChangeHandler = () => this._scheduleUpdate();
    globalThis.addEventListener("location-changed", this._locationChangeHandler);
    globalThis.addEventListener("popstate", this._locationChangeHandler);
    globalThis.addEventListener("hashchange", this._locationChangeHandler);
  }

  _clearLocationChangeListener() {
    if (!this._locationChangeHandler || typeof globalThis.removeEventListener !== "function") {
      this._locationChangeHandler = null;
      return;
    }
    globalThis.removeEventListener("location-changed", this._locationChangeHandler);
    globalThis.removeEventListener("popstate", this._locationChangeHandler);
    globalThis.removeEventListener("hashchange", this._locationChangeHandler);
    this._locationChangeHandler = null;
  }

  _cancelScheduledUpdate() {
    if (this._updateFrame === null || this._updateFrame === undefined) {
      return;
    }
    const cancelFrame = globalThis.cancelAnimationFrame;
    if (typeof cancelFrame === "function" && this._updateFrame !== -1) {
      cancelFrame.call(globalThis, this._updateFrame);
    }
    this._updateFrame = null;
  }

  _updateState() {
    if (this._disposed || !this.shadowRoot || !this._config) {
      return;
    }
    if (!this._visible()) return this._syncVisibility();
    if (this._restoreEndedHandoff()) return;
    this._eventHistory?.render();

    if (this._sourceRole() !== "media") {
      this._renderedRingControl = null;
      const view = sourceView(this);
      syncIntercomExpiry(this, view.intercomDeadline);
      renderSource(this, view);
      return;
    }
    this._renderedSourceAction = null;
    this._actionButtonEl.hidden = false;
    const homeCallMode = this._isHomeCallMode();
    if (this._detailsEl) this._detailsEl.hidden = this._detailsEl.disabled = true;
    const autoMode = this._isAutoMode();
    this._cardMedia?.configure();
    const entity = this._cameraEntity();
    const mediaState = c300xMediaState(entity);
    this._cancelEndedRingStart(entity);
    const mediaUpdate = this._lifecycle.evaluateMediaState(mediaState);
    this._syncRingAnswerLaunchRequest(entity, mediaUpdate.ringLifecycleActive);
    if (!mediaUpdate.ringLifecycleActive) {
      if (
        mediaUpdate.shouldCloseLocalRingPeer
        && (this._webrtc.running || !!this._webrtc.remoteStream || this._transitionWebrtc)
      ) {
        this._closePeer(true);
        return;
      }
    }
    this._lifecycle.commitMediaState(mediaState);
    const audioLabel = this._stationAudioLabel();
    const audioOnly = !!audioLabel;
    this._syncStationPlayback(audioOnly);
    const answeredHere = this._answeredRingHere(entity);
    const name = this._displayName(entity);
    const hasLocalMedia = this._webrtc.running || !!this._webrtc.remoteStream;
    const homeSessionActive = this._lifecycle.homeSessionActive(hasLocalMedia);
    const doorstationActive = this._lifecycle.doorstationActive({
      homeCallMode,
      hasLocalMedia,
    });
    const view = c300xCardViewModel({
      cameraEntity: entity,
      homeCallMode,
      active: doorstationActive,
      startingCall: this._lifecycle.startingCall,
      doorbellAnswered: this._lifecycle.doorbellAnswered || answeredHere,
      previewStarting: this._lifecycle.previewStarting,
      ringPreviewActive: this._lifecycle.ringPreviewActive,
    });
    const homeView = c300xCardViewModel({
      cameraEntity: entity,
      homeCallMode: true,
      active: homeSessionActive,
      startingCall: this._lifecycle.startingCall && (homeCallMode || this._lifecycle.activeHomeCallSession),
      doorbellAnswered: false,
      previewStarting: false,
      ringPreviewActive: false,
    });
    const actionLabel = this._label(view.actionLabelKey);

    // The calling outdoor unit's name while a doorbell call rings or is answered.
    const unitName = !homeCallMode && /^(ringing|answered)$/.test(entity?.attributes?.call_state || "")
      ? entity.attributes.call_unit_name : "";
    this._titleEl.textContent = unitName ? `${name} · ${unitName}` : name;
    // The ring or view of an outdoor unit without a camera: sound only, this text in place of a picture.
    this._emptyEl.textContent = audioOnly ? mediaLocalize(this._hass, audioLabel)
      : this._label(homeCallMode ? "no_active_home_call" : "no_active_door_call");
    this._bodyEl.classList.toggle("doorstation", !homeCallMode);
    this._actionIconEl.setAttribute("icon", view.actionIcon);
    this._actionButtonEl.title = actionLabel;
    this._actionButtonEl.setAttribute("aria-label", actionLabel);
    this._renderedRingControl = this._actions.ringControl(view.action);
    this._actionButtonEl.disabled = view.actionDisabled || this._renderedRingControl === "";
    this._actionButtonEl.classList.toggle("active", view.actionActive);
    this._actionButtonEl.classList.toggle("dialing", view.actionDialing);
    this._actionButtonEl.classList.toggle("answerable", view.actionAnswerable);
    this._actionButtonEl.classList.toggle("blocked", view.actionBlocked);
    this._actionButtonEl.classList.toggle("recording", view.actionRecording);
    this._updateHomeActionButton(homeView, autoMode, doorstationActive);
    this._updateMicButton();
    this._updateDeviceActionButtons();
    this._quickReplies.render();
    const soundBlocked = this._soundBlocked();
    this._secondaryEl.textContent = this._error
      || this._notice
      || (soundBlocked ? this._label("tap_for_sound") : this._labelOrRaw(view.secondaryKey));
    // The footer stays one row, so a long message is cut; the tooltip has it all.
    this._secondaryEl.title = this._secondaryEl.textContent;
    this._secondaryEl.classList.toggle("error", !!this._error);
    this._secondaryEl.classList.toggle("notice", !this._error && (!!this._notice || soundBlocked));
    this._mediaEl.style.display = view.showMedia ? "" : "none";
    this._emptyEl.style.display = !audioOnly && (this._webrtc.remoteStream || !view.showEmpty) ? "none" : "";
    this._videoEl.hidden = audioOnly;
    // A stream hides the still, unless a view's start holds it for its first picture.
    const showSnapshot = !homeCallMode && entity?.attributes?.stream_snapshots === true
      && !!this._snapshotUrl && (!this._webrtc.remoteStream || this._holdsStillForStart())
      && !this._cardMedia?.browsing;
    if (this._snapshotEl) {
      this._snapshotEl.hidden = !showSnapshot;
      const timestamp = this._snapshotUrl
        ? mediaStamp(this._hass, this._snapshotCapturedAt) : "";
      this._snapshotEl.setAttribute("aria-label", timestamp ? `${this._label("last_image")}: ${timestamp}` : "");
    }
    if (showSnapshot || this._cardMedia?.browsing) this._emptyEl.style.display = "none";
    this._cardMedia?.configure();
    this._updateReadiness();
    // The caller hears the ringback; other open cards stay silent.
    const ownsHomeCall = this._lifecycle.activeHomeCallSession || this._lifecycle.startingCall;
    this._syncRingbackTone(ownsHomeCall && (view.ringbackActive || (autoMode && homeView.ringbackActive)));
    if (this._handoff?.dispatching) return;
    if (view.shouldAutoPreview && !audioOnly) {
      this._ensureDoorbellPreview();
    }
    if (this._shouldStartNotificationAnsweredDoorbellStream(mediaState)) {
      this._startNotificationAnsweredDoorbellStream();
    }
    if (!audioOnly && this._lifecycle.shouldStartPassiveAnsweredPreview({
      mediaState,
      webrtcRunning: this._webrtc.running,
      transitionActive: !!this._transitionWebrtc,
      answerLaunch: this._ringAnswerLaunchPending || this._ringAnswerLaunchStarting,
      answeredHere,
    })) {
      this._startPassiveAnsweredDoorbellPreview();
    }
    if (answeredHere && this._shouldReconnectAnsweredRing(mediaState)) {
      // The call this browser answered lost its peer (network, reload): one
      // new connection with the microphone; the hang-up stays available.
      this._startNotificationAnsweredDoorbellStream();
    }
    this._lastRenderSignature = this._renderSignature();
  }

  _stationAudioLabel(client = this._webrtc) {
    if (this._isHomeCallMode() || this._lifecycle?.activeHomeCallSession) return "";
    if (callUnitAudioOnly(this)) return "audio_only";
    // The peer describes this connection, not the equipment at the fallback entrance.
    return client?.negotiatedAudioOnly ? "audio_live" : "";
  }

  _retireDoorbellPreview() {
    // An Answer or microphone request for this same ring may already be in
    // flight. Closing the preview must not cancel the call's media generation.
    const life = this._lifecycle;
    this._webrtc.close();
    this._webrtc = this._createWebrtcClient();
    this._videoEl.srcObject = null;
    if (life.previewStarting) this._talkbackStarting = false;
    life.previewStarting = life.ringPreviewActive = life.ringPreviewStarted = false;
  }

  _syncStationPlayback(audioOnly) {
    if (audioOnly) {
      if (this._lifecycle.previewStarting || this._lifecycle.ringPreviewActive) this._retireDoorbellPreview();
      this._onTransitionAudioOnly?.();
    }
    this._webrtc.playAudioOnly?.(audioOnly);
  }

  async _ensureDoorbellPreview() {
    if (!this._lifecycle.canStartDoorbellPreview({
      webrtcRunning: this._webrtc.running,
      transitionActive: !!this._transitionWebrtc,
    })) {
      return;
    }
    const generation = this._mediaGeneration, preview = this._webrtc;
    this._lifecycle.previewStarting = true;
    try {
      await this._startTalkback({ microphone: false, receiveAudio: false });
      if (generation !== this._mediaGeneration || preview !== this._webrtc) return;
      if (this._webrtc.remoteStream && !this._error) {
        this._lifecycle.ringPreviewStarted = true;
        this._lifecycle.ringPreviewActive = true;
        this._updateState();
      }
    } finally {
      if (generation === this._mediaGeneration && preview === this._webrtc) this._lifecycle.previewStarting = false;
    }
  }

  async _startTalkback({ microphone = true, receiveAudio = true, homeCall = false } = {}) {
    if (this._sourceRole() !== "media" || this._restoreEndedHandoff()) return false;
    if (this._cancelEndedRingStart(this._cameraEntity())) return false;
    if (!c300xMediaEntityAvailable(this._cameraEntity())
      || this._disposed || this._talkbackStarting || this._lifecycle.hangupInProgress
      || this._webrtc.running || this._transitionWebrtc) {
      return false;
    }
    // Joining an outdoor unit's fixed view only listens: no microphone, no mute button.
    if (microphone && !homeCall && joinsRunningView(this, "media")) microphone = false;
    const generation = this._mediaGeneration;
    const client = this._webrtc;
    const current = () => generation === this._mediaGeneration && client === this._webrtc;
    this._talkbackStarting = true;
    this._cardMedia?.clear();
    this._error = "";
    this._clearNotice();

    try {
      this._updateState();
      if (!current()) {
        return false;
      }
      // One websocket round trip runs beside the microphone prompt.
      const clientConfig = microphone ? this._webrtc.requestClientConfig?.() : null;
      if (microphone) {
        await this._prepareMicrophone();
      } else {
        this._micStream = null;
      }
      if (!current() || !this._mediaStartIsCurrent(generation)) {
        return false;
      }

      const homeCallMedia = homeCall || this._isHomeCallMode();
      const mediaElement = homeCallMedia ? this._audioEl : this._videoEl;
      // A Home Call, or the ring or view of an outdoor unit without a camera:
      // sound only. The element gets the stream with its first track; Chromium
      // does not start one that was given the stream while it was still empty.
      const audioOnly = !homeCallMedia && callUnitAudioOnly(this);
      await this._webrtc.start({
        microphoneStream: this._micStream,
        receiveAudio,
        receiveVideo: !audioOnly,
        attachOnFirstTrack: audioOnly || homeCallMedia || (receiveAudio && c300xRingLifecycleActive(c300xMediaState(this._cameraEntity()))),
        mediaElement,
        clientConfig,
      });
      return current();
    } catch (err) {
      if (!current()) {
        return false;
      }
      if (err?.message === "HA WebRTC offer cancelled") {
        this._closePeer(true);
        return false;
      }
      console.error("C300X talkback failed", err);
      // Home Assistant names this refusal by its code (camera_media/start_refusal.py).
      this._error = err?.code === "view_unit_retry_wait" ? this._label(err.code) : err?.message || `${err}`;
      if (this._lifecycle.previewStarting) {
        this._lifecycle.ringPreviewSuppressed = true;
      }
      this._closePeer(false);
      return false;
    } finally {
      if (current()) {
        this._talkbackStarting = false;
        this._updateState();
      }
    }
  }

  async _startAnsweredDoorbellStream() {
    const generation = this._mediaGeneration;
    if (!this._mediaStartIsCurrent(generation)) return;
    await this._prepareMicrophone();
    if (!this._mediaStartIsCurrent(generation)) {
      return;
    }
    await this._replaceDoorbellWebrtcStream({
      microphoneStream: this._micStream,
      receiveAudio: true,
      onPromoted: () => {
        this._lifecycle.ringPreviewActive = false;
        this._lifecycle.doorbellAnswered = true;
      },
    });
  }

  async _startNotificationAnsweredDoorbellStream() {
    if (this._disposed || this._ringAnswerLaunchStarting) {
      return;
    }
    const generation = this._mediaGeneration;
    const isCurrent = () => !this._disposed && generation === this._mediaGeneration;
    this._rememberAnsweredRing();
    this._lifecycle.answeredRingReconnected = true;
    this._ringAnswerLaunchStarting = true;
    let waitingForPromotion = false;
    try {
      if (this._lifecycle.ringPreviewActive && this._webrtc.pc) {
        await this._startAnsweredDoorbellStream();
        if (!isCurrent()) return;
        waitingForPromotion = !!this._transitionWebrtc && !this._lifecycle.doorbellAnswered;
      } else {
        const started = await this._startTalkback();
        if (!isCurrent()) return;
        if (started) {
          this._lifecycle.doorbellAnswered = true;
        }
      }
      if (this._lifecycle.doorbellAnswered) {
        this._completeRingAnswerLaunchRequest();
      } else if (!waitingForPromotion) {
        this._failRingAnswerLaunchRequest();
      }
    } catch (err) {
      if (!isCurrent()) return;
      console.error("C300X notification answer stream failed", err);
      this._error = err?.message || `${err}`;
      this._failRingAnswerLaunchRequest();
    } finally {
      if (isCurrent()) {
        this._ringAnswerLaunchStarting = false;
        this._updateState();
      }
    }
  }

  async _startPassiveAnsweredDoorbellPreview() {
    if (this._transitionWebrtc || !this._transitionVideoEl) {
      return;
    }
    const generation = this._mediaGeneration;
    this._lifecycle.passiveAnsweredPreviewStarted = true;
    try {
      await this._replaceDoorbellWebrtcStream({
        microphoneStream: null,
        receiveAudio: false,
        onPromoted: () => {
          this._lifecycle.ringPreviewActive = true;
          this._lifecycle.doorbellAnswered = false;
        },
      });
    } catch (err) {
      if (generation !== this._mediaGeneration) return;
      // Retry only after a new ring lifecycle, not from the error rerender.
      this._lifecycle.ringPreviewSuppressed = true;
      console.error("C300X passive ring preview transition failed", err);
      this._error = err?.message || `${err}`;
      this._updateState();
    }
  }

  async _replaceDoorbellWebrtcStream({
    microphoneStream,
    receiveAudio,
    onPromoted,
  }) {
    if (this._transitionWebrtc || !this._transitionVideoEl) {
      return;
    }
    this._error = "";
    this._clearNotice();
    const previous = this._webrtc;
    const transitionVideoEl = this._transitionVideoEl;
    let next = null;
    let promoted = false;
    let retired = false;
    const releaseMicrophone = () => {
      if (!microphoneStream || this._micStream !== microphoneStream
        || (this._transitionWebrtc !== next && this._webrtc !== next)) {
        return;
      }
      microphoneStream.getTracks().forEach((track) => track.stop());
      this._micStream = null;
    };
    const clearTransition = () => {
      transitionVideoEl.removeEventListener("loadeddata", promote);
      transitionVideoEl.removeEventListener("playing", promote);
      if (this._transitionWebrtc !== next) return;
      this._transitionWebrtc = null;
      this._onTransitionAudioOnly = null;
      transitionVideoEl.srcObject = null;
    };
    const promote = () => {
      if (promoted || this._transitionWebrtc !== next) return;
      const audioOnly = !!this._stationAudioLabel(next);
      const tracks = audioOnly ? receiveAudio && next.remoteStream?.getAudioTracks?.()
        : next.remoteStream?.getVideoTracks?.();
      if (!tracks?.length) return;
      promoted = true;
      clearTransition();
      this._videoEl.srcObject = next.remoteStream;
      if (this._webrtc === previous) previous.close();
      this._webrtc = next;
      // After previous.close() has released the main element, move next's
      // volume and muting onto it.
      next.retargetMedia(this._videoEl);
      onPromoted();
      this._updateState();
    };

    next = this._createWebrtcClient({
      onClosed: (reason) => {
        if (this._transitionWebrtc === next) {
          releaseMicrophone();
          clearTransition();
          if (this._ringAnswerLaunchPending) {
            this._failRingAnswerLaunchRequest();
          }
          this._error = reason || "closed";
          this._scheduleUpdate();
          return;
        }
        this._handleWebrtcClosed(reason);
      },
      onTrack: () => {
        promote();
        this._scheduleUpdate();
      },
    });
    this._transitionWebrtc = next;
    this._onTransitionAudioOnly = receiveAudio ? promote : () => {
      retired = true;
      clearTransition();
      next.close();
    };

    this._transitionVideoEl.addEventListener("loadeddata", promote);
    this._transitionVideoEl.addEventListener("playing", promote);
    try {
      const audioOnly = !!this._stationAudioLabel(next);
      await next.start({
        microphoneStream,
        receiveAudio,
        receiveVideo: !audioOnly,
        attachOnFirstTrack: audioOnly || receiveAudio,
        mediaElement: this._transitionVideoEl,
      });
      if ((receiveAudio && next.negotiatedAudioOnly) || this._transitionVideoEl.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
        promote();
      }
    } catch (err) {
      if (retired) return;
      releaseMicrophone();
      clearTransition();
      next.close();
      throw err;
    }
  }

  // isCurrent: the start that asks; the station path's media start unless another view asks.
  async _prepareMicrophone(isCurrent) {
    const generation = this._mediaGeneration;
    const current = () => this._visible() && (isCurrent ? isCurrent() : this._mediaStartIsCurrent(generation));
    if (!current()) return;
    const mediaDevices = globalThis.navigator?.mediaDevices;
    const getUserMedia = mediaDevices?.getUserMedia;
    if (typeof getUserMedia !== "function") {
      this._showTemporaryNotice(this._label("microphone_required"));
      return;
    }
    try {
      const stream = await getUserMedia.call(mediaDevices, {
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
        video: false,
      });
      if (!current()) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      if (this._micStream && this._micStream !== stream) {
        this._micStream.getTracks().forEach((track) => track.stop());
      }
      this._micStream = stream;
      this._applyMicMuted();
    } catch (err) {
      if (!current()) {
        return;
      }
      console.warn("C300X microphone unavailable; starting receive-only stream", err);
      this._showTemporaryNotice(this._label("microphone_stream_only"));
    }
  }

  _closePeer(clearStatus, options = {}) {
    this._cancelPendingMediaStart();
    this._onTransitionAudioOnly = null;
    if (this._transitionWebrtc) {
      this._transitionWebrtc.close();
      this._transitionWebrtc = null;
    }
    this._webrtc?.close();

    this._releaseMicrophone();
    // A reconnect keeps the mute; the end of the call clears it for the next one.
    if (clearStatus) this._micMuted = false;
    this._playbackVolume = 1;
    this._playbackMuted = false;

    this._lifecycle?.clearPeer(clearStatus);
    if (this._videoEl && !options.keepMediaElement) {
      this._videoEl.srcObject = null;
    }
    if (this._audioEl && !options.keepMediaElement) {
      this._audioEl.srcObject = null;
    }
    if (this._transitionVideoEl) {
      this._transitionVideoEl.srcObject = null;
    }
    this._clearNotice();
    if (clearStatus) {
      this._error = "";
    }
    if (options.updateState !== false) {
      this._updateState();
    }
  }

  _cancelPendingMediaStart() {
    this._mediaGeneration = (this._mediaGeneration || 0) + 1;
    this._talkbackStarting = false;
    // Complete cancellation here, including _startTalkback's own failure.
    // Its stale promise must not clean up a newer notification launch.
    if (this._ringAnswerLaunchStarting) {
      this._ringAnswerLaunchStarting = false;
      if (this._disposed) this._ringAnswerLaunchPending = false;
      else this._failRingAnswerLaunchRequest();
    }
  }

  _mediaStartIsCurrent(generation) {
    if (this._disposed || generation !== this._mediaGeneration) return false;
    if (this._restoreEndedHandoff()) return false;
    if (this._cancelEndedRingStart(this._cameraEntity())) return false;
    if (c300xMediaEntityAvailable(this._cameraEntity())) return true;
    this._closePeer(true, { updateState: false });
    this._scheduleUpdate();
    return false;
  }

  _cancelUnavailableMediaStart(entity) {
    if (!c300xMediaEntityAvailable(entity)
      && (this._talkbackStarting || this._lifecycle?.answeringDoorbell
        || this._ringAnswerLaunchStarting)) {
      this._closePeer(true, { updateState: false });
    }
  }

  _cancelEndedRingStart(entity) {
    const mediaState = c300xMediaState(entity);
    const ended = this._lifecycle?.observeRingEnd(mediaState, this._ringAnswerLaunchStarting);
    const replaced = this._lifecycle?.observeRingIdentity(mediaState, entity?.attributes?.call_id);
    if (replaced) {
      this._lifecycle.forgetAnsweredRing();
      this._lifecycle.ringPreviewSuppressed = false;
      if (this._ringAnswerLaunchPending) this._failRingAnswerLaunchRequest();
    }
    if (!ended && (!replaced || this._lifecycle.activeHomeCallSession)) return false;
    // Advance the generation even without a peer: late HTTP/permission results
    // belong to the ended ring, not to an idle view or the next ring.
    this._closePeer(true, { updateState: false });
    return true;
  }

  // The main video element shows a picture of the running stream.
  _livePictureShown() {
    const video = this._videoEl, stream = this._webrtc?.remoteStream;
    return !!stream && !!video && video.srcObject === stream && video.readyState >= 2 && video.videoWidth > 0;
  }

  // A view started from the idle still: the still stays until the stream's
  // first picture. A ring shows no still, and a Home Call brings no picture to
  // wait for; neither is held.
  _holdsStillForStart() {
    return !!this._snapshotUrl && this._sourceRole() === "media" && !this._transitionWebrtc
      && !this._lifecycle.activeHomeCallSession
      && (this._talkbackStarting || !!this._webrtc?.running) && !this._livePictureShown()
      && !/^(ring_|home_call_)/.test(c300xMediaState(this._cameraEntity()));
  }

  _releaseMicrophone() {
    for (const track of this._micStream?.getTracks?.() || []) {
      track.stop();
    }
    this._micStream = null;
  }

  _hasMicrophoneTrack() {
    return (this._micStream?.getAudioTracks?.() || []).length > 0;
  }

  _applyMicMuted() {
    for (const track of this._micStream?.getAudioTracks?.() || []) {
      track.enabled = !this._micMuted;
    }
  }

  // Every client that plays received sound under the card's volume and muting.
  _playbackClients() {
    return [this._webrtc, this._transitionWebrtc, this._unitPlayer?.client];
  }

  _soundBlocked() {
    // A stream without sound plays muted anyway and needs no tap.
    return this._playbackClients().some((client) => client?.playbackBlocked
      && (client.remoteStream?.getAudioTracks?.() || []).length > 0);
  }

  _resumeBlockedPlayback() {
    let resumed = false;
    for (const client of this._playbackClients()) {
      if (client?.playbackBlocked) {
        client.resumePlayback();
        resumed = true;
      }
    }
    if (resumed) this._scheduleUpdate();
  }

  _toggleMicMuted() {
    if (!this._hasMicrophoneTrack()) {
      return;
    }
    this._micMuted = !this._micMuted;
    this._applyMicMuted();
    this._updateState();
  }

  _updateMicButton() {
    if (!this._micButtonEl || !this._micIconEl) {
      return;
    }
    const visible = this._hasMicrophoneTrack()
      && (this._webrtc.running || this._transitionWebrtc || !!this._webrtc.remoteStream || !!this._unitPlayer?.talks);
    const label = this._label(this._micMuted ? "unmute_microphone" : "mute_microphone");
    this._micButtonEl.classList.toggle("hidden", !visible);
    this._micButtonEl.classList.toggle("muted", this._micMuted);
    this._micButtonEl.disabled = !visible;
    this._micButtonEl.title = label;
    this._micButtonEl.setAttribute("aria-label", label);
    this._micIconEl.setAttribute(
      "icon",
      this._micMuted ? "mdi:microphone-off" : "mdi:microphone",
    );
  }

  _handleWebrtcClosed(reason) {
    if (this._transitionWebrtc) {
      return;
    }
    if (reason === "view_taken_over") {
      this._error = this._label(reason);
    }
    if (this._lifecycle.shouldSuppressPreviewOnClose(reason)) {
      this._lifecycle.ringPreviewSuppressed = true;
    }
    if (!this._webrtc?.pc && !this._webrtc?.remoteStream && !this._webrtc?.running) {
      return;
    }
    this._closePeer(false);
  }

  _isHomeCallMode() {
    return this._config?.mode === "home_call" && (!this._hass || this._sourceRole() === "media");
  }

  _isAutoMode() {
    return this._sourceRole() === "media" && this._config?.mode === "auto";
  }

  _sourceRole() {
    const role = c300xCameraRole(this._hass, this._config);
    if (role === "equipment" && this._config?.card_type) return role;
    if (role === "unit" && C300X_UNIT_CARD_TYPES.includes(this._config.card_type) && !equipmentRoute(this)) return "missing";
    if (!this._fixedPin && role !== "unit" && role !== "equipment") return role;
    const identity = fixedPinIdentity(this);
    if (this._fixedPin && identity !== this._fixedPin) return "missing";
    this._fixedPin = identity;
    return role;
  }

  _unitRoute() { return unitRoute(this); }
  _equipmentRoute() { return equipmentRoute(this); }

  _pinCanResumeRing(ring) {
    const owner = c300xAnsweredRingOwners().get(ring.mediaId);
    return (!owner || owner === this || owner._disposed || owner.isConnected === false)
      && c300xStoredAnsweredRing(ring.mediaId) === `${ring.mediaId}#${ring.callId}`;
  }

  async _openStationCall(action, control) {
    // Only this visit to the card follows the station; never persist the handoff.
    const original = this._config;
    const handoff = {route: action, mediaId: action.mediaId, original, fixedPin: this._fixedPin,
      dispatching: control !== "open_station_call"};
    this.setConfig({...original, entity: action.mediaId, entry_id: action.entryId, unit_id: undefined,
      card_type: "station", device_id: undefined,
      show_stair_light: original.show_stair_light,
      // A unit without a camera has no picture to adjust.
      show_picture_controls: original.card_type === "audio_unit" ? false : original.show_picture_controls,
      mode: "doorbell_call", door_unlock_entity: undefined, show_media_history: false, show_event_history: false},
    handoff);
    if (!handoff.dispatching) return;
    try {
      this._updateState();
      const guard = JSON.stringify([control, {device_id: action.deviceId, call_id: action.callId}]);
      if (this._handoff === handoff && this._renderedRingControl === guard) {
        await this._actions.handlePrimaryAction(guard);
      }
    } finally {
      handoff.dispatching = false;
      if (this._handoff === handoff && !this._disposed) this._updateState();
    }
  }

  _currentHandoff() {
    const h = this._handoff;
    if (C300X_UNIT_CARD_TYPES.includes(h?.original.card_type) && !equipmentRoute(this,h.original)) return null;
    const route = h && unitRoute(this, h.original);
    return route?.action && JSON.stringify(route.action) === JSON.stringify(h.route) ? route : null;
  }

  _restoreEndedHandoff() {
    if (!this._handoff || this._currentHandoff()) return false;
    this.setConfig(this._handoff.original, null, true);
    return true;
  }

  _actionCameraAttributes() {
    return this._sourceRole() === "unit" ? this._unitRoute()?.attrs : this._cameraEntity()?.attributes;
  }

  _resolvedCameraEntityId() {
    const id = c300xResolveEntity(this._hass, this._config, "camera", C300X_CAMERA_KEY);
    // A shared device's compact registry may omit its owner; equipment can
    // still prove the very same anchor from the full HA registry entry.
    if (!id && ["camera","intercom","actuator"].includes(this._config?.card_type)) return this._equipmentRoute()?.id || "";
    return id;
  }

  _cameraEntity() {
    return this._entitySnapshot(this._resolvedCameraEntityId());
  }

  _entitySnapshot(id) {
    return this._observations ? this._observations.read(this._hass, id) : this._hass?.states?.[id];
  }

  _syncCameraEntityFromHass() {
    const entity = this._cameraEntity();
    if (this._sourceRole() !== "media") return;
    this._observeAnsweredRingEnd(entity);
    this._cancelUnavailableMediaStart(entity);
    this._cancelEndedRingStart(entity);
  }

  _ensureStateSubscription() {
    if (this._disposed || this.isConnected === false) {
      return;
    }
    const entityId = this._resolvedCameraEntityId();
    const connection = this._hass?.connection;
    this._pinMediaId = this._sourceRole() === "unit" ? stationMediaId(this._hass, this._config) : "";
    this._pinCameraId = this._handoff?.route.cameraId || (this._pinMediaId ? this._unitRoute()?.fixedId || this._pinCameraId : "");
    this._equipmentMemberId = this._sourceRole() === "equipment" ? this._equipmentRoute()?.memberId || this._equipmentMemberId : "";
    const followed = [entityId, this._pinMediaId, this._pinCameraId, this._equipmentMemberId];
    this._observations?.keep(followed);
    const ids = [...new Set(followed.filter(Boolean))];
    if (
      this._stateSubscriptionConnection === connection
      && this._stateSubscriptionEntityId === entityId
      && this._stateSubscriptionIds === ids.join(" ")
    ) {
      return;
    }
    this._clearStateSubscription();
    this._stateSubscriptionConnection = connection || null;
    this._stateSubscriptionEntityId = entityId || "";
    this._stateSubscriptionIds = ids.join(" ");
    if (!entityId || typeof connection?.subscribeMessage !== "function") {
      return;
    }

    const token = ++this._stateSubscriptionToken;
    this._unsubscribeStateEvents = c300xSubscribeStateChanged(connection, ids, (event) => {
      if (token === this._stateSubscriptionToken) this._handleStateChanged(event);
    });
  }

  _clearStateSubscription() {
    const unsubscribe = this._unsubscribeStateEvents;
    this._unsubscribeStateEvents = null;
    this._stateSubscriptionConnection = null;
    this._stateSubscriptionEntityId = "";
    this._stateSubscriptionIds = "";
    this._stateSubscriptionToken = (this._stateSubscriptionToken || 0) + 1;
    if (typeof unsubscribe === "function") {
      unsubscribe();
    }
  }

  _handleStateChanged(event) {
    const data = event?.data || {};
    if (!data.entity_id || ![this._stateSubscriptionEntityId, this._pinMediaId, this._pinCameraId, this._equipmentMemberId].includes(data.entity_id)) {
      return;
    }
    this._observations.record(data.entity_id, event);
    syncUnitPlayer(this);
    this._cardMedia?.configure();
    const current = this._entitySnapshot(data.entity_id);
    if (this._restoreEndedHandoff() || (this._handoff && data.entity_id !== this._handoff.mediaId)) return;
    if (this._sourceRole() !== "media") { this._scheduleUpdate(); return; }
    // Do not let revoke/regrant within one render frame preserve an open panel or pending reply.
    const picture = this._cardMedia?.picture;
    const session = this._cardMedia?.pictureSession(current);
    if (picture && picture.session !== session) {
      picture.configure?.(this._hass, this._entryId(), session);
    }
    this._observeAnsweredRingEnd(current);
    this._cancelUnavailableMediaStart(current);
    this._cancelEndedRingStart(current);
    this._scheduleUpdate();
  }

  _answeredRingHere(entity = this._cameraEntity()) {
    const entityId = this._resolvedCameraEntityId();
    const key = c300xAnsweredRingKey(entityId, entity);
    if (!key || !this._lifecycle) return false;
    if (!this._lifecycle.followAnsweredRing(key)) {
      if (c300xStoredAnsweredRing(entityId) !== key) return false;
      this._lifecycle.rememberAnsweredRing(key);
    }
    if (!c300xClaimAnsweredRing(entityId, this)) return false;
    c300xStoreAnsweredRing(entityId, this._lifecycle.answeredRingKey);
    return true;
  }

  _rememberAnsweredRing() {
    const entityId = this._resolvedCameraEntityId();
    const key = c300xAnsweredRingKey(entityId, this._cameraEntity());
    if (!this._lifecycle.rememberAnsweredRing(key)) return;
    c300xClaimAnsweredRing(entityId, this, true);
    c300xStoreAnsweredRing(entityId, key);
  }

  _observeAnsweredRingEnd(entity) {
    const mediaState = c300xMediaState(entity);
    if (!c300xMediaEntityAvailable(entity) || !mediaState) {
      // A ring end is not visible here; the ring must match exactly again.
      if (this._lifecycle) this._lifecycle.answeredRingWatched = false;
      return;
    }
    if (c300xRingLifecycleActive(mediaState)) return;
    const entityId = this._resolvedCameraEntityId();
    if (!entityId || !(this._lifecycle?.answeredRingKey || c300xStoredAnsweredRing(entityId))) return;
    this._lifecycle?.forgetAnsweredRing();
    c300xForgetStoredAnsweredRing(entityId);
  }

  _shouldReconnectAnsweredRing(mediaState) {
    return mediaState === "ring_active"
      && !this._isHomeCallMode()
      && this._lifecycle.canReconnectAnsweredRing()
      && !this._ringAnswerLaunchPending
      && !this._ringAnswerLaunchStarting
      && !this._talkbackStarting
      && !this._transitionWebrtc
      && !this._webrtc.running
      && !this._webrtc.pc
      && !this._webrtc.remoteStream;
  }

  _shouldStartNotificationAnsweredDoorbellStream(mediaState) {
    const reusablePreview = this._lifecycle.ringPreviewActive && this._webrtc.pc;
    return mediaState === "ring_active"
      && !this._isHomeCallMode()
      && this._ringAnswerLaunchPending
      && !this._lifecycle.doorbellAnswered
      && !this._lifecycle.answeringDoorbell
      && !this._lifecycle.hangupInProgress
      && !this._lifecycle.previewStarting
      && !this._ringAnswerLaunchStarting
      && !this._transitionWebrtc
      && (!this._webrtc.running || reusablePreview);
  }

  _ringAnswerLaunchRequest(entity) {
    const claimKey = this._ringAnswerLaunchMarker();
    const [target, eventId, callId, press, extra] = claimKey.split(":");
    if (!target || target !== (entity?.entity_id || this._resolvedCameraEntityId())
        || !eventId?.startsWith("event.") || !callId || extra !== undefined) return null;
    // The camera identifies the active call; only the ring event identifies its press.
    const ring = this._hass?.states?.[eventId]?.attributes;
    if (entity?.attributes?.call_id !== callId || ring?.call_id !== callId
        || ring.camera_entity_id !== target || !Number.isInteger(ring.press_seq)
        || ring.press_seq <= 0 || String(ring.press_seq) !== press) return null;
    return { claimKey };
  }

  _ringAnswerLaunchMarker() {
    try {
      const params = new URLSearchParams(globalThis.location?.search || "");
      return params.get(C300X_RING_ANSWER_LAUNCH_PARAM) || "";
    } catch (_err) {
      return "";
    }
  }

  _syncRingAnswerLaunchRequest(entity, ringLifecycleActive) {
    if (!entity) {
      return;
    }
    if (this._isHomeCallMode()) {
      this._ringAnswerLaunchPending = false;
      this._releaseRingAnswerLaunchClaim();
      return;
    }
    if (ringLifecycleActive) {
      if (this._ringAnswerLaunchPending &&
          this._ringAnswerLaunchRequest(entity)?.claimKey !== this._ringAnswerLaunchClaimKey) {
        this._ringAnswerLaunchPending = false;
        this._releaseRingAnswerLaunchClaim();
      }
      if (this._ringAnswerLaunchPending && this._lifecycle.doorbellAnswered) {
        this._completeRingAnswerLaunchRequest();
        return;
      }
      if (!this._ringAnswerLaunchPending) {
        this._claimRingAnswerLaunchRequest(entity);
      }
      return;
    }
    if (this._ringAnswerLaunchPending) {
      this._ringAnswerLaunchPending = false;
      this._consumeRingAnswerLaunchRequest();
    }
    this._releaseRingAnswerLaunchClaim();
    if (this._ringAnswerLaunchRequest(entity)) {
      this._consumeRingAnswerLaunchRequest();
    }
  }

  _claimRingAnswerLaunchRequest(entity) {
    if (this._isHomeCallMode()) {
      return;
    }
    const request = this._ringAnswerLaunchRequest(entity);
    if (!request) {
      return;
    }
    const claims = c300xRingAnswerLaunchClaims();
    if (claims.has(request.claimKey)) {
      return;
    }
    claims.add(request.claimKey);
    this._ringAnswerLaunchClaimKey = request.claimKey;
    this._ringAnswerLaunchPending = true;
  }

  _completeRingAnswerLaunchRequest() {
    this._ringAnswerLaunchPending = false;
    this._consumeRingAnswerLaunchRequest();
    this._releaseRingAnswerLaunchClaim();
  }

  _failRingAnswerLaunchRequest() {
    this._ringAnswerLaunchPending = false;
    this._lifecycle.doorbellAnswered = false;
    this._consumeRingAnswerLaunchRequest();
    this._releaseRingAnswerLaunchClaim();
  }

  _releaseRingAnswerLaunchClaim() {
    if (!this._ringAnswerLaunchClaimKey) {
      return;
    }
    c300xRingAnswerLaunchClaims().delete(this._ringAnswerLaunchClaimKey);
    this._ringAnswerLaunchClaimKey = "";
  }

  _consumeRingAnswerLaunchRequest() {
    const location = globalThis.location;
    if (!location?.href || !globalThis.history?.replaceState) {
      return;
    }
    try {
      const url = new URL(location.href);
      if (!url.searchParams.has(C300X_RING_ANSWER_LAUNCH_PARAM)
          || (this._ringAnswerLaunchClaimKey &&
              url.searchParams.get(C300X_RING_ANSWER_LAUNCH_PARAM) !== this._ringAnswerLaunchClaimKey)) {
        return;
      }
      url.searchParams.delete(C300X_RING_ANSWER_LAUNCH_PARAM);
      globalThis.history.replaceState(
        globalThis.history.state,
        "",
        `${url.pathname}${url.search}${url.hash}`,
      );
    } catch (_err) {}
  }

  _mediaReadinessEntity() {
    const entityId = c300xRelatedEntity(
      this._hass,
      this._config,
      "sensor",
      C300X_MEDIA_READINESS_KEY,
      "media_readiness_entity",
    );
    return entityId ? this._hass?.states?.[entityId] : null;
  }

  _displayName(entity) {
    if (this._handoff) return this._label("station_call");
    if (entity && this._hass?.formatEntityName) {
      try {
        if (this._config.name || this._isHomeCallMode()) {
          return this._hass.formatEntityName(
            entity,
            this._config.name || this._defaultName(),
            { separator: " " },
          );
        }
        return this._hass.formatEntityName(entity);
      } catch (err) {
        console.warn("C300X entity name formatting failed", err);
      }
    }
    if (typeof this._config.name === "string") {
      return this._config.name;
    }
    return entity?.attributes?.friendly_name || this._defaultName();
  }

  _entryId() {
    return c300xEntryId(this._hass, this._config, this._resolvedCameraEntityId());
  }

  // A station card follows the current caller; a pinned handoff uses its child device.
  _serviceData() {
    const deviceId = c300xStationDeviceId(this._hass, this._resolvedCameraEntityId());
    if (!this._entryId() || !deviceId) {
      throw new Error(this._label("device_unresolved"));
    }
    return { device_id: deviceId };
  }

  // The call the card shows; the agent refuses a call that is no longer current.
  _callData() {
    if (this._handoff) {
      const {deviceId, callId} = this._handoff.route;
      return this._currentHandoff() ? {device_id: deviceId, call_id: callId} : null;
    }
    const target = this._serviceData();
    const callId = this._cameraEntity()?.attributes?.call_id;
    return typeof callId === "string" && /^[0-9a-f]{8}-[0-9]{1,10}$/.test(callId)
      ? { ...target, call_id: callId } : null;
  }

  _isConfiguredCallActive() {
    return c300xIsHomeCallActive(this._cameraEntity());
  }

  _updateHomeActionButton(homeView, visible, doorstationActive) {
    if (!this._homeActionButtonEl || !this._homeActionIconEl) {
      return;
    }
    const label = this._label(homeView.actionLabelKey);
    const doorstationStarting = !this._lifecycle.activeHomeCallSession
      && (this._talkbackStarting || this._lifecycle.answeringDoorbell || !!this._transitionWebrtc);
    const blockedByDoorstation = (doorstationActive || doorstationStarting)
      && homeView.action !== "hang_up";
    this._homeActionButtonEl.classList.toggle("hidden", !visible);
    this._homeActionButtonEl.classList.toggle("active", homeView.actionActive);
    this._homeActionButtonEl.classList.toggle("dialing", homeView.actionDialing);
    this._homeActionButtonEl.classList.toggle("blocked", blockedByDoorstation);
    this._homeActionButtonEl.disabled = !visible || homeView.actionDisabled || blockedByDoorstation;
    this._homeActionButtonEl.title = label;
    this._homeActionButtonEl.setAttribute("aria-label", label);
    this._homeActionIconEl.setAttribute("icon", homeView.actionIcon);
  }

  _updateReadiness() {
    if (!this._readinessEl || !this._readinessTextEl || !this._readinessIconEl) {
      return;
    }
    const entity = this._mediaReadinessEntity();
    const state = entity?.state;
    const visible = !!entity && this._config?.show_media_readiness !== false;
    this._readinessEl.classList.toggle("hidden", !visible);
    if (!visible) {
      return;
    }
    const normalized = ["ready", "warning", "blocked", "unavailable"].includes(state)
      ? state
      : "unknown";
    for (const value of ["ready", "warning", "blocked", "unavailable", "unknown"]) {
      this._readinessEl.classList.toggle(value, normalized === value);
    }
    const hasRepair = c300xMediaReadinessHasRepair(entity);
    this._readinessEl.classList.toggle("actionable", hasRepair);
    const readinessLabel = this._readinessLabel(entity, normalized);
    this._readinessTextEl.textContent = readinessLabel;
    if (hasRepair) {
      this._readinessEl.title = this._label("open_repairs");
      this._readinessEl.setAttribute("role", "button");
      this._readinessEl.setAttribute("tabindex", "0");
      this._readinessEl.setAttribute("aria-label", this._label("open_repairs"));
    } else {
      // A narrow card shows only the icon; the tooltip then carries the text.
      this._readinessEl.title = readinessLabel;
      this._readinessEl.removeAttribute("role");
      this._readinessEl.removeAttribute("tabindex");
      this._readinessEl.removeAttribute("aria-label");
    }
    this._readinessIconEl.setAttribute(
      "icon",
      normalized === "ready"
        ? "mdi:check-circle"
        : normalized === "warning"
          ? "mdi:alert"
          : normalized === "blocked" || normalized === "unavailable"
            ? "mdi:alert-circle"
            : "mdi:help-circle",
    );
  }

  _syncRingbackTone(active) {
    if (active) {
      this._ringbackTone?.start();
      return;
    }
    this._stopRingbackTone();
  }

  _stopRingbackTone() {
    this._ringbackTone?.stop();
  }

  _showTemporaryNotice(notice) {
    this._clearNoticeTimer();
    this._notice = notice;
    // notice is part of the render signature, so the coalesced path renders it.
    this._scheduleUpdate();
    this._noticeTimer = window.setTimeout(() => {
      if (this._notice === notice) {
        this._notice = "";
        this._scheduleUpdate();
      }
      this._noticeTimer = null;
    }, C300X_NOTICE_TIMEOUT_MS);
  }

  _clearNotice() {
    this._clearNoticeTimer();
    this._notice = "";
  }

  _clearNoticeTimer() {
    if (!this._noticeTimer) {
      return;
    }
    window.clearTimeout(this._noticeTimer);
    this._noticeTimer = null;
  }

  _doorstationView() {
    return c300xCardViewModel({
      cameraEntity: this._cameraEntity(),
      homeCallMode: false,
      active: this._lifecycle.doorstationActive({
        homeCallMode: false,
        hasLocalMedia: this._webrtc.running || !!this._webrtc.remoteStream,
      }),
      startingCall: this._lifecycle.startingCall,
      doorbellAnswered: this._lifecycle.doorbellAnswered || this._answeredRingHere(),
      previewStarting: this._lifecycle.previewStarting,
      ringPreviewActive: this._lifecycle.ringPreviewActive,
    });
  }

  _defaultName() {
    return c300xModelLabel(
      this._label(this._isHomeCallMode() ? "home_call_name" : "door_station"),
      c300xDeviceModel(this._hass, this._resolvedCameraEntityId()),
    );
  }

  _deviceActionEntity(key) {
    const assigned = this._actions.assignment(key);
    if (assigned !== undefined) return assigned?.entity_id || "";
    if (key === "actuator") return "";
    if (key === "stair_light" && C300X_UNIT_CARD_TYPES.includes(this._handoff?.original.card_type)) return "";
    if (key === "door_unlock" && this._handoff) {
      return this._currentHandoff()?.door || "";
    }
    if (this._sourceRole() === "unit") {
      const route = this._unitRoute();
      if (!route) return "";
      if (key === "door_unlock") return route.door;
      if (C300X_UNIT_CARD_TYPES.includes(this._config.card_type)) return "";
      return c300xDeviceActionEntity(this._hass, {...this._config, entity: route.mediaId}, key, this._entitySnapshot(route.mediaId) ?? null);
    }
    if (this._sourceRole() !== "media") return "";
    return c300xDeviceActionEntity(this._hass, this._config, key, this._cameraEntity() ?? null);
  }

  _updateDeviceActionButtons() {
    this._renderedDeviceCommands = {};
    this._deviceActionsEl.classList.toggle("hidden",
      this._config?.show_door_unlock === false && this._config?.show_stair_light === false && !this._deviceActionEntity("actuator"));
    for (const [key, button] of [["door_unlock", this._doorButtonEl], ["stair_light", this._lightButtonEl],
      ["actuator", this._assignedActuator]]) {
      if (!button) continue;
      const entityId = this._deviceActionEntity(key);
      const visible = this._config?.[`show_${key}`] !== false && (!!entityId ||
        key !== "actuator" && this._sourceRole() !== "unit" && this._actions.assignment(key) === undefined
        && !(key === "stair_light" && C300X_UNIT_CARD_TYPES.includes(this._handoff?.original.card_type)));
      const command = this._actions.deviceCommand(key, entityId);
      this._renderedDeviceCommands[key] = JSON.stringify(command);
      const pending = this._actions.deviceActionPending(key);
      const attrs = this._hass?.states?.[entityId]?.attributes;
      const label = attrs?.lock_name || attrs?.friendly_name || this._label(key);
      button.title = label;
      button.setAttribute("aria-label", label);
      button.setAttribute("aria-busy", String(pending));
      button.classList.toggle("hidden", !visible);
      const state = this._hass?.states?.[entityId];
      if (key === "stair_light") {
        const active = state?.state !== "unavailable" && state?.attributes?.stair_light_on === true;
        if (button.classList.contains("active") !== active) {
          button.classList.toggle("active", active);
          button.querySelector("ha-icon").setAttribute("icon",
            active ? "mdi:lightbulb-on" : "mdi:lightbulb-on-outline");
        }
      }
      button.disabled = !visible || !command || !this._hass?.callService || pending
        || state?.state === "unavailable";
    }
  }

  _label(key) {
    return c300xLocalize(this._hass, key);
  }

  _labelOrRaw(key) {
    return C300X_TRANSLATIONS.en[key] ? this._label(key) : key;
  }

  _readinessLabel(entity, normalized) {
    return this._label(c300xMediaReadinessLabelKey(entity, normalized));
  }

  _openRepairs() {
    globalThis.history?.pushState?.(null, "", "/config/repairs");
    globalThis.dispatchEvent?.(new Event("location-changed"));
  }
}

if (!customElements.get(C300X_CARD_TAG)) {
  customElements.define(C300X_CARD_TAG, C300XDoorbellCallCard);
}

// The Home Assistant card picker keeps the first window.customCards array:
// change that array in place and never assign a new one.
if (!Array.isArray(window.customCards)) {
  window.customCards = [];
}
const c300xCustomCards = window.customCards;
for (let index = c300xCustomCards.length - 1; index >= 0; index -= 1) {
  if (c300xCustomCards[index]?.type === C300X_CARD_TAG) {
    c300xCustomCards.splice(index, 1);
  }
}
c300xCustomCards.push({
  type: C300X_CARD_TAG,
  name: "BTicino Doorbell Call Card",
  preview: false,
  description: "Doorbell video and Home Call controls of the BTicino door station.",
  get documentationURL() {
    return c300xDocumentationUrlOfPage();
  },
  getEntitySuggestion: (hass, entityId) => C300XDoorbellCallCard.getEntitySuggestion(hass, entityId),
});
