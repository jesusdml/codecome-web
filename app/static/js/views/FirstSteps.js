// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html } from "/static/js/lib.js";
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

export function FirstSteps() {
  return html`<section class="learn firststeps">
    <h2>${t("first.title")}</h2>
    <p class="lead">${t("first.lead")}</p>

    <${Step} n="1" title=${t("first.s1.title")}>
      <p>${t("first.s1.p1")}</p>
      <p>${t("first.s1.p2")} <a href="#/settings">${t("tab.settings")}</a>.</p>
      <p>${t("first.s1.sample")}</p>
    </${Step}>

    <${Step} n="2" title=${t("first.s2.title")}>
      <p>${t("first.s2.p1")}</p>
      <ul>
        <li>${t("first.s2.mock")}</li>
        <li>${t("first.s2.local")}</li>
        <li>${t("first.s2.anthropic")}</li>
      </ul>
      <p>${t("first.s2.p2")} <a href="#/settings">${t("tab.settings")}</a>.</p>
    </${Step}>

    <${Step} n="3" title=${t("first.s3.title")}>
      <p>${t("first.s3.p1")}</p>
      <p>${t("first.s3.p2")}</p>
    </${Step}>

    <${Step} n="4" title=${t("first.s4.title")}>
      <p>${t("first.s4.p1")}</p>
      <p>${t("first.s4.p2")}</p>
    </${Step}>

    <${Step} n="5" title=${t("first.s5.title")}>
      <p>${t("first.s5.p1")} <a href="#/">${t("tab.journey")}</a>.</p>
    </${Step}>

    <p class="small mut"><${Icon} name="book" /> ${t("first.more")} <a href="#/learn">${t("tab.learn")}</a>.</p>
  </section>`;
}
