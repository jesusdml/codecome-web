// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { t } from "/static/js/i18n.js";
import { profileName } from "/static/js/format.js";

// The active profile and the enabled Provider/model combos come from the server (Settings page).
// Read only here. A "combo" is always "<provider_id>/<model>" (app/providers.py Providers.enabled_models()),
// never a raw CODECOME_MODEL id (opencode's OWN providerID, which can differ for a reused provider).
let PROF = null, selected = null, MODELS = [];
export function setProfiles(d) {
  PROF = { default: d.default_profile, list: d.profiles };
  if (d.models) MODELS = d.models;
  selected = PROF.default;  // the active profile is chosen on the Settings page, not here
}
export const hasProfiles = () => PROF !== null;
export const selectedProfile = () => selected;
function findCombo(combo) {
  if (!combo) return null;
  const i = String(combo).indexOf("/");
  if (i < 0) return null;
  const pid = combo.slice(0, i), model = combo.slice(i + 1);
  return MODELS.find(m => m.provider_id === pid && m.model === model) || null;
}
export const modelLabel = combo => (findCombo(combo) || {}).label || combo;
export const isLocal = combo => (findCombo(combo) || {}).kind === "local";
// A model id as opencode reports it ("anthropic/claude-sonnet-5-5") -> the catalogue's label ("Sonnet 5.5")
// when one matches by model name ("claude-sonnet-5-5" at the end of the id); otherwise the bare id, never hidden.
const slug = s => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
export function modelIdLabel(raw) {
  const id = String(raw || "").split("/").pop();
  const sid = slug(id);
  const hit = MODELS.find(m => m.model === id || (slug(m.label) && (sid === slug(m.label) || sid.endsWith("-" + slug(m.label)))));
  return hit ? hit.label : id;
}
function profileDefault(phase) {
  const p = PROF && PROF.list.find(x => x.name === selected);
  return p && p.phase_models ? p.phase_models[phase] : null;
}
// What a launch of this phase will use: the pick chosen on the Settings page for the selected profile.
// Model choice lives only in Settings (it is an admin decision, not an auditor's).
export const pickedModel = phase => profileDefault(phase);

// The "which AI" square of a phase: read only. While it runs (or after), `used` is the model really used.
export function ModelPick({ phase, used, locked }) {
  if (!PROF) return null;
  const cur = pickedModel(phase);
  const usedTxt = locked && used ? modelIdLabel(used) : null;
  const local = !usedTxt && isLocal(cur);
  return html`<span class=${"mpick locked" + (local ? " local" : "")}
      title=${local ? t("settings.local_warn") : (usedTxt ? t("model.used", { model: usedTxt }) : t("model.label"))}>
    <${Icon} name=${local ? "warn" : "bot"} /> ${usedTxt || modelLabel(cur) || t("model.default")}</span>`;
}

