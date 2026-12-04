// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// Asked before a launch when the phase has no available model, or its last run failed (user,
// 2026-12-04): a phase is always launched with a model chosen for it, never with a fallback.
import { html, useState, useEffect } from "/static/js/lib.js";
import { api, post } from "/static/js/api.js";
import { t } from "/static/js/i18n.js";
import { profileName, launchError } from "/static/js/format.js";

export function ModelAsk({ ask, onClose }) {
  const { action, finding, phase, title, profile, current, failed } = ask;
  const [st, setSt] = useState(null), [pick, setPick] = useState("");
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  useEffect(() => {
    api("/api/settings").then(d => {
      setSt(d);
      if (offered(d).some(m => combo(m) === current)) setPick(current);
    }).catch(x => setErr(x.message));
    const esc = e => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  const combo = m => m.provider_id + "/" + m.model;
  const offered = d => (d.enabled_models || []).filter(m => m.launchable !== false && (m.kind !== "mock" || combo(m) === current));
  const available = st && offered(st).some(m => combo(m) === current);
  const go = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    try {
      if (st.can_edit && pick !== current) {
        await api(`/api/settings/profiles/${encodeURIComponent(profile)}/phases/${phase}`, { method: "PUT",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ model: pick }) });
      }
      await post("/api/jobs", { action, finding });
      onClose();
    } catch (x) { setErr(launchError(x)); setBusy(false); }
  };
  const blocked = st && !st.can_edit && !available;
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <form class="modal" role="dialog" aria-modal="true" aria-labelledby="ask-title" onSubmit=${go}>
      <h3 id="ask-title">${t("model.ask_title", { phase: title })}</h3>
      <p class="small">${blocked ? t("model.ask_admin")
        : t(failed && available ? "model.ask_failed" : "model.ask_missing", { profile: profileName(profile) })}</p>
      ${st && st.can_edit && html`<label class="small">${t("model.label")}
        <select value=${pick} onChange=${e => setPick(e.target.value)}>
          <option value="">${t("settings.none")}</option>
          ${offered(st).map(m => html`<option value=${combo(m)}>${m.provider_label} / ${m.label}${m.kind === "local" ? " ⚠" : ""}</option>`)}
        </select></label>`}
      ${err && html`<div class="c-bad small">${err}</div>`}
      <div class="modalbtns">
        <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.cancel")}</button>
        ${!blocked && html`<button class="btn primary" disabled=${busy || !st || (st.can_edit ? !pick : !available)}>${t("card.launch")}</button>`}
      </div>
    </form>
  </div>`;
}
