// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, h } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { api } from "/static/js/api.js";
import { t, errText } from "/static/js/i18n.js";
import { phaseName, jstatus, secs } from "/static/js/format.js";
import { usePoll } from "/static/js/poll.js";
import { CastFrames } from "/static/js/components/CastFrames.js";
import { PageHero } from "/static/js/components/PageHero.js";

// The server sends a tree of allowed tags with text leaves (see app/docs.py); it is turned into
// elements here with h(), so text is always text. No raw-HTML injection anywhere.
const TAGS = new Set(["p", "ul", "ol", "li", "blockquote", "table", "thead", "tbody", "tr", "th", "td",
  "strong", "em", "s", "code", "pre", "br", "hr", "a", "h1", "h2", "h3", "h4", "h5", "h6"]);
const ID_RE = /\bCC-\d{1,6}\b/;
const FINDING_HREF = /^(?:\.\/)?itemdb\/findings\/[A-Z_]+\/(CC-\d{1,6})-[^/]*\.md$/;

const textOf = n => typeof n === "string" ? n : (n.c || []).map(textOf).join("");

let ASSUMED = {};  // finding id -> mark, for the report being rendered

function node(n, i, recs, casts) {
  if (typeof n === "string") return n;
  if (!TAGS.has(n.t)) return (n.c || []).map((c, j) => node(c, j, recs, casts));
  const kids = (n.c || []).map((c, j) => node(c, j, recs, casts));
  const props = { key: i };
  if (n.t === "a") {
    // CodeCome's report links a finding by its path in the repository (itemdb/findings/<STATE>/CC-NNNN-slug.md);
    // that means nothing to the browser here, so it goes to the finding's own page in this web.
    const f = FINDING_HREF.exec(n.href);
    if (f) props.href = "#/finding/" + f[1];
    else { props.href = n.href; props.rel = "noopener noreferrer nofollow"; if (/^https?:/.test(n.href)) props.target = "_blank"; }
  }
  if ((n.t === "th" || n.t === "td") && n.align) props.class = "al-" + n.align;
  if (n.t === "table") return h("div", { key: i, class: "tablewrap" }, h("table", props, kids));
  const el = h(n.t, props, kids);
  // An exploited finding with a recording gets its GIF right under its heading.
  if (n.t === "h2") {
    const m = textOf(n).match(ID_RE);
    const a = m && ASSUMED[m[0]];
    // Web-side decision (not in CodeCome's markdown): accepted without proof, with the user's reason.
    const note = a ? html`<div class="assumebox" key=${"a" + i}><b><${Icon} name="warn" /> ${t("report.assumed")}</b> · ${t(`phase.${a.phase}.title`)} ·
      <span class="mut">${t("matrix.assumed_by", { who: a.by, when: new Date(a.at * 1000).toLocaleString() })}</span>
      <div class="why">${a.reason}</div></div>` : null;
    if (note) return [el, note];
    // Printable frames when the text recording exists; the GIF only as a fallback.
    if (m && casts && casts.includes(m[0])) return [el, html`<${CastFrames} id=${m[0]} key=${"f" + i} />`];
    if (m && recs.includes(m[0])) return [el, html`<figure class="rec" key=${"r" + i}>
      <img src=${`/api/findings/${m[0]}/recording.gif`} alt=${t("report.recording", { id: m[0] })} loading="lazy" />
      <figcaption>${t("report.recording", { id: m[0] })} · <a class="noprint" href=${"#/finding/" + m[0]}>${t("cast.open")} ›</a></figcaption></figure>`];
  }
  return el;
}

// Shared by the report and the finding detail.
export function Markdown({ tree, recs, casts }) {
  return html`<div class="md">${tree.map((n, i) => node(n, i, recs || [], casts || []))}</div>`;
}

const kb = n => n >= 1024 ? Math.round(n / 1024) + " KB" : n + " B";

// What the web itself recorded about the runs (not the model's text): who, when, how long, which model.
function RunRecord({ rows }) {
  if (!rows || !rows.length) return null;
  const when = ts => ts == null ? "—" : new Date(ts * 1000).toLocaleString();
  return html`<section class="runrecord">
    <h2>${t("report.run_record_title")}</h2>
    <p class="small mut">${t("report.run_record_note")}</p>
    <div class="tablewrap"><table>
      <thead><tr><th>#</th><th>${t("report.col_phase")}</th><th>${t("report.col_by")}</th><th>${t("report.col_started")}</th>
        <th>${t("report.col_duration")}</th><th>${t("report.col_status")}</th><th>${t("report.col_model")}</th></tr></thead>
      <tbody>${rows.map(r => html`<tr key=${r.job}>
        <td><a href=${"#/job/" + r.job}>#${r.job}</a></td>
        <td>${phaseName(r.action)}${r.finding ? " · " + r.finding : ""}</td>
        <td>${r.requested_by || "—"}</td><td>${when(r.started_at)}</td>
        <td>${r.duration == null ? "—" : secs(r.duration)}</td><td>${jstatus(r.status)}</td>
        <td class="mono">${r.model || r.profile || "—"}</td></tr>`)}</tbody>
    </table></div>
  </section>`;
}

// The report's own "Generated:" day against the day the file was really written (local or UTC day).
function dayMismatch(d) {
  if (!d.generated_day) return null;
  const at = new Date(d.mtime * 1000), pad = n => String(n).padStart(2, "0");
  const local = `${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}`;
  const utc = at.toISOString().slice(0, 10);
  return d.generated_day === local || d.generated_day === utc ? null : { said: d.generated_day, real: local };
}

function Owasp({ data }) {
  if (!data) return null;
  const list = (found) => found.length
    ? found.map(f => html`<a class="mono" href=${`#/finding/${f.id}`} title=${f.title}>${f.id}</a> `)
    : html`<span class="mut">${t("owasp.none")}</span>`;
  return html`<section class="learn">
    <h3>${t("owasp.title", { edition: data.edition })}</h3>
    <p class="small mut">${t("owasp.note")}</p>
    <table><tbody><tr><th>${t("owasp.col_category")}</th><th>${t("owasp.col_findings")}</th></tr>
      ${data.categories.map(c => html`<tr><td><span class="mono">${c.code}</span> ${c.name}</td><td>${list(c.findings)}</td></tr>`)}
      ${data.unmapped.length > 0 && html`<tr><td>${t("owasp.unmapped")}</td><td>${list(data.unmapped)}</td></tr>`}
    </tbody></table>
  </section>`;
}

export function Report() {
  const { data: d, error } = usePoll(() => api("/api/report"), 15000);
  if (error && !d) {
    // No report yet is the normal state before Phase 6: same header as every page, not a bare error line.
    if ((error.detail || {}).code === "doc_not_found")
      return html`<${PageHero} eyebrow=${t("report.title")} title=${t("report.none_title")} lede=${errText(error.detail)}
        term=${{ title: "~/codecome — reports", cmd: "ls itemdb/reports/", lines: [[t("report.none_term"), "tc-dim"]] }} />`;
    return html`<p class="c-bad">${errText(error.detail) || error.message}</p>
      <p><a href="#/">${t("report.back")}</a></p>`;
  }
  if (!d) return html`<p class="mut">…</p>`;
  const when = new Date(d.mtime * 1000).toLocaleString();
  return html`<article class="report">
    <${PageHero} cls="noprint" eyebrow=${t("report.title")} title=${d.project || t("report.title")}
      lede=${html`${t("report.generated", { when, size: kb(d.size) })}<br /><span class="small">${t("report.untrusted")}</span>`}
      actions=${html`<button class="btn primary" onClick=${() => window.print()}><${Icon} name="download" /> ${t("report.pdf")}</button>
        <a class="btn ondark" href="/api/report.md" download><${Icon} name="download" /> ${t("report.md")}</a>
        <a class="btn ondark" href="/api/findings.sarif" download title=${t("findings.sarif_hint")}><${Icon} name="download" /> ${t("findings.sarif")}</a>`}
      term=${{ title: "~/codecome — reports", cmd: "cat itemdb/reports/report.md",
        lines: [["# CodeCome Report", "tc-dim"], [kb(d.size), "cmd"], [`recordings: ${(d.casts || d.recordings || []).length}`, "tc-blue"],
                [`assumed: ${Object.keys(d.assumed || {}).length}`, "tc-yellow"]] }} />
    ${(() => { const m = dayMismatch(d); return m && html`<div class="warnbox" role="status"><${Icon} name="warn" /> ${t("report.generated_mismatch", m)}</div>`; })()}
    ${(ASSUMED = d.assumed || {}, null)}
    ${!!(d.assumed_list || []).length && html`<section class="assumebox">
      <b><${Icon} name="warn" /> ${t("report.assumed_title")}</b>
      ${d.assumed_list.map(a => html`<div key=${a.finding + a.phase}><a href=${"#/finding/" + a.finding}>${a.finding}</a> · ${t(`phase.${a.phase}.title`)} ·${" "}
        <span class="mut">${t("matrix.assumed_by", { who: a.by, when: new Date(a.at * 1000).toLocaleString() })}</span>
        <div class="why">${a.reason}</div></div>`)}
    </section>`}
    <${Markdown} tree=${d.tree} recs=${d.recordings} casts=${d.casts} />
    <${Owasp} data=${d.owasp} />
    <${RunRecord} rows=${d.run_record} />
  </article>`;
}
