// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html } from "/static/js/lib.js";
import { PageHero } from "/static/js/components/PageHero.js";
import { api } from "/static/js/api.js";
import { usePoll } from "/static/js/poll.js";
import { profileName } from "/static/js/format.js";
import { Icon } from "/static/js/components/Icon.js";
import { t } from "/static/js/i18n.js";

// A fresh install ships with three Providers (app/providers.py DEFAULT / config/providers.example.json):
// "mock" (fixed, works out of the box - no setup), "sample-local" and "sample-anthropic" (placeholders
// the admin edits into a real endpoint/key). This page walks through turning those into a working audit.
function Step({ n, title, children }) {
  return html`<div class="stepbox">
    <div class="stepnum">${n}</div>
    <div><h3>${title}</h3><div class="small">${children}</div></div>
  </div>`;
}

// The header's terminal is this installation's real state, read from /api/settings: a checklist of the
// steps below (user, 2026-12-01: "a header with practical data").
function statusLines(st) {
  if (!st) return [["…", "tc-dim"]];
  const real = (st.providers || []).filter(p => p.kind !== "mock");
  const keys = real.filter(p => p.api_key && p.api_key.set).length;
  const models = (st.enabled_models || []).filter(m => m.kind !== "mock").length;
  const ok = (cond, text) => [(cond ? "✓ " : "· ") + text, cond ? "tc-green" : "tc-dim"];
  return [ok(real.length > 0, t("first.term.providers", { n: real.length })),
          ok(keys > 0, t("first.term.keys", { n: keys })),
          ok(models > 0, t("first.term.models", { n: models })),
          ok(true, t("first.term.profile", { name: profileName(st.default_profile) })),
          ok(!st.src_empty, st.src_empty ? t("first.term.no_code") : t("first.term.code", { name: st.project || "—" }))];
}

export function FirstSteps() {
  const { data: st } = usePoll(() => api("/api/settings"), 10000);
  return html`<${PageHero} eyebrow=${t("tab.first_steps")} title=${t("first.title")} lede=${t("first.lead")}
      term=${{ title: "~/codecome-web", cmd: "status", lines: statusLines(st) }} />
    <section class="learn firststeps">

    <${Step} n="1" title=${t("first.s1.title")}>
      <p>${t("first.s1.p1")}</p>
      <p>${t("first.s1.p2")} <a href="#/">${t("tab.journey")}</a>.</p>
      <p>${t("first.s1.sample")}</p>
    </${Step}>

    <${Step} n="2" title=${t("first.s2.title")}>
      <p>${t("first.s2.p1")}</p>
      <ul>
        <li>${t("first.s2.mock")}</li>
        <li>${t("first.s2.local")}</li>
        <li>${t("first.s2.anthropic")}</li>
      </ul>
      <p>${t("first.s2.p2")} <a href="#/settings/models">${t("tab.settings")}</a>.</p>
    </${Step}>

    <${Step} n="3" title=${t("first.s3.title")}>
      <p>${t("first.s3.p1")}</p>
      <ul>
        <li>${t("first.s3.id")}</li>
        <li>${t("first.s3.ollama")}</li>
        <li>${t("first.s3.enable")}</li>
        <li>${t("first.s3.remove")}</li>
      </ul>
      <p>${t("first.s3.p2")}</p>
    </${Step}>

    <${Step} n="4" title=${t("first.s4.title")}>
      <p>${t("first.s4.p1")}</p>
      <ul>
        <li>${t("first.s4.dialog")}</li>
        <li>${t("first.s4.strong")}</li>
        <li>${t("first.s4.none")}</li>
        <li>${t("first.s4.mock")}</li>
        <li>${t("first.s4.override")}</li>
      </ul>
      <p>${t("first.s4.p2")}</p>
    </${Step}>

    <${Step} n="5" title=${t("first.s5.title")}>
      <p>${t("first.s5.p1")} <a href="#/">${t("tab.journey")}</a>.</p>
    </${Step}>

    <p class="small mut"><${Icon} name="book" /> ${t("first.more")} <a href="#/learn">${t("tab.learn")}</a>.</p>
  </section>`;
}
