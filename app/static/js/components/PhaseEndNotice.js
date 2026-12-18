// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState, useEffect } from "/static/js/lib.js";
import { api } from "/static/js/api.js";
import { t, has, errText } from "/static/js/i18n.js";
import { secs, usd } from "/static/js/format.js";

const FINAL = ["done", "failed", "cancelled", "interrupted"];
// Seen for real while auditing: this one finished phases that newer models had refused.
const LESS_BLOCKING = "claude-opus-4-8";
const seenKey = job => "notice-seen-" + job;
const dismissed = job => { try { return localStorage.getItem(seenKey(job)) === "1"; } catch (e) { return false; } };
const dismiss = job => { try { localStorage.setItem(seenKey(job), "1"); } catch (e) { /* private mode: won't persist */ } };

// Phase-end notice (docs/TODO.md, agreed 2026-11-28): built only from what already exists - job
// status, its error code, produced files, the real ledger cost of that job - never an invented
// figure. Remembered per job id (localStorage) so it does not come back after a reload; a retry
// (a new job for the same phase) gets its own notice since the key is the job id, not the phase.
// No "Launch next phase" button here (tried it, dropped it 2026-11-30): the next card right below
// already has its own Launch button, so a second one here was just a duplicate, not a shortcut.
export function PhaseEndNotice({ p, title, nextTitle, isLast }) {
  const last = p.last_run;
  const job = last && last.job;
  const [closed, setClosed] = useState(() => !job || dismissed(job));
  const [detail, setDetail] = useState(null);

  useEffect(() => { setClosed(!job || dismissed(job)); setDetail(null); }, [job]);

  useEffect(() => {
    if (!job || !last || !FINAL.includes(last.status) || closed) return;
    let alive = true;
    api(`/api/jobs/${job}`).then(d => { if (alive) setDetail(d.job); }).catch(() => {});
    return () => { alive = false; };
  }, [job, last && last.status, closed]);

  if (!job || !last || !FINAL.includes(last.status) || closed || !detail) return null;

  const close = () => { dismiss(job); setClosed(true); };
  const ok = detail.status === "done";
  const cancelled = detail.status === "cancelled";
  const produced = detail.produced ? detail.produced.length : null;

  return html`<div class=${"notice " + (ok ? "n-ok" : "n-bad")}>
    <div class="notice-body">
      ${ok ? html`
        <b>${t("notice.ok_title", { title })}</b>
        <div class="small">${t("notice.ok_stats", { time: secs(detail.elapsed || 0), cost: usd(detail.cost || 0),
          n: produced == null ? "—" : produced })}</div>
        <div class="small mut">${t("cost.estimate_note")}</div>
        ${!!detail.unpriced_steps && html`<div class="small">${t("dash.unpriced", { n: detail.unpriced_steps })}</div>`}
        ${isLast ? html`<div class="small">${t("hero.done")}</div>`
          : nextTitle && html`<div class="small">${t("notice.ok_next", { next: nextTitle })}</div>`}
      ` : html`
        <b>${t("notice.problem_title", { title })}</b>
        <div class="small">${cancelled ? t("notice.cancelled") : errText(detail.error)}</div>
        ${p.status === "done" && html`<div class="small">${t("notice.still_done")}</div>`}
        ${!cancelled && detail.error && has("error." + detail.error.code + ".hint")
          && html`<div class="small mut">${t("error." + detail.error.code + ".hint")}</div>`}
        ${!cancelled && detail.error && detail.error.code === "model_blocked"
          && !String((detail.error.params || {}).model).includes(LESS_BLOCKING)
          && html`<div class="small mut">${t("notice.blocked_suggest", { model: LESS_BLOCKING })}</div>`}
      `}
    </div>
    <div class="notice-actions">
      <button type="button" class="notice-close" aria-label=${t("notice.dismiss")} title=${t("notice.dismiss")} onClick=${close}>×</button>
    </div>
  </div>`;
}
