// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// One dialog for every account change: its own fields, then "your password" (and code).
import { html, useState, useEffect } from "/static/js/lib.js";
import { t } from "/static/js/i18n.js";

export function Modal({ id, title, onClose, onSubmit, children }) {
  useEffect(() => {
    const esc = e => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <form class="modal acct" role="dialog" aria-modal="true" aria-labelledby=${id} onSubmit=${onSubmit}>
      <h3 id=${id}>${title}</h3>
      ${children}
    </form>
  </div>`;
}

export function Field({ label, value, onInput, type = "password", autocomplete = "new-password", ...rest }) {
  return html`<label class="small">${label}<input type=${type} value=${value} autocomplete=${autocomplete}
    spellcheck="false" onInput=${e => onInput(e.target.value)} ...${rest} /></label>`;
}

export function Proof({ values, set, mfa, label }) {
  return html`<${Field} label=${label || t("form.your_password")} value=${values.current_password || ""} required
      autocomplete="current-password" onInput=${v => set("current_password", v)} />
    ${mfa && html`<${Field} label=${t("form.your_code")} type="text" value=${values.code || ""} required
      autocomplete="one-time-code" maxlength="32" onInput=${v => set("code", v)} />
      <p class="small mut">${t("form.code_hint")}</p>`}`;
}

// fields: [{key, label, type?, repeat?}] - "repeat" asks twice and must match.
export function AccountDialog({ title, hint, fields = [], mfa, submit, danger, confirmed, proofLabel, onClose, run }) {
  const [v, setV] = useState({}), [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const [expired, setExpired] = useState(false), skip = confirmed && !expired;  // proved a moment ago
  const set = (k, x) => setV(o => ({ ...o, [k]: x }));
  const onSubmit = async e => {
    e.preventDefault();
    if (fields.some(f => f.repeat && v[f.key] !== v[f.key + "_again"])) { setErr(t("form.mismatch")); return; }
    setErr(""); setBusy(true);
    const body = skip ? {} : { current_password: v.current_password, code: v.code || null };
    fields.forEach(f => { body[f.key] = f.type === "checkbox" ? !!v[f.key] : v[f.key] || ""; });
    try { await run(body); onClose(); }
    catch (x) {
      if (x.detail && x.detail.code === "reauth_needed") setExpired(true);
      setErr(x.message); set("code", ""); setBusy(false);
    }
  };
  return html`<${Modal} id="account-dialog" title=${title} onClose=${onClose} onSubmit=${onSubmit}>
    ${hint && html`<p class="small mut">${hint}</p>`}
    ${fields.map(f => f.type === "checkbox"
      ? html`<label class="small check"><input type="checkbox" checked=${!!v[f.key]} onChange=${e => set(f.key, e.target.checked)} /> ${f.label}</label>`
      : html`<${Field} label=${f.label} type=${f.type || "password"} value=${v[f.key] || ""} required
          autocomplete=${f.type === "text" ? "off" : "new-password"} onInput=${x => set(f.key, x)} />
        ${f.repeat && html`<${Field} label=${t("form.repeat_password")} value=${v[f.key + "_again"] || ""} required
          onInput=${x => set(f.key + "_again", x)} />`}`)}
    ${skip ? html`<p class="small mut">${t("form.confirmed")}</p>` : html`<${Proof} values=${v} set=${set} mfa=${mfa} label=${proofLabel} />`}
    ${err && html`<div class="c-bad small" role="alert">${err}</div>`}
    <div class="modalbtns">
      <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.cancel")}</button>
      <button class=${"btn " + (danger ? "danger outline" : "primary")} disabled=${busy}>${submit}</button>
    </div>
  </${Modal}>`;
}
