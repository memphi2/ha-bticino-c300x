import assert from "node:assert/strict";
import test from "node:test";

import {
  c300xCardViewModel,
  c300xDoorstationAction,
  c300xDoorstationStatusKey,
  c300xHomeCallStatusKey,
  c300xIsExternalDoorstationMedia,
  c300xMediaReadinessHasRepair,
  c300xMediaReadinessLabelKey,
} from "../../custom_components/bticino_c300x/frontend/c300x-state-model.js";
import {
  c300xRingLifecycleActive,
  c300xShouldResetRingPreviewSuppression,
} from "../../custom_components/bticino_c300x/frontend/c300x-ring-preview-state.js";

function entity({
  state = "idle",
  mediaState = "idle",
  primaryAction = "start_stream",
  attributes = {},
} = {}) {
  return {
    state,
    attributes: {
      media_state: mediaState,
      media_primary_action: primaryAction,
      ...attributes,
    },
  };
}

test("doorstation starts an idle stream", () => {
  assert.equal(
    c300xDoorstationAction({
      cameraEntity: entity(),
      active: false,
      doorbellAnswered: false,
      previewStarting: false,
      ringPreviewActive: false,
    }),
    "stream",
  );
  assert.equal(c300xDoorstationStatusKey(entity(), "stream", false), "idle");
});

test("forwarding warning is informative and has no repair action", () => {
  const readiness = {
    state: "warning",
    attributes: {
      forwarding_homeassistant: false,
      warnings: ["forwarding_homeassistant"],
      failed_checks: [],
    },
  };

  assert.equal(
    c300xMediaReadinessLabelKey(readiness, readiness.state),
    "media_forwarding_required",
  );
  assert.equal(c300xMediaReadinessHasRepair(readiness), false);
  // A station whose forwarding is not set up at all needs it as well.
  assert.equal(
    c300xMediaReadinessLabelKey(
      { state: "warning", attributes: { forwarding_homeassistant: false, warnings: ["forwarding_unprovisioned"] } },
      "warning",
    ),
    "media_forwarding_required",
  );
  assert.equal(
    c300xMediaReadinessLabelKey(
      { state: "warning", attributes: { warnings: ["forwarding_unknown"] } },
      "warning",
    ),
    "media_warning",
  );
  const blocked = {
    state: "blocked",
    attributes: {
      forwarding_homeassistant: false,
      warnings: ["forwarding_homeassistant"],
      failed_checks: ["firewall"],
    },
  };
  assert.equal(
    c300xMediaReadinessLabelKey(blocked, blocked.state),
    "media_blocked",
  );
  assert.equal(c300xMediaReadinessHasRepair(blocked), true);
  assert.equal(c300xMediaReadinessHasRepair({ state: "blocked" }), true);
  assert.equal(c300xMediaReadinessHasRepair({ state: "unavailable" }), true);
});

test("ring preview is answerable but not stoppable from passive browsers", () => {
  const cameraEntity = entity({
    mediaState: "ring_preview_active",
    primaryAction: "answer_ring",
  });
  assert.equal(
    c300xDoorstationAction({
      cameraEntity,
      active: true,
      doorbellAnswered: false,
      previewStarting: false,
      ringPreviewActive: true,
    }),
    "answer",
  );

  const passiveAfterAnswer = entity({
    mediaState: "ring_active",
    primaryAction: "stop_stream",
  });
  assert.equal(
    c300xDoorstationAction({
      cameraEntity: passiveAfterAnswer,
      active: true,
      doorbellAnswered: false,
      previewStarting: false,
      ringPreviewActive: true,
    }),
    "busy",
  );
});

test("on-demand streams stay stoppable from a card without local media", () => {
  // Leaving the page (or opening the card on a second device) tears down the
  // local stream while the agent keeps streaming. The stop control has to
  // survive that, otherwise the session can never be ended from the UI.
  const cameraEntity = entity({
    mediaState: "on_demand_active",
    primaryAction: "stop_stream",
  });
  assert.equal(
    c300xDoorstationAction({
      cameraEntity,
      active: false,
      doorbellAnswered: false,
      previewStarting: false,
      ringPreviewActive: false,
    }),
    "hang_up",
  );
  assert.equal(
    c300xDoorstationAction({
      cameraEntity,
      active: true,
      doorbellAnswered: false,
      previewStarting: false,
      ringPreviewActive: false,
    }),
    "hang_up",
  );
});

test("answered ring calls expose hangup only to the answering card", () => {
  const cameraEntity = entity({
    mediaState: "ring_active",
    primaryAction: "wait",
  });
  assert.equal(
    c300xDoorstationAction({
      cameraEntity,
      active: true,
      doorbellAnswered: true,
      previewStarting: false,
      ringPreviewActive: false,
    }),
    "hang_up",
  );
  assert.equal(
    c300xDoorstationAction({
      cameraEntity,
      active: true,
      doorbellAnswered: false,
      previewStarting: false,
      ringPreviewActive: true,
    }),
    "busy",
  );
});

test("external doorstation media is visible but not controllable", () => {
  const cameraEntity = entity({
    mediaState: "streaming",
    primaryAction: "unavailable",
    attributes: { external_media_active: true },
  });
  assert.equal(c300xIsExternalDoorstationMedia(cameraEntity), true);

  const view = c300xCardViewModel({
    cameraEntity,
    homeCallMode: false,
    active: false,
    startingCall: false,
    doorbellAnswered: false,
    previewStarting: false,
    ringPreviewActive: false,
  });
  assert.equal(view.action, "external_call");
  assert.equal(view.actionDisabled, true);
  assert.equal(view.actionBlocked, true);
});

test("home call model maps ringing and active states", () => {
  const ringing = entity({
    mediaState: "home_call_ringing",
    primaryAction: "wait",
  });
  const active = entity({
    mediaState: "home_call_active",
    primaryAction: "hangup",
  });

  assert.equal(c300xHomeCallStatusKey(ringing), "calling");
  assert.equal(c300xHomeCallStatusKey(active), "connected");

  const view = c300xCardViewModel({
    cameraEntity: ringing,
    homeCallMode: true,
    active: true,
    startingCall: false,
    doorbellAnswered: false,
    previewStarting: false,
    ringPreviewActive: false,
  });
  assert.equal(view.action, "hang_up");
  assert.equal(view.ringbackActive, true);
  assert.equal(view.showMedia, false);
});

test("missing or unavailable media disables starts without hiding hangup", () => {
  for (const cameraEntity of [undefined, entity({ state: "unknown" }), entity({ state: "unavailable" })]) {
    for (const homeCallMode of [false, true]) {
      const view = c300xCardViewModel({ cameraEntity, homeCallMode, active: false });
      assert.equal(view.actionDisabled, true);
      assert.equal(view.actionBlocked, true);
      const connected = c300xCardViewModel({ cameraEntity, homeCallMode, active: true, doorbellAnswered: true });
      assert.equal(connected.action, "hang_up");
      assert.equal(connected.actionDisabled, false);
    }
  }
});

test("ring preview suppression only resets at a new ring lifecycle", () => {
  assert.equal(c300xRingLifecycleActive("ring_pending"), true);
  assert.equal(c300xRingLifecycleActive("ring_hanging_up"), true);
  assert.equal(c300xRingLifecycleActive("idle"), false);
  assert.equal(c300xShouldResetRingPreviewSuppression("ring_pending", "idle"), true);
  assert.equal(
    c300xShouldResetRingPreviewSuppression("ring_preview_active", "ring_pending"),
    false,
  );
  assert.equal(c300xShouldResetRingPreviewSuppression("idle", "ring_hanging_up"), false);
});
