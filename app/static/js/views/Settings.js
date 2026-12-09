// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState, useEffect } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { api, post, follow } from "/static/js/api.js";
import { t, errText } from "/static/js/i18n.js";
import { profileName } from "/static/js/format.js";
import { PageHero } from "/static/js/components/PageHero.js";
import { VersionCard } from "/static/js/components/VersionCard.js";
import { AccountCard } from "/static/js/components/AccountCard.js";
import { UsersCard } from "/static/js/components/UsersCard.js";
import { ProfileNotice } from "/static/js/profiles.js";
import { usePoll } from "/static/js/poll.js";

const PH = ["1", "2", "3", "4", "5", "6"];
const phTitle = k => `${k} · ${t(`phase.${k}.title`)}`;

function LocalWarn() {
  return html`<div class="warnbox"><${Icon} name="warn" /> ${t("settings.local_warn")}</div>`;
}

// ---------- Providers (docs/TODO.md "Provider/Profile/Mock design", 2026-11-30) ----------
// A connection (kind, label, base URL, API key) plus its OWN list of models, enable/disable per
// model. The fixed "mock" provider is never editable/renameable/deletable - a demo always has one.
const PROVIDER_KINDS = [
  { key: "local", icon: "wrench", label: () => t("providers.kind_local"), hint: () => t("providers.kind_local_hint") },
  { key: "anthropic", icon: "bot", label: () => t("providers.kind_anthropic"), hint: () => t("providers.kind_anthropic_hint") },
];

// A provider's own colour, PICKED at creation (docs/TODO.md, 2026-11-30: a hash collided with
// only a handful of real providers, defeating the point of a quick visual read) - never the only
// way a phase's provider is identified, since the label is always shown too.
const COLORS = ["blue", "green", "orange", "red", "navy"];
function tintClass(combo, combos) {
  if (!combo) return "";
  const i = combo.indexOf("/");
  const pid = i < 0 ? combo : combo.slice(0, i);
  const m = combos.find(x => x.provider_id === pid);
  return m ? "ptint-" + m.color : "";
}

function ColorPicker({ value, onPick }) {
  return html`<div class="colorgrid">
    ${COLORS.map(c => html`<button type="button" class=${"colorswatch swatch " + c + (value === c ? " on" : "")}
        aria-label=${c} aria-pressed=${value === c} onClick=${() => onPick(c)}></button>`)}
  </div>`;
}

function ProviderForm({ editing, onDone, onCancel }) {
  const [kind, setKind] = useState(editing ? editing.kind : "local");
  const [id, setId] = useState(editing ? editing.id : "");
  const [label, setLabel] = useState(editing ? editing.label : "");
  const [baseUrl, setBaseUrl] = useState(editing ? editing.base_url || "" : "");
  const [apiKey, setApiKey] = useState("");
  const [color, setColor] = useState(editing ? editing.color : COLORS[0]);
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const keyAlreadySet = editing && editing.api_key && editing.api_key.set;
  const save = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    const body = { kind, label: label || id, base_url: kind === "local" ? (baseUrl || null) : null, color };
    if (!editing) body.create = true;
    if (apiKey) body.api_key = apiKey;
    try {
      await api(`/api/settings/providers/${encodeURIComponent(editing ? editing.id : id)}`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      onDone();
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  return html`<form class="profileform" onSubmit=${save}>
    <div class="kindgrid">
      ${PROVIDER_KINDS.map(k => html`<button type="button" class=${"kindcard" + (kind === k.key ? " on" : "")}
          onClick=${() => setKind(k.key)}>
        <${Icon} name=${k.icon} /><b>${k.label()}</b><span class="small mut">${k.hint()}</span></button>`)}
    </div>
    ${!editing && html`<label class="small">${t("providers.id")}<input type="text" value=${id} required
      spellcheck="false" maxlength="60" placeholder="laptop-ollama" onInput=${e => setId(e.target.value)} /></label>`}
    <label class="small">${t("providers.label")}<input type="text" value=${label} required
      placeholder="Laptop Ollama" onInput=${e => setLabel(e.target.value)} /></label>
    <label class="small">${t("providers.color")}</label>
    <${ColorPicker} value=${color} onPick=${setColor} />
    ${kind === "local" && html`<label class="small">${t("providers.base_url")}
      <input type="text" value=${baseUrl} placeholder="http://localhost:11434/v1" onInput=${e => setBaseUrl(e.target.value)} /></label>`}
    <label class="small">${t("providers.api_key")}
      <input type="password" autocomplete="off" value=${apiKey}
        placeholder=${keyAlreadySet ? t("providers.api_key_set_placeholder", { masked: editing.api_key.masked }) : t("providers.api_key_placeholder")}
        onInput=${e => setApiKey(e.target.value)} /></label>
    <p class="small mut">${t("providers.api_key_hint")}</p>
    ${err && html`<div class="c-bad small">${err}</div>`}
    <div class="modalbtns">
      <button type="button" class="btn" disabled=${busy} onClick=${onCancel}>${t("assume.cancel")}</button>
      <button class="btn primary" disabled=${busy || !label || (!editing && !id)}>${t("providers.save")}</button>
    </div>
  </form>`;
}

function ModelForm({ providerId, local, onDone }) {
  const [context, setContext] = useState("65536");
  const [name, setName] = useState(""), [label, setLabel] = useState(""), [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const add = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    try {
      await api(`/api/settings/providers/${encodeURIComponent(providerId)}/models`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, ...(label ? { label } : {}), ...(local && context ? { context: Number(context) } : {}) }) });
      setName(""); setLabel(""); onDone();
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  return html`<form class="modelform" onSubmit=${add}>
    <label class="small">${t("providers.model_name")}<input type="text" value=${name} required
      placeholder="llama3.1:8b" onInput=${e => setName(e.target.value)} /></label>
    <label class="small">${t("providers.model_label")}<input type="text" value=${label}
      placeholder="Llama 3.1 8B" onInput=${e => setLabel(e.target.value)} /></label>
    ${local && html`<label class="small">${t("providers.context")}<input type="number" value=${context} min="1024" max="2000000"
      step="1" onInput=${e => setContext(e.target.value)} /></label>`}
    <button class="btn small primary" disabled=${busy || !name}>${t("providers.model_add")}</button>
    ${local && html`<p class="small mut">${t("providers.context_hint")}</p>`}
    ${err && html`<div class="c-bad small">${err}</div>`}
  </form>`;
}

// "Discover models" (docs/TODO.md "Model auto-discovery"): queues a worker-side listing of the
// provider's own endpoint, then shows the candidates as a checklist - nothing is added to the
// provider's model list until the admin picks which ones and confirms, same review-before-save
// spirit as typing one in by hand.
function DiscoverModels({ provider, onDone }) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const [found, setFound] = useState(null), [picked, setPicked] = useState(() => new Set());
  const go = async () => {
    setErr(""); setBusy(true); setFound(null);
    try {
      const r = await post(`/api/settings/providers/${encodeURIComponent(provider.id)}/discover`, {});
      const job = await follow(r.id);
      if (job.status !== "done") { setErr(job.error ? errText(job.error) : t("upload.failed")); setBusy(false); return; }
      const models = job.result.models || [];
      setFound(models);
      setPicked(new Set(models.filter(m => !(provider.models || {})[m.id]).map(m => m.id)));
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  const add = async () => {
    setBusy(true);
    setErr("");
    const refused = [];
    for (const m of found.filter(x => picked.has(x.id))) {
      try {
        await api(`/api/settings/providers/${encodeURIComponent(provider.id)}/models`, { method: "PUT",
          headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: m.id, label: (m.label || m.id).slice(0, 60) }) });
      } catch (x) { refused.push(`${m.id}: ${x.message}`); }
    }
    if (refused.length) setErr(refused.join(" · "));
    else setFound(null);
    setBusy(false); onDone();
  };
  const toggle = id => setPicked(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  return html`<div class="discoverbox">
    ${!found && html`<button type="button" class="btn small" disabled=${busy} onClick=${go}>
      <${Icon} name="search" /> ${t("providers.discover")}</button>`}
    ${err && html`<div class="c-bad small">${err}</div>`}
    ${found && html`<div>
      <p class="small mut">${found.length ? t("providers.discover_found", { n: found.length }) : t("providers.discover_none")}</p>
      ${found.map(m => html`<label class="small check">
        <input type="checkbox" checked=${picked.has(m.id)} disabled=${!!(provider.models || {})[m.id]} onChange=${() => toggle(m.id)} />
        <b>${m.label}</b> <span class="mono small mut">${m.id}</span></label>`)}
      <div class="modalbtns">
        <button type="button" class="btn" disabled=${busy} onClick=${() => setFound(null)}>${t("assume.cancel")}</button>
        ${!!found.length && html`<button type="button" class="btn primary" disabled=${busy || !picked.size} onClick=${add}>
          ${t("providers.discover_add")}</button>`}
      </div>
    </div>`}
  </div>`;
}

const comboOf = m => m.provider_id + "/" + m.model;
const available = (combos, v) => combos.some(m => comboOf(m) === v && m.launchable !== false);
const incomplete = (p, combos) => PH.some(k => !available(combos, (p.phase_models || {})[k]));
// The warning added to a removal: which profiles and phases lose their model.
function usedBy(profiles, match) {
  const hits = (profiles || []).map(p => [p.name, Object.entries(p.phase_models || {}).filter(([, v]) => match(v)).map(([k]) => k)])
    .filter(([, phases]) => phases.length);
  if (!hits.length) return "";
  return "\n\n" + t("profiles.in_use", { list: hits.map(([n, ph]) => `${profileName(n)} (${ph.sort().join(", ")})`).join("; ") });
}

// While a phase is queued or running the server refuses changes to what it uses: say so beforehand.
function LockNotice() {
  const { data } = usePoll(() => api("/api/settings/model-lock"), 4000);
  const job = data && data.job;
  if (!job) return null;
  return html`<div class="notice" role="status"><div class="notice-body">
    <b>${t("models.locked_title")}</b>
    <div class="small">${t("models.locked_text")} <a href=${"#/job/" + job.id}>#${job.id}</a></div>
  </div></div>`;
}

function ProviderModels({ provider, profiles, editable, onDone }) {
  const [err, setErr] = useState("");
  const models = Object.entries(provider.models || {});
  const inUse = name => usedBy(profiles, v => v === `${provider.id}/${name}`);
  const toggle = async (name, enabled, box) => {
    const m = provider.models[name], used = enabled ? "" : inUse(name);
    if (used && !confirm(t("providers.model_off_confirm", { name }) + used)) { box.checked = true; return; }
    setErr("");
    try {
      await api(`/api/settings/providers/${encodeURIComponent(provider.id)}/models`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, label: m.label, enabled }) });
      onDone();
    } catch (x) { box.checked = !enabled; setErr(x.message); }
  };
  const resize = async (name, box) => {
    const m = provider.models[name], was = m.context || 65536, context = Number(box.value);
    if (context === was) return;
    setErr("");
    try {
      await api(`/api/settings/providers/${encodeURIComponent(provider.id)}/models`, { method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, label: m.label, enabled: m.enabled, context }) });
      onDone();
    } catch (x) { box.value = was; setErr(x.message); }
  };
  const remove = async name => {
    if (!confirm(t("providers.model_remove_confirm", { name }) + inUse(name))) return;
    setErr("");
    try {
      await api(`/api/settings/providers/${encodeURIComponent(provider.id)}/models`, { method: "DELETE",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
      onDone();
    } catch (x) { setErr(x.message); }
  };
  return html`<div>
    ${err && html`<div class="c-bad small" role="alert">${err}</div>`}
    <div class="modellist">
      ${!models.length && html`<p class="small mut">${t("providers.model_none")}</p>`}
      ${models.map(([name, m]) => html`<div class=${"modelrow" + (m.enabled ? "" : " off")}>
        <input type="checkbox" disabled=${!editable} checked=${m.enabled} aria-label=${m.label}
          onChange=${e => toggle(name, e.target.checked, e.target)} />
        <b>${m.label}</b> <span class="mono small mut">${name}</span>
        ${provider.kind === "local" && html`<label class="small mut ctxbox" title=${t("providers.context_hint")}>${t("providers.context")}
          <input type="number" min="1024" max="2000000" step="1" disabled=${!editable} value=${m.context || 65536}
            onChange=${e => resize(name, e.target)} /></label>`}
        ${editable && html`<button type="button" class="btn small danger outline" title=${t("providers.model_remove_hint")} onClick=${() => remove(name)}>${t("providers.model_remove")}</button>`}
      </div>`)}
    </div>
    ${editable && html`<${DiscoverModels} provider=${provider} onDone=${onDone} />`}
    ${editable && html`<${ModelForm} providerId=${provider.id} local=${provider.kind === "local"} onDone=${onDone} />`}
  </div>`;
}

function ProvidersCard({ d, onDone }) {
  const [adding, setAdding] = useState(false), [editing, setEditing] = useState(null);
  const [open, setOpen] = useState(() => new Set()), [err, setErr] = useState("");
  const toggleOpen = id => setOpen(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const del = async p => {
    if (!confirm(t("providers.delete_confirm", { label: p.label }) + usedBy(d.profiles, v => v.startsWith(p.id + "/")))) return;
    try { await api(`/api/settings/providers/${encodeURIComponent(p.id)}`, { method: "DELETE" }); onDone(); }
    catch (x) { setErr(x.message); }
  };
  const removeKey = async p => {
    if (!confirm(t("providers.remove_key_confirm", { label: p.label }))) return;
    setErr("");
    try { await api(`/api/settings/providers/${encodeURIComponent(p.id)}/api-key`, { method: "DELETE" }); onDone(); }
    catch (x) { setErr(x.message); }
  };
  const close = () => { setAdding(false); setEditing(null); };
  return html`<section class="learn">
    <h3>${t("providers.title")}</h3>
    <p class="small mut">${t("providers.hint")}</p>
    <div class="providerlist">
      ${d.providers.map(p => html`<div class="providerblock">
        <div class="providerrow">
          <button type="button" class="btn small" onClick=${() => toggleOpen(p.id)}
            aria-label=${open.has(p.id) ? "▾" : "▸"}>${open.has(p.id) ? "▾" : "▸"}</button>
          <span class=${"swatch " + p.color}></span>
          <b>${p.label}</b> <span class="mono small mut">${p.id}</span>
          <span class="tag">${(PROVIDER_KINDS.find(k => k.key === p.kind) || {}).label?.() || t("providers.kind_mock")}</span>
          ${p.base_url && html`<span class="small mut">${p.base_url}</span>`}
          ${p.kind !== "mock" && html`<span class="small mut">${p.api_key && p.api_key.set
            ? t("providers.api_key_set_short", { masked: p.api_key.masked }) : t("providers.api_key_none")}</span>`}
          ${p.kind !== "mock" && (p.has_api_key || (p.api_key && p.api_key.set)) && html`<button type="button"
            class="btn small" onClick=${() => removeKey(p)}>${t("providers.remove_key")}</button>`}
          <span class="grow"></span>
          ${p.kind === "mock"
            ? html`<span class="small mut">${t("providers.mock_hint")}</span>`
            : html`<span class="rowbtns"><button type="button" class="btn small" onClick=${() => setEditing(p)}>${t("providers.edit")}</button>
              <button type="button" class="btn small danger outline" onClick=${() => del(p)}>${t("archive.delete")}</button></span>`}
        </div>
        ${editing && editing.id === p.id && html`<${ProviderForm} editing=${editing} onCancel=${close} onDone=${() => { close(); onDone(); }} />`}
        ${open.has(p.id) && !(editing && editing.id === p.id) && html`<div class="providermodels">
          <h4 class="small mut">${t("providers.models_title")}</h4>
          <p class="small mut">${t("providers.models_hint")}</p>
          <${ProviderModels} provider=${p} profiles=${d.profiles} editable=${p.kind !== "mock"} onDone=${onDone} />
        </div>`}
      </div>`)}
    </div>
    ${err && html`<div class="c-bad small">${err}</div>`}
    ${adding
      ? html`<${ProviderForm} editing=${null} onCancel=${close} onDone=${() => { close(); onDone(); }} />`
      : html`<button type="button" class="btn" onClick=${() => setAdding(true)}>${t("providers.add")}</button>`}
  </section>`;
}

// ---------- Profiles: a name + a per-phase Provider/model pick ----------
// Simple list (user, 2026-11-30: the inline phase grid on every row was too busy) - a plain row
// per profile with exactly three actions. Activate and Edit live behind their own popups;
// Delete keeps the native confirm() it already had.
// New profile: straight into the same dialog as Edit (user, 2026-12-01), name and the six phase picks
// together. The profile does not exist yet, so the picks are kept here and saved on "Save".
function ProfileCreateDialog({ combos, onClose, onDone }) {
  const [name, setName] = useState(""), [enabled, setEnabled] = useState(true), [picks, setPicks] = useState({});
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  useEffect(() => {
    const esc = e => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  const localPicked = Object.values(picks).some(v => (combos.find(m => m.provider_id + "/" + m.model === v) || {}).kind === "local");
  const whole = !incomplete({ phase_models: picks }, combos);
  const save = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    try {
      await api(`/api/settings/profiles/${encodeURIComponent(name.trim())}`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled, create: true, phase_models: picks }) });
      onDone(); onClose();
    } catch (x) { setErr(x.message); setBusy(false); }
  };
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <form class="modal" role="dialog" aria-modal="true" aria-labelledby="profile-new-title" onSubmit=${save}>
      <h3 id="profile-new-title">${t("profiles.add")}</h3>
      <label class="small">${t("profiles.name")}<input type="text" value=${name} required autofocus
        spellcheck="false" maxlength="60" onInput=${e => setName(e.target.value)} /></label>
      <label class="small check"><input type="checkbox" checked=${enabled} onChange=${e => setEnabled(e.target.checked)} />
        ${t("settings.enabled")}</label>
      <p class="small mut">${t("settings.defaults")}. ${t("settings.defaults_hint")}</p>
      <div class="phasegrid">
        ${PH.map(k => html`<${PhaseSelect} phase=${k} value=${picks[k] || ""} combos=${combos} ro=${busy}
          onChange=${v => setPicks({ ...picks, [k]: v })} />`)}
      </div>
      ${localPicked && html`<${LocalWarn} />`}
      ${whole ? null : html`<p class="small mut">${t("profiles.need_all")}</p>`}
      ${err && html`<div class="c-bad small">${err}</div>`}
      <div class="modalbtns">
        <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.cancel")}</button>
        <button class="btn primary" disabled=${busy || !name.trim() || !whole}>${t("profiles.save")}</button>
      </div>
    </form>
  </div>`;
}

// One phase's Provider/model pick. The Mock's models are not offered (user, 2026-12-01: the mock has
// its own demo profile, it is not something to mix into a real one); a value already set is always
// shown, even a Mock one, so an existing profile never looks empty.
function PhaseSelect({ phase, value, combos, ro, onChange }) {
  const offered = combos.filter(m => m.kind !== "mock");
  const cur = combos.find(m => m.provider_id + "/" + m.model === value);
  const extra = value && !offered.includes(cur) ? [cur || { provider_id: value.split("/")[0], model: value.split("/").slice(1).join("/"), provider_label: value, label: "" }] : [];
  const gone = value && !available(combos, value) ? " — " + t("profiles.unavailable") : "";
  return html`<div class=${"phaserow" + (value ? " " + tintClass(value, combos) : "")}>
    <span>${phTitle(phase)}</span>
    <select disabled=${ro} value=${value || ""} onChange=${e => onChange(e.target.value || null)}>
      <option value="">${t("settings.none")}</option>
      ${[...extra, ...offered].map(m => html`<option value=${m.provider_id + "/" + m.model}>
        ${m.provider_label}${m.label ? " / " + m.label : ""}${m.kind === "local" ? " ⚠" : ""}${comboOf(m) === value ? gone : ""}</option>`)}
    </select>
  </div>`;
}

// Edit popup: name, enabled and the model of each phase, saved together and only when every phase has one.
function ProfileEditDialog({ profile, combos, ro, isActive, onClose, onDone }) {
  const [name, setName] = useState(profile.name);
  const [enabled, setEnabled] = useState(profile.enabled);
  const [picks, setPicks] = useState({ ...(profile.phase_models || {}) });
  const whole = !incomplete({ phase_models: picks }, combos);
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  useEffect(() => {
    const esc = e => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  const localPicked = PH.some(k => {
    const cur = picks[k];
    const m = cur && combos.find(x => x.provider_id + "/" + x.model === cur);
    return m && m.kind === "local";
  });
  const save = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    const body = { enabled, phase_models: picks };
    if (name !== profile.name) body.new_name = name;
    try {
      await api(`/api/settings/profiles/${encodeURIComponent(profile.name)}`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      onDone(); onClose();
    } catch (x) { setErr(x.message); setBusy(false); }
  };
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <form class="modal" role="dialog" aria-modal="true" aria-labelledby="profile-edit-title" onSubmit=${save}>
      <h3 id="profile-edit-title">${t("profiles.edit")} · ${profileName(profile.name)}</h3>
      <label class="small">${t("profiles.name")}<input type="text" value=${name} required disabled=${ro}
        spellcheck="false" maxlength="60" onInput=${e => setName(e.target.value)} /></label>
      <label class="small check"><input type="checkbox" disabled=${ro || (isActive && profile.enabled)} checked=${enabled} onChange=${e => setEnabled(e.target.checked)} />
        ${t("settings.enabled")}</label>
      ${isActive && html`<p class="small mut">${t("profiles.active_stays_on")}</p>`}
      <p class="small mut">${t("settings.defaults")}. ${t("settings.defaults_hint")}</p>
      <div class="phasegrid">
        ${PH.map(k => html`<${PhaseSelect} phase=${k} value=${picks[k] || ""} combos=${combos} ro=${ro || busy}
          onChange=${v => setPicks({ ...picks, [k]: v })} />`)}
      </div>
      ${localPicked && html`<${LocalWarn} />`}
      ${whole ? null : html`<p class="small mut">${t("profiles.need_all")}</p>`}
      ${err && html`<div class="c-bad small">${err}</div>`}
      <div class="modalbtns">
        <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.close")}</button>
        <button class="btn primary" disabled=${busy || ro || !whole}>${t("profiles.save")}</button>
      </div>
    </form>
  </div>`;
}

// Activate popup: explains the consequence (next audit, not the one running) before doing it.
function ActivateDialog({ profile, onClose, onDone }) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  useEffect(() => {
    const esc = e => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  const go = async () => {
    setErr(""); setBusy(true);
    try {
      await api("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active_profile: profile.name }) });
      onDone(); onClose();
    } catch (x) { setErr(x.message); setBusy(false); }
  };
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="activate-title">
      <h3 id="activate-title">${t("profiles.activate_title", { name: profileName(profile.name) })}</h3>
      <p class="small">${t("profiles.activate_hint")}</p>
      ${err && html`<div class="c-bad small">${err}</div>`}
      <div class="modalbtns">
        <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.cancel")}</button>
        <button class="btn primary" disabled=${busy} onClick=${go}>${t("settings.make_active")}</button>
      </div>
    </div>
  </div>`;
}

function ProfileRow({ profile, combos, isActive, onActivate, onEdit, onDelete }) {
  return html`<div class="profilerow">
    <b>${profileName(profile.name)}</b>${profileName(profile.name) !== profile.name && html` <span class="mono small mut">${profile.name}</span>`}
    ${!profile.enabled && html`<span class="small mut">${t("profile.disabled_suffix")}</span>`}
    ${isActive && html`<span class="tag ok">${t("settings.is_active")}</span>`}
    ${incomplete(profile, combos) && html`<span class="tag local">${t("profiles.incomplete")}</span>`}
    <span class="grow"></span>
    ${!isActive && profile.enabled && !incomplete(profile, combos) && html`<button type="button" class="btn small" onClick=${onActivate}>${t("settings.make_active")}</button>`}
    <button type="button" class="btn small" onClick=${onEdit}>${t("profiles.edit")}</button>
    ${!isActive && html`<button type="button" class="btn small danger outline" onClick=${onDelete}>${t("archive.delete")}</button>`}
  </div>`;
}

function ProfilesCard({ d, onDone }) {
  const [adding, setAdding] = useState(false), [editingName, setEditingName] = useState(null);
  const [activating, setActivating] = useState(null), [err, setErr] = useState("");
  const ro = !d.can_edit;
  const del = async name => {
    if (!confirm(t("profiles.delete_confirm", { name }))) return;
    try { await api(`/api/settings/profiles/${encodeURIComponent(name)}`, { method: "DELETE" }); onDone(); }
    catch (x) { setErr(x.message); }
  };
  const editingProfile = editingName && d.profiles.find(p => p.name === editingName);
  const activatingProfile = activating && d.profiles.find(p => p.name === activating);
  const active = d.profiles.find(p => p.name === d.default_profile);
  const lacking = active ? PH.filter(k => !available(d.enabled_models, (active.phase_models || {})[k])) : [];
  return html`<section class="learn">
    <h3>${t("profiles.title")}</h3>
    <p class="small mut">${t("profiles.hint")}</p>
    ${active && html`<${ProfileNotice} name=${active.name} phases=${lacking} />`}
    <div class="profilelist">
      ${d.profiles.map(p => html`<${ProfileRow} profile=${p} combos=${d.enabled_models} isActive=${p.name === d.default_profile}
        onActivate=${() => setActivating(p.name)} onEdit=${() => setEditingName(p.name)} onDelete=${() => del(p.name)} />`)}
    </div>
    ${err && html`<div class="c-bad small">${err}</div>`}
    <button type="button" class="btn" disabled=${ro} onClick=${() => setAdding(true)}>${t("profiles.add")}</button>
    ${adding && html`<${ProfileCreateDialog} combos=${d.enabled_models} onClose=${() => setAdding(false)} onDone=${onDone} />`}
    ${editingProfile && html`<${ProfileEditDialog} profile=${editingProfile} combos=${d.enabled_models} ro=${ro}
      isActive=${editingProfile.name === d.default_profile}
      onClose=${() => setEditingName(null)} onDone=${onDone} />`}
    ${activatingProfile && html`<${ActivateDialog} profile=${activatingProfile}
      onClose=${() => setActivating(null)} onDone=${onDone} />`}
  </section>`;
}

// The dark band that opens a section: what it is, how it stands now and four things worth knowing.
function SectionHero({ eyebrow, title, lede, term, tips }) {
  return html`<${PageHero} cls="zone" back=${false} eyebrow=${eyebrow} title=${title} lede=${lede} term=${term}
    below=${html`<div class="tipgrid">${tips.map(([head, text]) => html`<div class="tip"><b>${head}</b>${text}</div>`)}</div>`} />`;
}

function AccountSection({ me, admin, onDone }) {
  return html`
    <${SectionHero} eyebrow=${t("settings.nav.you")} title=${t("account.title")} lede=${t("account.hint", { name: me.user })}
      term=${{ title: "~/codecome-web — account", cmd: "whoami",
        lines: [[me.user + " · " + (admin ? t("users.admin") : t("users.user")), "cmd"],
                [me.mfa ? t("account.term_mfa_on", { n: me.recovery_left }) : t("account.term_mfa_off"), me.mfa ? "tc-green" : "tc-yellow"],
                [t("account.term_sessions", { n: me.sessions }), "tc-blue"]] }}
      tips=${[[t("account.tip1_title"), t("account.tip1")], [t("account.tip2_title"), t("account.tip2")],
              [t("account.tip3_title"), t("account.tip3")], [t("account.tip4_title"), t("account.tip4")]]} />
    <${AccountCard} me=${me} onDone=${onDone} />`;
}

function UsersSection({ me, users, onDone }) {
  const list = users || [];
  return html`
    <${SectionHero} eyebrow=${t("settings.nav.people")} title=${t("users.title")} lede=${t("users.hint")}
      term=${{ title: "~/codecome-web — users", cmd: "adduser.py --list",
        lines: [[t("users.term_users", { n: list.length }), "cmd"],
                [t("users.term_admins", { n: list.filter(u => u.admin).length }), "tc-blue"],
                [t("users.term_mfa", { n: list.filter(u => u.mfa).length }), "tc-green"]] }}
      tips=${[[t("users.tip1_title"), t("users.tip1")], [t("users.tip2_title"), t("users.tip2")],
              [t("users.tip3_title"), t("users.tip3")], [t("users.tip4_title"), t("users.tip4")]]} />
    <${UsersCard} me=${me} onDone=${onDone} />`;
}

// One section at a time, picked from a zone index. Which sections exist depends on the role;
// the server enforces it, the index only avoids showing what would be refused.
function Index({ items, section }) {
  return html`<nav class="setnav" aria-label=${t("settings.title")}>
    ${items.map(([zone, key, icon, label, badge, warn]) => html`
      <div class="grp">${zone}</div>
      <a href=${"#/settings/" + key} class=${key === section ? "on" : ""} aria-current=${key === section ? "page" : null}>
        <${Icon} name=${icon} /><span>${label}</span>${badge != null && html`<span class=${"badge" + (warn ? " warn" : "")}>${badge}</span>`}</a>`)}
    <p class="small mut navnote">${t("settings.moved")} <a class="inline" href="#/archive">${t("tab.archive")}</a></p>
  </nav>`;
}

function ModelsSection({ d, onDone }) {
  const enabledModels = (d.enabled_models || []).filter(m => m.kind !== "mock").length;
  const tips = [[t("settings.tip1_title"), t("settings.tip1")], [t("settings.tip2_title"), t("settings.tip2")],
    [t("settings.tip3_title"), t("settings.tip3")], [t("settings.tip4_title"), t("settings.tip4")]];
  return html`
    <${SectionHero} eyebrow=${t("settings.nav.engine")} title=${t("settings.hero_title")} lede=${t("settings.hero_lede")} tips=${tips}
      term=${{ title: "~/codecome-web — config", cmd: "cat config/providers.json",
        lines: [[t("settings.term_providers", { n: (d.providers || []).length }), "cmd"],
                [t("settings.term_models", { n: enabledModels }), "tc-blue"],
                [t("settings.term_active", { name: profileName(d.default_profile) }), "tc-green"]] }} />
    <${LockNotice} />
    <${ProvidersCard} d=${d} onDone=${onDone} />
    <${ProfilesCard} d=${d} onDone=${onDone} />
    ${d.updated_by && html`<p class="small mut">${t("settings.updated", { who: d.updated_by, when: new Date(d.updated_at * 1000).toLocaleString() })}</p>`}`;
}

export function Settings({ section: wanted }) {
  const [d, setD] = useState(null), [err, setErr] = useState(""), [me, setMe] = useState(null);
  const [users, setUsers] = useState(null);
  const loadMe = async () => {
    try {
      const m = await api("/api/me");
      setMe(m);
      if (m.admin) setUsers((await api("/api/users")).users);
    } catch (e) { setErr(e.message); }
  };
  const load = async () => {
    try { const r = await api("/api/settings"); setD(r); }
    catch (e) { setErr(e.message); }
  };
  useEffect(() => { load(); loadMe(); }, []);
  if (err && !(d && me)) return html`<p class="c-bad">${err}</p>`;
  if (!d || !me) return html`<p class="mut">…</p>`;
  const admin = d.can_edit;
  const allowed = admin ? ["account", "models", "users", "version"] : ["account", "version"];
  const section = allowed.includes(wanted) ? wanted : admin ? "models" : "account";
  const on = (d.enabled_models || []).filter(m => m.kind !== "mock").length;
  const items = [
    [t("settings.nav.you"), "account", "user", t("account.title"), me.mfa ? null : t("settings.nav.mfa_off"), true],
    admin && [t("settings.nav.engine"), "models", "bot", t("settings.nav.models"), t("settings.nav.models_badge", { n: on })],
    admin && [t("settings.nav.people"), "users", "users", t("users.title"), users && (users.some(u => u.profile_problem) ? t("users.badge_problem") : users.length),
      users && users.some(u => u.profile_problem)],
    [t("settings.nav.installation"), "version", "box", t("version.title"), d.version],
  ].filter(Boolean);
  return html`<div class="settings">
    <div class="sethead"><h1>${t("settings.title")}</h1>
      <span class="small mut">${t("settings.signed_in", { name: me.user })} · ${admin ? t("users.admin") : t("users.user")}</span></div>
    <div class="setshell">
      <${Index} items=${items} section=${section} />
      <div class="setmain">
        ${section === "account" && html`<${AccountSection} me=${me} admin=${admin} onDone=${loadMe} />`}
        ${section === "models" && html`<${ModelsSection} d=${d} onDone=${load} />`}
        ${section === "users" && html`<${UsersSection} me=${me} users=${users} onDone=${loadMe} />`}
        ${section === "version" && (admin ? html`<${VersionCard} />` : html`<section class="learn">
          <h3>${t("version.title")}</h3><p>${t("about.version", { version: d.version })}</p></section>`)}
      </div>
    </div>
  </div>`;
}
