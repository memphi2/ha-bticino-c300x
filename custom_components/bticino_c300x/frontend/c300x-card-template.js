export const C300X_DOORBELL_CARD_TEMPLATE = `
      <style>
        :host {
          display: block;
          height: auto;
          container-type: inline-size;
        }
        dialog.window {
          display: block;
          position: static;
          width: auto;
          height: auto;
          max-width: none;
          max-height: none;
          margin: 0;
          padding: 0;
          border: 0;
          background: none;
          color: inherit;
          overflow: visible;
        }
        dialog.window[open] {
          position: fixed;
          inset: 0;
          margin: auto;
          --dialog-ratio: var(--c300x-fixed-picture-ratio, var(--c300x-picture-ratio, 800 / 480));
          width: min(96vw, 1280px, calc((94vh - 64px) * var(--dialog-ratio)));
          height: fit-content;
          max-height: 94vh;
          container-type: inline-size;
        }
        dialog.window::backdrop { background: rgb(0 0 0 / .72); }
        dialog.window[open]:has(.snapshot-preview:not([hidden])) {
          --dialog-ratio: var(--snapshot-ratio, var(--c300x-picture-ratio, 5 / 3));
        }
        ha-card {
          overflow: hidden;
          height: auto;
          display: flex;
          flex-direction: column;
        }
        ha-card:has(> .body:not(.doorstation)) { min-height: 104px; }
        .media {
          position: relative;
          width: 100%;
          flex: 0 0 auto;
          aspect-ratio: var(--c300x-fixed-picture-ratio, var(--c300x-picture-ratio, 800 / 480));
          background: #111;
          min-height: 0;
        }
        c300x-media-controls {
          position: absolute;
          inset: 0;
          z-index: 1;
        }
        ha-card:fullscreen {
          width: 100%;
          height: 100%;
          border-radius: 0;
          background: var(--card-background-color, #fff);
        }
        ha-card:fullscreen .media { flex: 1 1 0; aspect-ratio: auto; }
        video {
          position: absolute;
          inset: 0;
          width: 100%;
          height: 100%;
          object-fit: contain;
          display: block;
          background: #111;
        }
        .remote-audio {
          position: absolute;
          width: 1px;
          height: 1px;
          opacity: 0;
          pointer-events: none;
        }
        .transition-video {
          position: absolute;
          width: 1px;
          height: 1px;
          opacity: 0;
          pointer-events: none;
        }
        .empty {
          position: absolute;
          inset: 0;
          display: flex;
          align-items: center;
          justify-content: center;
          color: var(--secondary-text-color);
          font-size: 14px;
          pointer-events: none;
        }
        .snapshot-preview {
          position: absolute;
          inset: 0;
          width: 100%;
          height: 100%;
          object-fit: contain;
          pointer-events: none;
          /* Over a player that still connects, under the controls that follow. */
          z-index: 1;
        }
        /* Ring video can have a different shape from the saved picture. */
        ha-card:not(:fullscreen) .media:has(> .snapshot-preview:not([hidden])) {
          aspect-ratio: var(--snapshot-ratio, var(--c300x-picture-ratio, 5 / 3));
        }
        dialog.window[open] ha-card:not(:fullscreen) .media:has(> .snapshot-preview:not([hidden])) {
          aspect-ratio: var(--dialog-ratio);
        }
        [hidden] { display: none !important; }
        .body {
          min-height: 48px;
          padding: 4px 16px;
          display: grid;
          grid-template-columns: auto minmax(0, 1fr) auto;
          grid-template-areas: "controls text devices";
          align-items: center;
          flex: 0 0 auto;
          gap: 8px;
        }
        .row-actions {
          grid-area: controls;
          display: flex;
          align-items: center;
          gap: 8px;
        }
        .row-action,
        .home-action,
        .device-action,
        .mic-action {
          display: flex;
          align-items: center;
          justify-content: center;
          width: 40px;
          height: 40px;
          margin: 0;
          padding: 0;
          border: 0;
          color: var(--state-icon-color);
          background: color-mix(in srgb, var(--state-icon-color) 14%, transparent);
          flex: 0 0 auto;
          --mdc-icon-size: 24px;
          border-radius: 50%;
          cursor: pointer;
          font: inherit;
          transition: background-color 140ms ease, color 140ms ease, transform 140ms ease;
        }
        .device-actions {
          grid-area: devices;
          display: flex;
          gap: 8px;
          justify-self: end;
        }
        .device-action:disabled {
          color: var(--disabled-text-color);
          cursor: default;
        }
        .device-action[aria-busy="true"] {
          color: var(--primary-color);
        }
        .light-action.active:not(:disabled) {
          color: var(--state-light-active-color, var(--primary-color));
        }
        .row-action.active {
          color: var(--primary-color);
          background: color-mix(in srgb, var(--primary-color) 18%, transparent);
        }
        .home-action.hidden,
        .device-action.hidden, .details-action[hidden], .row-action[hidden],
        .device-actions.hidden {
          display: none;
        }
        .home-action.active {
          color: var(--primary-color);
          background: color-mix(in srgb, var(--primary-color) 18%, transparent);
        }
        .home-action.dialing {
          color: var(--warning-color, var(--primary-color));
          background: color-mix(in srgb, var(--warning-color, var(--primary-color)) 20%, transparent);
          animation: c300x-ring 900ms ease-in-out infinite;
        }
        .home-action.blocked {
          color: var(--disabled-text-color);
          background: color-mix(in srgb, var(--disabled-text-color) 14%, transparent);
          cursor: default;
        }
        .row-action.dialing,
        .row-action.answerable {
          color: var(--warning-color, var(--primary-color));
          background: color-mix(in srgb, var(--warning-color, var(--primary-color)) 20%, transparent);
          animation: c300x-ring 900ms ease-in-out infinite, c300x-answer-glow 1400ms ease-in-out infinite;
        }
        .row-action.recording {
          position: relative;
          color: var(--error-color);
          background: color-mix(in srgb, var(--error-color) 18%, transparent);
          animation: c300x-record-breathe 1300ms ease-in-out infinite;
        }
        .row-action.blocked {
          color: var(--disabled-text-color);
          background: color-mix(in srgb, var(--disabled-text-color) 14%, transparent);
          cursor: default;
        }
        .row-action.recording::after {
          content: "";
          position: absolute;
          top: 7px;
          right: 7px;
          width: 8px;
          height: 8px;
          border-radius: 50%;
          background: var(--error-color);
          box-shadow: 0 0 0 0 color-mix(in srgb, var(--error-color) 45%, transparent);
          animation: c300x-record-dot 1100ms ease-out infinite;
        }
        @keyframes c300x-ring {
          0%, 100% { transform: rotate(0deg) scale(1); }
          18% { transform: rotate(-12deg) scale(1.03); }
          36% { transform: rotate(10deg) scale(1.03); }
          54% { transform: rotate(-7deg) scale(1.02); }
          72% { transform: rotate(5deg) scale(1.01); }
        }
        @keyframes c300x-answer-glow {
          0%, 100% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--warning-color, var(--primary-color)) 0%, transparent); }
          45% { box-shadow: 0 0 0 8px color-mix(in srgb, var(--warning-color, var(--primary-color)) 18%, transparent); }
        }
        @keyframes c300x-record-breathe {
          0%, 100% { transform: scale(1); }
          50% { transform: scale(1.05); }
        }
        @keyframes c300x-record-dot {
          0% { opacity: 1; box-shadow: 0 0 0 0 color-mix(in srgb, var(--error-color) 45%, transparent); }
          100% { opacity: .35; box-shadow: 0 0 0 8px color-mix(in srgb, var(--error-color) 0%, transparent); }
        }
        .row-action:focus-visible,
        .device-action:focus-visible {
          outline: 2px solid var(--primary-color);
          outline-offset: 2px;
        }
        .mic-action {
          width: 36px;
          height: 36px;
          --mdc-icon-size: 22px;
        }
        .mic-action.muted {
          color: var(--warning-color, var(--primary-color));
          background: color-mix(in srgb, var(--warning-color, var(--primary-color)) 18%, transparent);
        }
        .mic-action.hidden {
          display: none;
        }
        .mic-action:focus-visible {
          outline: 2px solid var(--primary-color);
          outline-offset: 2px;
        }
        .action-icon {
          display: flex;
        }
        .entity-text {
          grid-area: text;
          min-width: 0;
        }
        .title {
          font-size: 14px;
          font-weight: 400;
          line-height: 20px;
          color: var(--primary-text-color);
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
        .status-line {
          display: flex;
          align-items: center;
          gap: 8px;
          min-width: 0;
          min-height: 18px;
        }
        .secondary {
          flex: 0 1 auto;
          min-width: 0;
          color: var(--secondary-text-color);
          font-size: 13px;
          line-height: 18px;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
        .secondary.error,
        .secondary.notice {
          flex: 1 1 auto;
          min-width: 0;
          display: -webkit-box;
          -webkit-box-orient: vertical;
          -webkit-line-clamp: 2;
          white-space: normal;
          overflow-wrap: break-word;
          /* Title 20px + two 14px lines fill the footer's 48px: a message never resizes the card. */
          line-height: 14px;
        }
        .status-line:has(.secondary.error, .secondary.notice) .readiness-text {
          display: none;
        }
        .secondary.error {
          color: var(--error-color);
        }
        .secondary.notice {
          color: var(--warning-color, var(--secondary-text-color));
        }
        .readiness {
          display: inline-flex;
          align-items: center;
          gap: 4px;
          flex: 0 100 auto;
          min-width: 16px;
          min-height: 18px;
          color: var(--secondary-text-color);
          font-size: 12px;
          line-height: 16px;
          cursor: default;
        }
        .readiness.actionable {
          cursor: pointer;
        }
        .readiness.actionable:focus-visible {
          outline: 2px solid var(--primary-color);
          outline-offset: 2px;
        }
        .readiness.hidden {
          display: none;
        }
        .readiness.ready {
          color: var(--success-color, #43a047);
        }
        .readiness.warning {
          color: var(--warning-color, #f9a825);
        }
        .readiness.blocked,
        .readiness.unavailable {
          color: var(--error-color);
        }
        .readiness-icon {
          --mdc-icon-size: 16px;
          flex: 0 0 auto;
        }
        .readiness-text {
          min-width: 0;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
        .quick-replies {
          display: flex;
          flex-wrap: wrap;
          gap: 8px;
          padding: 8px 16px 0;
        }
        .quick-replies[hidden] {
          display: none;
        }
        .quick-reply {
          max-width: 100%;
          min-height: 32px;
          padding: 4px 12px;
          border: 1px solid var(--divider-color, rgba(127, 127, 127, .4));
          border-radius: 16px;
          background: none;
          color: var(--primary-text-color);
          font: inherit;
          font-size: 14px;
          line-height: 20px;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
          cursor: pointer;
        }
        .quick-reply:focus-visible {
          outline: 2px solid var(--primary-color);
          outline-offset: 2px;
        }
        .quick-reply:disabled {
          opacity: .5;
          cursor: default;
        }
        .event-history {
          flex: 0 0 auto;
          border-top: 1px solid var(--divider-color, rgba(127, 127, 127, .4));
          padding: 8px 16px;
          font-size: 14px;
        }
        dialog.window[open] .event-history,
        ha-card:fullscreen .event-history {
          display: none;
        }
        .event-history summary {
          cursor: pointer;
          font-weight: 500;
          line-height: 24px;
        }
        .event-history ol {
          list-style: none;
          margin: 4px 0 0;
          padding: 0;
          max-height: 240px;
          overflow: auto;
        }
        .event-history li {
          display: grid;
          grid-template-columns: auto minmax(0, 1fr);
          gap: 2px 12px;
          padding: 6px 0;
        }
        .event-history time,
        .event-history small {
          color: var(--secondary-text-color);
          font-variant-numeric: tabular-nums;
        }
        .event-history small {
          grid-column: 2;
          overflow-wrap: anywhere;
        }
        @container (max-width: 420px) {
          .quick-replies {
            padding-inline: 12px;
            gap: 6px;
          }
          .event-history {
            padding-inline: 12px;
          }
          .body {
            padding-inline: 12px;
            gap: 6px;
          }
          .row-actions,
          .device-actions {
            gap: 6px;
          }
          .row-action,
          .home-action,
          .device-action,
          .mic-action {
            width: 36px;
            height: 36px;
            --mdc-icon-size: 22px;
          }
        }
        @container (max-width: 280px) {
          .body {
            padding-inline: 8px;
          }
          .row-actions,
          .device-actions {
            gap: 4px;
          }
          .row-action,
          .home-action,
          .device-action,
          .mic-action {
            width: 32px;
            height: 32px;
            --mdc-icon-size: 20px;
          }
        }
        @container (max-width: 239px) {
          .body {
            grid-template-columns: minmax(0, 1fr) auto;
            grid-template-areas: "text text" "controls devices";
            row-gap: 4px;
          }
          .entity-text {
            min-height: 48px;
            display: flex;
            flex-direction: column;
            justify-content: center;
          }
        }
        @container (max-width: 199px) {
          .body.doorstation:has(.mic-action:not(.hidden)) {
            grid-template-areas: "text text" "controls controls" "devices devices";
          }
        }
        .session-panel { padding: 16px; gap: 12px; overflow-wrap: anywhere; }
        .session-panel h2 { margin: 0; font-size: 18px; font-weight: 500; }
        .session-panel dl { margin: 0; display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); gap: 6px 12px; }
        .session-panel dt { color: var(--secondary-text-color); }
        .session-panel dd { margin: 0; text-align: end; }
        .session-panel dl + h3 { margin: 0; padding-top: 12px; border-top: 1px solid var(--divider-color); font-size: 15px; }
      </style>
      <dialog class="window" role="none">
      <ha-card>
        <audio class="remote-audio" autoplay playsinline></audio>
        <div class="media">
          <video playsinline autoplay></video>
          <video class="transition-video" playsinline autoplay></video>
          <div class="empty"></div>
          <img class="snapshot-preview" alt="" hidden>
          <c300x-media-controls></c300x-media-controls>
          <c300x-picture-controls hidden></c300x-picture-controls>
        </div>
        <div class="quick-replies" hidden></div>
        <div class="body">
          <div class="row-actions">
            <button class="device-action details-action" type="button" disabled hidden>
              <ha-icon icon="mdi:information-outline"></ha-icon>
            </button>
            <button class="row-action" type="button">
              <ha-icon class="action-icon" icon="mdi:phone"></ha-icon>
            </button>
            <button class="home-action hidden" type="button">
              <ha-icon class="home-action-icon" icon="mdi:phone"></ha-icon>
            </button>
            <button class="mic-action hidden" type="button">
              <ha-icon class="mic-icon" icon="mdi:microphone"></ha-icon>
            </button>
          </div>
          <div class="entity-text">
            <div class="title"></div>
            <div class="status-line">
              <div class="secondary"></div>
              <div class="readiness hidden">
                <ha-icon class="readiness-icon" icon="mdi:check-circle"></ha-icon>
                <span class="readiness-text"></span>
              </div>
            </div>
          </div>
          <div class="device-actions">
            <button class="device-action door-action" type="button" disabled>
              <ha-icon icon="mdi:door-open"></ha-icon>
            </button>
            <button class="device-action light-action" type="button" disabled>
              <ha-icon icon="mdi:lightbulb-on-outline"></ha-icon>
            </button>
            <button class="device-action assigned-actuator hidden" type="button" disabled>
              <ha-icon icon="mdi:electric-switch"></ha-icon>
            </button>
          </div>
        </div>
        <details class="event-history" hidden><summary></summary><ol></ol></details>
      </ha-card>
      </dialog>
      <ha-card class="session-panel" hidden></ha-card>
    `;
