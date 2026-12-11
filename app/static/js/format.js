// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html } from "/static/js/lib.js";
import { t, has } from "/static/js/i18n.js";

export const STATUSES = ["PENDING", "CONFIRMED", "EXPLOITED", "REJECTED", "DUPLICATE"];
const JSTATUS = { queued: "mut", running: "info", done: "ok", failed: "bad", cancelled: "mut", interrupted: "warn" };
export const LSTATE = { generating: "ok", working: "ok", waiting_model: "info", quiet: "mut", retrying: "warn", stalled: "bad", stopping: "warn", finished: "mut" };

export const secs = s => {
  s = Math.round(s);
  if (s < 60) return t("dur.s", { s });
  if (s < 3600) return t("dur.ms", { m: Math.floor(s / 60), s: String(s % 60).padStart(2, "0") });
  return t("dur.hm", { h: Math.floor(s / 3600), m: String(Math.floor(s % 3600 / 60)).padStart(2, "0") });
};
export const usd = n => n >= 100 ? "$" + Math.round(n) : n >= 1 ? "$" + n.toFixed(2) : "$" + n.toFixed(3);
export const mb = b => (b / 1048576).toFixed(0) + " MB";
export const rate = b => b > 1048576 ? (b / 1048576).toFixed(1) + " MB/s" : (b / 1024).toFixed(0) + " KB/s";
export const chip = (txt, cls) => html`<span class=${"chip c-" + cls}>${txt}</span>`;
export const phaseName = a => has("phase." + a) ? t("phase." + a) : a;
export const profileName = n => has("profile." + n) ? t("profile." + n) : (n || "—");
export const jstatus = s => chip(has("jstatus." + s) ? t("jstatus." + s) : s, JSTATUS[s] || "mut");

// Live-state explanation shared by the job list and the pulse.
export function reasonText(l) {
  const p = l.params || {};
  let s = has("reason." + l.state) ? t("reason." + l.state, p) : l.state;
  if (l.state === "retrying" && p.attempt != null) s += " — " + t("reason.retry_detail", p);
  return s;
}

// A 409 launch_blocked carries the reasons: show the first one instead of a bare "blocked".
export function launchError(e) {
  const r = e && e.detail && e.detail.code === "launch_blocked" && (e.detail.params.reasons || [])[0];
  if (!r) return e.message;
  const p = { ...r.params };
  if (r.code === "gate_unavailable") p.reason = t("reason.gate_unavailable." + p.reason);
  return has("reason." + r.code) ? t("reason." + r.code, p) : e.message;
}

// Token counts the way the Settings page says them: 262144 -> "256K", 98304 -> "96K", odd ones "≈98K".
export function tok(n) {
  n = Number(n) || 0;
  if (n >= 1048576 && n % 1048576 === 0) return (n / 1048576) + "M";
  if (n >= 1024 && n % 1024 === 0) return (n / 1024) + "K";
  return n >= 1024 ? "≈" + Math.round(n / 1024) + "K" : String(n);
}
// What a local model really gets as output: the server never allows more than half the context.
export function effOut(m) {
  const set = m.output || 4096, cap = Math.floor((m.context || 65536) / 2);
  return { value: Math.min(set, cap), capped: set > cap, set };
}
