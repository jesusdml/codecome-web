// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// On the sample project, somebody with an assigned profile chooses at each launch: Mock (free) or
// their own profile (a real audit). Mock first, so that spending is always a deliberate click.
import { html, useState } from "/static/js/lib.js";
import { t } from "/static/js/i18n.js";
import { profileName } from "/static/js/format.js";
import { Modal } from "/static/js/components/AccountDialog.js";

export function SampleAsk({ title, warn, profile, run, onClose }) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const go = async own => {
    setErr(""); setBusy(true);
    try { await run(own); onClose(); }
    catch (x) { setErr(x.message); setBusy(false); }
  };
  return html`<${Modal} id="sample-ask" title=${title} onClose=${onClose} onSubmit=${e => { e.preventDefault(); go(false); }}>
    ${warn && html`<p class="small">${warn}</p>`}
    <p class="small">${t("sample.ask_text")}</p>
    ${err && html`<div class="c-bad small" role="alert">${err}</div>`}
    <div class="modalbtns">
      <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.cancel")}</button>
      <button type="button" class="btn" disabled=${busy} onClick=${() => go(true)}>${t("sample.ask_own", { name: profileName(profile) })}</button>
      <button class="btn primary" disabled=${busy}>${t("sample.ask_mock")}</button>
    </div>
  </${Modal}>`;
}
