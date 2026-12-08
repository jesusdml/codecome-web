// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// Settings → My account (everybody): password, two-step sign-in, other sessions.
import { html, useState } from "/static/js/lib.js";
import { QrCode } from "/static/js/components/QrCode.js";
import { Icon } from "/static/js/components/Icon.js";
import { api, post } from "/static/js/api.js";
import { t } from "/static/js/i18n.js";
import { AccountDialog, Modal, Field, Proof } from "/static/js/components/AccountDialog.js";

const put = (path, body) => api(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const copy = text => navigator.clipboard ? navigator.clipboard.writeText(text) : Promise.reject(new Error("no clipboard"));

// The codes are shown once: copy or save them before closing.
export function RecoveryCodes({ codes, onClose }) {
  const [saved, setSaved] = useState(false), [copied, setCopied] = useState(false);
  const text = codes.join("\n") + "\n";
  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url; a.download = "codecome-recovery-codes.txt"; a.click();
    URL.revokeObjectURL(url);
  };
  return html`<div class="modalbg"><div class="modal acct" role="dialog" aria-modal="true" aria-labelledby="recovery-title">
    <h3 id="recovery-title">${t("mfa.recovery_title")}</h3>
    <p class="small">${t("mfa.recovery_hint")}</p>
    <pre class="cmdline codes">${text}</pre>
    <div class="acctrow">
      <button type="button" class="btn small" onClick=${() => copy(text).then(() => setCopied(true)).catch(() => {})}>${copied ? t("mfa.copied") : t("mfa.copy")}</button>
      <button type="button" class="btn small" onClick=${download}>${t("mfa.download")}</button>
    </div>
    <label class="small check"><input type="checkbox" checked=${saved} onChange=${e => setSaved(e.target.checked)} /> ${t("mfa.saved_check")}</label>
    <div class="modalbtns"><button type="button" class="btn primary" disabled=${!saved} onClick=${onClose}>${t("mfa.done")}</button></div>
  </div></div>`;
}

// Password first; then the QR for the app and a code from it; then the recovery codes.
function Enrol({ onClose, onDone }) {
  const [v, setV] = useState({}), [key, setKey] = useState(null), [codes, setCodes] = useState(null);
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const set = (k, x) => setV(o => ({ ...o, [k]: x }));
  const submit = async e => {
    e.preventDefault(); setErr(""); setBusy(true);
    try {
      if (!key) setKey(await post("/api/account/mfa/start", { current_password: v.current_password }));
      else { setCodes((await post("/api/account/mfa/confirm", { code: v.code || "" })).recovery_codes); onDone(); }
    } catch (x) { setErr(x.message); set("code", ""); }
    setBusy(false);
  };
  if (codes) return html`<${RecoveryCodes} codes=${codes} onClose=${onClose} />`;
  return html`<${Modal} id="mfa-title" title=${t("mfa.title")} onClose=${onClose} onSubmit=${submit}>
    ${!key ? html`<${Proof} values=${v} set=${set} mfa=${false} />` : html`
      <p class="small">${t("mfa.scan")}</p>
      <${QrCode} text=${key.uri} label=${t("mfa.qr_label")} />
      <p class="small touchonly"><a href=${key.uri}>${t("mfa.open_app")}</a></p>
      <details class="small"><summary>${t("mfa.manual")}</summary>
        <div class="mut">${t("mfa.secret")}</div>
        <pre class="cmdline secret">${key.secret.replace(/(.{4})/g, "$1 ").trim()}</pre>
      </details>
      <${Field} label=${t("mfa.code")} type="text" value=${v.code || ""} required autofocus autocomplete="one-time-code"
        inputmode="numeric" maxlength="10" onInput=${x => set("code", x)} />`}
    ${err && html`<div class="c-bad small" role="alert">${err}</div>`}
    <div class="modalbtns">
      <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.cancel")}</button>
      <button class="btn primary" disabled=${busy}>${t("form.continue")}</button>
    </div>
  </${Modal}>`;
}

export function AccountCard({ me, onDone }) {
  const [dialog, setDialog] = useState(null), [codes, setCodes] = useState(null);
  const [done, setDone] = useState(""), [err, setErr] = useState("");
  const close = () => setDialog(null);
  const said = text => { setDone(text); setErr(""); onDone(); };
  const others = async () => {
    try { const r = await post("/api/account/sessions/revoke-others"); said(t("account.revoked", { n: r.closed })); }
    catch (x) { setErr(x.message); }
  };
  return html`
    <div class="acctgrid">
      <section class="learn">
        <h3><${Icon} name="lock" /> ${t("account.password_title")}</h3>
        <p class="small mut">${t("account.password_hint")}</p>
        <button type="button" class="btn" onClick=${() => setDialog("password")}>${t("account.password")}</button>
      </section>
      <section class="learn">
        <h3><${Icon} name="shield" /> ${t("account.two_step")} <span class=${"chip " + (me.mfa ? "c-ok" : "c-warn")}>${me.mfa ? t("account.on") : t("account.off")}</span></h3>
        <p class="small mut">${me.mfa ? t("account.mfa_on", { n: me.recovery_left }) : t("account.mfa_off")}</p>
        <div class="acctrow">
          ${me.mfa
            ? html`<button type="button" class="btn" onClick=${() => setDialog("recovery")}>${t("account.recovery_new")}</button>
              <button type="button" class="btn danger outline" onClick=${() => setDialog("disable")}>${t("account.mfa_disable")}</button>`
            : html`<button type="button" class="btn primary" onClick=${() => setDialog("enrol")}>${t("account.mfa_enable")}</button>`}
        </div>
      </section>
      <section class="learn">
        <h3><${Icon} name="clock" /> ${t("account.sessions")}</h3>
        <p class="small mut">${me.sessions > 1 ? t("account.sessions_open", { n: me.sessions - 1 }) : t("account.sessions_only")}</p>
        <button type="button" class="btn" onClick=${others}>${t("account.revoke_others")}</button>
      </section>
    </div>
    ${done && html`<div class="c-ok small" role="status">${done}</div>`}
    ${err && html`<div class="c-bad small" role="alert">${err}</div>`}
    ${dialog === "password" && html`<${AccountDialog} title=${t("account.password")} mfa=${me.mfa} submit=${t("account.password")}
      fields=${[{ key: "password", label: t("form.new_password"), repeat: true }]} onClose=${close}
      run=${async b => { await put("/api/account/password", b); said(t("account.password_changed")); }} />`}
    ${dialog === "enrol" && html`<${Enrol} onClose=${close} onDone=${() => said("")} />`}
    ${dialog === "disable" && html`<${AccountDialog} title=${t("account.mfa_disable")} mfa=${true} danger=${true} submit=${t("account.mfa_disable")}
      onClose=${close} run=${async b => { await post("/api/account/mfa/disable", b); said(t("account.mfa_disabled")); }} />`}
    ${dialog === "recovery" && html`<${AccountDialog} title=${t("account.recovery_new")} hint=${t("account.recovery_hint")} mfa=${true}
      submit=${t("account.recovery_new")} onClose=${close}
      run=${async b => { setCodes((await post("/api/account/mfa/recovery", b)).recovery_codes); }} />`}
    ${codes && html`<${RecoveryCodes} codes=${codes} onClose=${() => { setCodes(null); said(""); }} />`}`;
}
