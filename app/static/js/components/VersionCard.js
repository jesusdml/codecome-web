// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// Settings → Version (admins). Nothing is looked up until the button is pressed, and nothing is
// installed from here: "More information" shows what's new and the commands for whoever has root.
import { html, useState, useEffect } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { api, post, follow } from "/static/js/api.js";
import { t, errText } from "/static/js/i18n.js";
import { Markdown } from "/static/js/views/Report.js";

const scriptUrl = repo => `https://raw.githubusercontent.com/${repo}/main/get.sh`;

function UpdateDialog({ info, onClose }) {
  const url = scriptUrl(info.repository);
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <div class="modal wide" role="dialog" aria-modal="true" aria-labelledby="update-title">
      <h3 id="update-title">${t("version.whats_new", { version: info.latest })}</h3>
      <p class="small mut">${t("version.published", { date: info.published })} ·
        ${" "}<a href=${`https://github.com/${info.repository}/releases/tag/v${info.latest}`} target="_blank"
          rel="noopener noreferrer">${t("version.on_github")}</a></p>
      <div class="notesbox"><${Markdown} tree=${info.tree} /></div>
      <h4>${t("version.how")}</h4>
      <p class="small">${t("version.how_hint")}</p>
      <pre class="cmdline">curl -fsSL ${url} | sudo bash</pre>
      <p class="small">${t("version.how_look")}</p>
      <pre class="cmdline">${`curl -fsSLO ${url}\nless get.sh\nsudo bash get.sh`}</pre>
      <p class="small mut">${t("version.keeps")}</p>
      <div class="modalbtns"><button type="button" class="btn primary" onClick=${onClose}>${t("version.close")}</button></div>
    </div>
  </div>`;
}

export function VersionCard() {
  const [info, setInfo] = useState(null), [busy, setBusy] = useState(false);
  const [err, setErr] = useState(""), [open, setOpen] = useState(false);
  const load = async () => { try { setInfo(await api("/api/settings/update")); } catch (x) { setErr(x.message); } };
  useEffect(() => { load(); }, []);
  const check = async () => {
    setErr(""); setBusy(true);
    try {
      const r = await post("/api/settings/update/check", {});
      const job = await follow(r.id, 800);
      if (job.status === "done") await load();
      else setErr(job.error ? errText(job.error) : t("error.unknown"));
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  if (!info) return err ? html`<p class="c-bad small">${err}</p>` : null;
  const when = info.checked_at && new Date(info.checked_at * 1000).toLocaleString();
  return html`<section class="learn">
    <h3>${t("version.title")}</h3>
    <p>${t("about.version", { version: info.installed })}</p>
    ${info.newer
      ? html`<p><span class="tag ok">${t("version.available", { version: info.latest })}</span>
          ${" "}<button type="button" class="btn small primary" onClick=${() => setOpen(true)}>${t("version.more")}</button></p>`
      : info.latest && html`<p class="small">${t("version.current")}</p>`}
    ${when && html`<p class="small mut">${t("version.checked", { when })}</p>`}
    ${err && html`<div class="c-bad small">${err}</div>`}
    <button type="button" class="btn" disabled=${busy} onClick=${check}>
      <${Icon} name="search" /> ${busy ? t("version.checking") : t("version.check")}</button>
    <p class="small mut">${t("version.privacy")}</p>
    ${open && html`<${UpdateDialog} info=${info} onClose=${() => setOpen(false)} />`}
  </section>`;
}
