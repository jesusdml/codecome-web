// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { t } from "/static/js/i18n.js";
import { profileName } from "/static/js/format.js";

// The active profile and the enabled Provider/model combos come from the server (Settings page).
// Read only here. A "combo" is always "<provider_id>/<model>" (app/providers.py Providers.enabled_models()),
// never a raw CODECOME_MODEL id (opencode's OWN providerID, which can differ for a reused provider).
let PROF = null, selected = null, sample = false, MODELS = [], PROVIDER_IDS = {};
export function setProfiles(d) {
  PROF = { default: d.default_profile, list: d.profiles };
  if (d.models) MODELS = d.models;
  if (d.provider_ids) PROVIDER_IDS = d.provider_ids;
  selected = PROF.default;  // the active profile is chosen on the Settings page, not here
}
export const hasProfiles = () => PROF !== null;
export const selectedProfile = () => selected;
// On the sample, somebody with an assigned profile chooses at each launch: Mock or their profile.
export const setSample = v => { sample = !!v; };
export const onSample = () => sample;
export const shownProfile = () => sample ? t("profiles.sample_mock", { name: profileName(selected) }) : profileName(selected);
function findCombo(combo) {
  if (!combo) return null;
  const i = String(combo).indexOf("/");
  if (i < 0) return null;
  const pid = combo.slice(0, i), model = combo.slice(i + 1);
  return MODELS.find(m => m.provider_id === pid && m.model === model) || null;
}
export const modelLabel = combo => (findCombo(combo) || {}).label || combo;
export const isLocal = combo => (findCombo(combo) || {}).kind === "local";
export const isMock = combo => (findCombo(combo) || {}).kind === "mock";
// A model id as opencode reports it ("anthropic/claude-sonnet-5-5") -> the catalogue's label ("Sonnet 5.5")
// when one matches by model name ("claude-sonnet-5-5" at the end of the id); otherwise the bare id, never hidden.
const slug = s => String(s || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
export function modelIdLabel(raw) {
  const id = String(raw || "").split("/").pop();
  const sid = slug(id);
  const hit = MODELS.find(m => m.model === id || (slug(m.label) && (sid === slug(m.label) || sid.endsWith("-" + slug(m.label)))));
  return hit ? hit.label : id;
}
// "provider/model" as Settings names it, from what opencode reported ("ccw-lab/x" -> "Lab/x").
// When the model's own name already starts with the provider ("NVIDIA/nvidia/nemotron"), the vendor shows once.
export function comboName(raw) {
  const s = String(raw || ""), i = s.indexOf("/");
  if (i < 0) return s;
  const pid = s.slice(0, i), rest = s.slice(i + 1), shown = PROVIDER_IDS[pid] || pid;
  const j = rest.indexOf("/");
  if (j > 0) {
    const head = rest.slice(0, j).toLowerCase();
    if (head === pid.toLowerCase() || head === String(shown).toLowerCase()) return rest;
  }
  return shown + "/" + rest;
}
function profileDefault(phase) {
  const p = PROF && PROF.list.find(x => x.name === selected);
  return p && p.phase_models ? p.phase_models[phase] : null;
}
// What a launch of this phase will use: the pick chosen on the Settings page for the selected profile.
// Model choice is an admin decision (Settings, or the question asked before a launch that needs one).
export const pickedModel = phase => profileDefault(phase);
// No model for this phase, or one that is gone or switched off: ask before launching.
export const needsModel = phase => { const m = findCombo(pickedModel(phase)); return !m || m.launchable === false; };

export const phasesWithoutModel = () => (PROF ? ["1", "2", "3", "4", "5", "6"].filter(needsModel) : []);

// Why some phases will not launch, said where it is seen and not only when someone presses Launch.
export function ProfileNotice({ name, phases, link }) {
  if (!phases.length) return null;
  return html`<div class="notice n-bad" role="alert">
    <div class="notice-body">
      <b>${t("profiles.notice_title", { name: profileName(name) })}</b>
      <div class="small">${t("profiles.notice_text", { phases: phases.join(", ") })}
        ${link && html` <a href="#/settings/models">${t("profiles.notice_link")}</a>`}</div>
    </div>
  </div>`;
}

// The "which AI" square of a phase: read only. While it runs, `used` is the model really running; at
// any other time it is what a launch would use (`when`: "launch" or "repeat"), which is not history:
// the model of a finished run is told with that run.
export function ModelPick({ phase, used, locked, when }) {
  if (!PROF) return null;
  const cur = pickedModel(phase);
  const usedTxt = locked && used ? comboName(used) : null;
  if (sample && !usedTxt) return html`<span class="mpick locked"><${Icon} name="bot" /> ${t("sample.choose")}</span>`;
  const gone = !usedTxt && needsModel(phase);
  const local = !usedTxt && !gone && isLocal(cur);
  const name = usedTxt || (cur ? comboName(cur) : t("model.default"));
  const text = locked || !when ? name
    : when === "repeat" ? t("model.on_repeat", { model: name }) : t("model.on_launch", { model: name });
  const title = usedTxt ? t("model.used", { model: usedTxt })
    : gone ? t("model.gone") : local ? t("settings.local_warn") : t("model.label");
  const full = usedTxt ? "" : (cur || "");  // the raw "provider/model": the pill itself may show it shortened
  return html`<span class=${"mpick locked" + (gone ? " gone" : local ? " local" : "")} title=${full ? full + " — " + title : title}>
    <${Icon} name=${gone || local ? "warn" : "bot"} /> <span class="mname">${text}${gone && cur ? " " + t("model.unavailable") : ""}</span></span>`;
}
