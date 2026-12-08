// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState, useEffect } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { api, post } from "/static/js/api.js";
import { t, has, errText } from "/static/js/i18n.js";
import { usePoll } from "/static/js/poll.js";
import { chip } from "/static/js/format.js";
import { SampleAsk } from "/static/js/components/SampleAsk.js";

// Detection rules of one finding. Everything shown here was written by a model: plain text only.
const CLS = { tested: "ok", failed: "bad", untested: "warn", not_applicable: "mut" };
const ACTIVE = ["queued", "running"];
const word = (key, params, fallback) => has(key) ? t(key, params) : fallback;

function RuleLine({ r }) {
  const why = r.reason && word("detect.why." + r.reason, { n: r.false_count }, r.reason);
  return html`<li>${chip(t("detect.status." + r.status), CLS[r.status])} <span class="mono">${r.name}</span>
    ${why && html` <span class="small">${why}</span>`}
    ${r.false_hits.length > 0 && html`<div class="small mut mono">${r.false_hits.join(", ")}${r.false_count > r.false_hits.length ? ", …" : ""}</div>`}</li>`;
}

function Result({ id, r }) {
  return html`
    <p>${chip(t("detect.status." + r.status), CLS[r.status])} <span>${t("detect.means." + r.status, { n: r.clean_files, s: r.samples.length })}</span></p>
    ${r.error && html`<p class="c-bad small">${word("detect.why." + r.error, {}, r.error)}${r.detail ? " — " + r.detail : ""}</p>`}
    ${r.rules.length > 0 && html`<ul class="detrules">${r.rules.map(x => html`<${RuleLine} r=${x} />`)}</ul>`}
    ${r.samples.length > 0 && html`<p class="small mut">${t("detect.samples")} <span class="mono">${r.samples.join(", ")}</span></p>`}
    ${r.skipped_files > 0 && html`<p class="small c-warn">${t("detect.skipped", { n: r.skipped_files })}</p>`}
    ${r.reason && html`<p class="small"><b>${t("detect.model_says")}</b> ${r.reason}</p>`}
    ${r.source && html`<details><summary>${t("detect.show")}</summary><pre class="rulesrc">${r.source}</pre></details>
      <p><a class="btn small" href=${`/api/findings/${encodeURIComponent(id)}/detections/rules.yar`} download><${Icon} name="download" /> ${t("detect.download")}</a></p>`}
    <p class="small mut">${t("detect.made", { model: r.model || "—", when: r.created_at ? new Date(r.created_at * 1000).toLocaleString() : "—" })}</p>`;
}

export function Detections({ id }) {
  const [asked, setAsked] = useState(0);  // restarts the poll after a launch
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [sample, setSample] = useState(null);  // their profile name, while asking Mock or that
  const url = `/api/findings/${encodeURIComponent(id)}/detections`;
  const { data: d, error } = usePoll(() => api(url), 3000, [id, asked]);
  useEffect(() => setMsg(""), [id]);
  if (error && !d) return html`<p class="c-bad small">${error.message}</p>`;
  if (!d || (!d.allowed && !d.result)) return null;
  const j = d.job, running = j && ACTIVE.includes(j.status);
  // A failure is news only if it is newer than the rules on screen.
  const failed = j && j.status === "failed" && !(d.result && d.result.created_at > j.finished_at);
  const send = async own => {
    await post(`/api/findings/${encodeURIComponent(id)}/detect`, { own });
    setAsked(n => n + 1);
  };
  const launch = async () => {
    setBusy(true); setMsg("");
    try {
      const mine = (await api("/api/settings")).my_profile;
      if (mine && mine.sample && !mine.problem) setSample(mine.name);
      else await send();
    } catch (e) { setMsg(e.message); }
    setBusy(false);
  };
  return html`<section class="card detections noprint">
    <header><h3>${t("detect.title")}</h3></header>
    <p class="small mut">${t("detect.lede")}</p>
    ${failed && html`<p class="c-bad small"><${Icon} name="warn" /> ${errText(j.error)} <a href=${"#/job/" + j.id}>${t("detect.job", { id: j.id })}</a></p>`}
    ${d.result && html`<${Result} id=${id} r=${d.result} />`}
    ${running && html`<p><${Icon} name="bot" /> ${t("detect.running")} <a href=${"#/job/" + j.id}>${t("detect.job", { id: j.id })}</a></p>`}
    ${d.allowed && !running && html`<p><button class=${d.result ? "btn small" : "btn primary"} disabled=${busy} onClick=${launch}>
      ${t(d.result ? "detect.again" : "detect.generate")}</button> <span class="small mut">${t("detect.cost")}</span></p>`}
    ${msg && html`<p class="c-bad small">${msg}</p>`}
    ${sample && html`<${SampleAsk} title=${t("detect.title")} profile=${sample} run=${send} onClose=${() => setSample(null)} />`}
  </section>`;
}
