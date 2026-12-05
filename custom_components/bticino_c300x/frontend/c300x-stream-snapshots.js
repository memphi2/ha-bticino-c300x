import { archiveRefusal, fetchHistory, scopedHistoryItems, scopeQuery } from "./c300x-media-history.js?v=5b82770c3e79fb4b";

async function waitForBusyPreview(seconds, signal) {
  if (seconds === "0" || signal.aborted) return;
  await new Promise(resolve => {
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, Number(seconds) * 1000);
    signal.addEventListener("abort", done, {once: true});
  });
}

// Snapshot metadata triggers a read; the archive still proves the source.
export class C300XStreamSnapshots {
  constructor({ getHass, showPreview, onRefused }) {
    this.getHass = getHass;
    this.showPreview = showPreview;
    this.onRefused = onRefused;
    this.previewKey = "";
    this.url = "";
  }

  update({ entryId, scope, stationPreview = false, attributes = {} }) {
    const hass = this.getHass();
    const capturedAt = attributes.stream_snapshots === true && attributes.snapshot_latest ? Number(attributes.snapshot_captured_at) : 0;
    const station = stationPreview === true && capturedAt > 0;
    const query = station ? "station-latest" : scopeQuery(scope);
    const retention = Math.min(365, Math.max(1, Number(attributes.snapshot_retention_days) || 14));
    const expires = capturedAt * 1000 + retention * 86400000;
    const key = entryId && query && capturedAt > 0 && Number.isFinite(expires) && expires > Date.now()
      ? JSON.stringify([entryId, query, attributes.snapshot_latest, capturedAt, expires,
        hass?.user?.id, hass?.user?.is_admin, hass?.user?.is_owner]) : "";
    if (key === this.previewKey && (!key || this.auth === hass?.auth && this.connection === hass?.connection)) return;

    this.clearPreview(false);
    // Commit the new key before notifying the card, which can render synchronously.
    this.previewKey = key;
    this.auth = hass?.auth;
    this.connection = hass?.connection;
    this.showPreview("", 0);
    if (!key || this.previewKey !== key) return;
    void this.loadPreview(hass, entryId, query, retention, key, {station, capturedAt, expires, id: attributes.snapshot_latest});
  }

  expireAt(key, expires) {
    // Long retention periods exceed the browser timer limit. Expiration is
    // entirely local and never fetches another image.
    const expire = () => {
      if (this.previewKey !== key) return;
      if (expires <= Date.now()) this.clearPreview();
      else this.expiryTimer = setTimeout(expire, Math.min(expires - Date.now(), 2147483647));
    };
    expire();
  }

  async loadPreview(hass, entryId, query, retention, key, preview) {
    const controller = new AbortController();
    this.previewAbort = controller;
    const timeout = setTimeout(() => controller.abort(), 10000);
    controller.signal.addEventListener("abort", () => clearTimeout(timeout), { once: true });
    try {
      const current = () => !controller.signal.aborted && this.previewKey === key;
      let retried = false;
      const fetchScoped = async item => {
        const fetch = () => fetchHistory(hass, entryId, query, item, controller.signal);
        try {
          return await fetch();
        } catch (error) {
          if (retried || error?.status !== 429 || !/^[012]$/.test(error.retryAfter) || !current()) throw error;
          retried = true;
          await waitForBusyPreview(error.retryAfter, controller.signal);
          if (!current() || preview.expires <= Date.now()) throw error;
          return fetch();
        }
      };
      if (preview.station) {
        const url = `/api/bticino_c300x/snapshots/${encodeURIComponent(entryId)}/latest`;
        const response = await hass.fetchWithAuth(url, {signal: controller.signal});
        if (!response.ok || response.headers.get("Content-Type")?.split(";")[0] !== "image/jpeg"
          || response.headers.get("X-Bticino-Snapshot-Id") !== preview.id) return;
        const blob = await response.blob();
        if (!current() || preview.expires <= Date.now()) return;
        this.url = URL.createObjectURL(blob);
        this.showPreview(this.url, preview.capturedAt);
        this.expireAt(key, preview.expires);
        return;
      }
      const list = await fetchScoped(null);
      const items = scopedHistoryItems(JSON.parse(await list.text()), query);
      const image = items.find(item => item.kind === "image");
      if (!current() || !image) return;
      const expires = Math.min(image.expires_at, image.at + retention * 86400) * 1000;
      if (expires <= Date.now()) return;
      const blob = await fetchScoped(image);
      if (!current() || expires <= Date.now()) return;
      this.url = URL.createObjectURL(blob);
      this.showPreview(this.url, image.at);
      this.expireAt(key, expires);
    } catch (error) {
      if (!controller.signal.aborted && this.previewKey === key && error?.status !== 429
        && archiveRefusal(error)) this.onRefused?.();
    } finally {
      clearTimeout(timeout);
    }
  }

  clearPreview(notify = true, keepKey = false) {
    this.previewAbort?.abort();
    this.previewAbort = null;
    clearTimeout(this.expiryTimer);
    this.expiryTimer = null;
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = "";
    if (!keepKey) this.previewKey = "";
    if (notify) this.showPreview("", 0);
  }

  dispose() {
    this.clearPreview();
  }
}
