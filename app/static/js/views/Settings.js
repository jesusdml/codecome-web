// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState, useEffect } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { api, post, follow, ApiError } from "/static/js/api.js";
import { t, errText } from "/static/js/i18n.js";
import { profileName } from "/static/js/format.js";

const PH = ["1", "2", "3", "4", "5", "6"];
const phTitle = k => `${k} · ${t(`phase.${k}.title`)}`;

function LocalWarn() {
  return html`<div class="warnbox"><${Icon} name="warn" /> ${t("settings.local_warn")}</div>`;
}

const ARCHIVE_RE = /\.(zip|tgz|tar\.gz)$/i;

// PUT the raw file. XHR and not fetch: fetch has no upload progress.
function putFile(file, onProgress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open("PUT", "/api/upload");
    x.setRequestHeader("Content-Type", "application/octet-stream");
    x.upload.onprogress = e => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    x.onload = () => {
      let b = {};
      try { b = JSON.parse(x.responseText); } catch (e) { /* not JSON: generic error below */ }
      if (x.status === 401) { window.dispatchEvent(new Event("auth-lost")); reject(new Error("login")); return; }
      if (x.status >= 200 && x.status < 300) resolve(b); else reject(new ApiError(b.detail));
    };
    x.onerror = () => reject(new Error(t("upload.net_error")));
    x.send(file);
  });
}



// Empty WITHOUT archiving: folded away under the archive button, its own confirmation
// (type the project name + "everything is deleted for good"). No password: nothing is kept.
function ResetBox({ d, nothing, onDone }) {
  const [name, setName] = useState(""), [ack, setAck] = useState(false), [busy, setBusy] = useState(false);
  const [ok, setOk] = useState(""), [bad, setBad] = useState("");
  const ready = !busy && name.trim() === d.archive_confirm && ack;
  const go = async () => {
    if (!confirm(t("reset.last_chance", { name: d.archive_confirm }))) return;
    setBad(""); setOk(""); setBusy(true);
    try {
      const r = await post("/api/reset", { confirm: name.trim(), understood: ack });
      const job = await follow(r.id);
      if (job.status === "done") { setOk(t("reset.done", { files: (job.result || {}).files })); setName(""); setAck(false); onDone(); }
      else setBad(job.error ? errText(job.error) : t("upload.failed"));
    } catch (e) { setBad(e.message); }
    setBusy(false);
  };
  if (nothing && !ok) return null;  // nothing to empty (but keep showing the result once done)
  return html`<details class="resetbox" open=${!!ok || undefined}>
    <summary>${t("reset.summary")}</summary>
    <p class="small">${t("reset.hint")}</p>
    <label class="small">${t("archive.type_name", { name: d.archive_confirm })}
      <input class="pwfield mono" autocomplete="off" spellcheck="false" disabled=${busy} value=${name}
        placeholder=${d.archive_confirm} onInput=${e => setName(e.target.value)} /></label>
    <label class="small check"><input type="checkbox" disabled=${busy} checked=${ack} onChange=${e => setAck(e.target.checked)} />
      ${t("reset.ack")}</label>
    ${busy && html`<p class="small">${t("reset.working")}</p>`}
    ${ok && html`<p class="small c-ok">${ok}</p>`}
    ${bad && html`<p class="small c-bad">${bad}</p>`}
    <button class="btn danger outline" disabled=${!ready} onClick=${go}><${Icon} name="reset" /> ${t("reset.btn")}</button>
  </details>`;
}

// Archive & reset: admin only. Typing the project name + the password twice + the "I understand"
// box. The password is never stored: if it is lost, the archive cannot be opened.
function ArchiveCard({ d, onDone }) {
  const [name, setName] = useState(""), [pw, setPw] = useState(""), [pw2, setPw2] = useState("");
  const [ack, setAck] = useState(false), [busy, setBusy] = useState(false), [ok, setOk] = useState(""), [bad, setBad] = useState("");
  const min = d.archive_min_password;
  const nothing = d.src_empty;
  const problem = !name ? "" : name.trim() !== d.archive_confirm ? t("archive.name_mismatch")
    : pw && pw.length < min ? t("error.password_too_short", { min }) : pw2 && pw !== pw2 ? t("archive.pw_mismatch") : "";
  const ready = d.can_edit && !busy && !nothing && name.trim() === d.archive_confirm && pw.length >= min && pw === pw2 && ack;
  const go = async () => {
    setBad(""); setOk(""); setBusy(true);
    try {
      const r = await post("/api/archive", { confirm: name.trim(), password: pw });
      setPw(""); setPw2("");
      const job = await follow(r.id);
      if (job.status === "done") {
        setOk(t("archive.done", { id: (job.result || {}).archive, files: (job.result || {}).files }));
        setName(""); setAck(false); onDone();
      } else setBad(job.error ? errText(job.error) : t("upload.failed"));
    } catch (e) { setBad(e.message); }
    setBusy(false);
  };
  const off = !d.can_edit || busy || nothing;
  return html`<section class="learn danger archive">
    <h3>${t("settings.reset")}</h3>
    <p class="small mut">${t("archive.hint")}</p>
    ${!d.can_edit && html`<p class="small c-warn">${t("archive.admin_only")}</p>`}
    ${d.can_edit && nothing && html`<p class="small mut">${t("archive.nothing")}</p>`}
    <label class="small">${t("archive.type_name", { name: d.archive_confirm })}
      <input class="pwfield mono" autocomplete="off" spellcheck="false" disabled=${off} value=${name}
        placeholder=${d.archive_confirm} onInput=${e => setName(e.target.value)} /></label>
    <label class="small">${t("archive.password", { min })}
      <input type="password" class="pwfield" autocomplete="new-password" disabled=${off} value=${pw} onInput=${e => setPw(e.target.value)} /></label>
    <label class="small">${t("archive.password2")}
      <input type="password" class="pwfield" autocomplete="new-password" disabled=${off} value=${pw2} onInput=${e => setPw2(e.target.value)} /></label>
    <label class="small check"><input type="checkbox" disabled=${off} checked=${ack} onChange=${e => setAck(e.target.checked)} />
      ${t("archive.ack")}</label>
    <p class="small mut">${t("archive.http_note")}</p>
    ${problem && html`<p class="small c-warn">${problem}</p>`}
    ${busy && html`<p class="small">${t("archive.working")}</p>`}
    ${ok && html`<p class="small c-ok">${ok}</p>`}
    ${bad && html`<p class="small c-bad">${bad}</p>`}
    <button class="btn danger" disabled=${!ready} onClick=${go}><${Icon} name="reset" /> ${t("settings.reset_btn")}</button>
    ${d.can_edit && html`<${ResetBox} d=${d} nothing=${nothing} onDone=${onDone} />`}
  </section>`;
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
    if (apiKey) body.api_key = apiKey;
    try {
      await api(`/api/settings/providers/${editing ? editing.id : id}`, { method: "PUT",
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
      <input type="text" value=${baseUrl} placeholder="http://localhost:11434" onInput=${e => setBaseUrl(e.target.value)} /></label>`}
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

function ModelForm({ providerId, onDone }) {
  const [name, setName] = useState(""), [label, setLabel] = useState(""), [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const add = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    try {
      await api(`/api/settings/providers/${providerId}/models`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, label: label || name }) });
      setName(""); setLabel(""); onDone();
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  return html`<form class="modelform" onSubmit=${add}>
    <label class="small">${t("providers.model_name")}<input type="text" value=${name} required
      placeholder="llama3.1:8b" onInput=${e => setName(e.target.value)} /></label>
    <label class="small">${t("providers.model_label")}<input type="text" value=${label}
      placeholder="Llama 3.1 8B" onInput=${e => setLabel(e.target.value)} /></label>
    <button class="btn small primary" disabled=${busy || !name}>${t("providers.model_add")}</button>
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
      const r = await post(`/api/settings/providers/${provider.id}/discover`, {});
      const job = await follow(r.id);
      if (job.status !== "done") { setErr(job.error ? errText(job.error) : t("upload.failed")); setBusy(false); return; }
      const models = job.result.models || [];
      setFound(models);
      setPicked(new Set(models.map(m => m.id)));
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  const add = async () => {
    setBusy(true);
    for (const m of found.filter(x => picked.has(x.id))) {
      await api(`/api/settings/providers/${provider.id}/models`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: m.id, label: m.label }) });
    }
    setFound(null); setBusy(false); onDone();
  };
  const toggle = id => setPicked(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  return html`<div class="discoverbox">
    ${!found && html`<button type="button" class="btn small" disabled=${busy} onClick=${go}>
      <${Icon} name="search" /> ${t("providers.discover")}</button>`}
    ${err && html`<div class="c-bad small">${err}</div>`}
    ${found && html`<div>
      <p class="small mut">${found.length ? t("providers.discover_found", { n: found.length }) : t("providers.discover_none")}</p>
      ${found.map(m => html`<label class="small check">
        <input type="checkbox" checked=${picked.has(m.id)} onChange=${() => toggle(m.id)} />
        <b>${m.label}</b> <span class="mono small mut">${m.id}</span></label>`)}
      <div class="modalbtns">
        <button type="button" class="btn" disabled=${busy} onClick=${() => setFound(null)}>${t("assume.cancel")}</button>
        ${!!found.length && html`<button type="button" class="btn primary" disabled=${busy || !picked.size} onClick=${add}>
          ${t("providers.discover_add")}</button>`}
      </div>
    </div>`}
  </div>`;
}

function ProviderModels({ provider, editable, onDone }) {
  const models = Object.entries(provider.models || {});
  const toggle = async (name, enabled) => {
    const m = provider.models[name];
    await api(`/api/settings/providers/${provider.id}/models`, { method: "PUT",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name, label: m.label, enabled }) });
    onDone();
  };
  const remove = async name => {
    if (!confirm(t("providers.model_remove_confirm", { name }))) return;
    await api(`/api/settings/providers/${provider.id}/models`, { method: "DELETE",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
    onDone();
  };
  return html`<div>
    <div class="modellist">
      ${!models.length && html`<p class="small mut">${t("providers.model_none")}</p>`}
      ${models.map(([name, m]) => html`<div class=${"modelrow" + (m.enabled ? "" : " off")}>
        <input type="checkbox" disabled=${!editable} checked=${m.enabled} aria-label=${m.label}
          onChange=${e => toggle(name, e.target.checked)} />
        <b>${m.label}</b> <span class="mono small mut">${name}</span>
        ${editable && html`<button type="button" class="btn small danger outline" onClick=${() => remove(name)}>${t("archive.delete")}</button>`}
      </div>`)}
    </div>
    ${editable && html`<${DiscoverModels} provider=${provider} onDone=${onDone} />`}
    ${editable && html`<${ModelForm} providerId=${provider.id} onDone=${onDone} />`}
  </div>`;
}

function ProvidersCard({ d, onDone }) {
  const [adding, setAdding] = useState(false), [editing, setEditing] = useState(null);
  const [open, setOpen] = useState(() => new Set()), [err, setErr] = useState("");
  const toggleOpen = id => setOpen(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const del = async p => {
    if (!confirm(t("providers.delete_confirm", { label: p.label }))) return;
    try { await api(`/api/settings/providers/${p.id}`, { method: "DELETE" }); onDone(); }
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
          <span class="grow"></span>
          ${p.kind === "mock"
            ? html`<span class="small mut">${t("providers.mock_hint")}</span>`
            : html`<button type="button" class="btn small" onClick=${() => setEditing(p)}>${t("providers.edit")}</button>
              <button type="button" class="btn small danger outline" onClick=${() => del(p)}>${t("archive.delete")}</button>`}
        </div>
        ${editing && editing.id === p.id && html`<${ProviderForm} editing=${editing} onCancel=${close} onDone=${() => { close(); onDone(); }} />`}
        ${open.has(p.id) && !(editing && editing.id === p.id) && html`<div class="providermodels">
          <h4 class="small mut">${t("providers.models_title")}</h4>
          <p class="small mut">${t("providers.models_hint")}</p>
          <${ProviderModels} provider=${p} editable=${p.kind !== "mock"} onDone=${onDone} />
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
function ProfileCreateForm({ onDone, onCancel }) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const save = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    try {
      await api(`/api/settings/profiles/${name}`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: "{}" });
      onDone();
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  return html`<form class="profileform" onSubmit=${save}>
    <label class="small">${t("profiles.name")}<input type="text" value=${name} required
      spellcheck="false" maxlength="60" placeholder="my-profile" onInput=${e => setName(e.target.value)} /></label>
    ${err && html`<div class="c-bad small">${err}</div>`}
    <div class="modalbtns">
      <button type="button" class="btn" disabled=${busy} onClick=${onCancel}>${t("assume.cancel")}</button>
      <button class="btn primary" disabled=${busy || !name}>${t("profiles.save")}</button>
    </div>
  </form>`;
}

function PhaseRow({ profile, phase, combos, ro, onDone }) {
  const cur = (profile.phase_models || {})[phase] || "";
  const pick = async e => {
    const value = e.target.value || null;
    await api(`/api/settings/profiles/${profile.name}/phases/${phase}`, { method: "PUT",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ model: value }) });
    onDone();
  };
  return html`<div class=${"phaserow" + (cur ? " " + tintClass(cur, combos) : "")}>
    <span>${phTitle(phase)}</span>
    <select disabled=${ro} value=${cur} onChange=${pick}>
      <option value="">${t("settings.none")}</option>
      ${combos.map(m => html`<option value=${m.provider_id + "/" + m.model}>
        ${m.provider_label} / ${m.label}${m.kind === "local" ? " ⚠" : ""}</option>`)}
    </select>
  </div>`;
}

// Edit popup: rename + enabled, and the "Assigned model per phase" grid that used to sit inline.
// `profile` is looked up fresh from `d.profiles` by the caller on every render, so a phase pick
// made inside this dialog (which saves instantly) shows up here right away, not just after closing.
function ProfileEditDialog({ profile, combos, ro, onClose, onDone }) {
  const [name, setName] = useState(profile.name);
  const [enabled, setEnabled] = useState(profile.enabled);
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  useEffect(() => {
    const esc = e => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  const localPicked = PH.some(k => {
    const cur = (profile.phase_models || {})[k];
    const m = cur && combos.find(x => x.provider_id + "/" + x.model === cur);
    return m && m.kind === "local";
  });
  const save = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    const body = { enabled };
    if (name !== profile.name) body.new_name = name;
    try {
      await api(`/api/settings/profiles/${profile.name}`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      onDone(); onClose();
    } catch (x) { setErr(x.message); setBusy(false); }
  };
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(); }}>
    <form class="modal" role="dialog" aria-modal="true" aria-labelledby="profile-edit-title" onSubmit=${save}>
      <h3 id="profile-edit-title">${t("profiles.edit")} · ${profileName(profile.name)}</h3>
      <label class="small">${t("profiles.name")}<input type="text" value=${name} required disabled=${ro}
        spellcheck="false" maxlength="60" onInput=${e => setName(e.target.value)} /></label>
      <label class="small check"><input type="checkbox" disabled=${ro} checked=${enabled} onChange=${e => setEnabled(e.target.checked)} />
        ${t("settings.enabled")}</label>
      <p class="small mut">${t("settings.defaults")}. ${t("settings.defaults_hint")}</p>
      <div class="phasegrid">
        ${PH.map(k => html`<${PhaseRow} profile=${profile} phase=${k} combos=${combos} ro=${ro} onDone=${onDone} />`)}
      </div>
      ${localPicked && html`<${LocalWarn} />`}
      ${err && html`<div class="c-bad small">${err}</div>`}
      <div class="modalbtns">
        <button type="button" class="btn" disabled=${busy} onClick=${onClose}>${t("assume.close")}</button>
        <button class="btn primary" disabled=${busy || ro}>${t("profiles.save")}</button>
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

function ProfileRow({ profile, isActive, onActivate, onEdit, onDelete }) {
  return html`<div class="profilerow">
    <b>${profileName(profile.name)}</b> <span class="mono small mut">${profile.name}</span>
    ${!profile.enabled && html`<span class="small mut">${t("profile.disabled_suffix")}</span>`}
    ${isActive && html`<span class="tag ok">${t("settings.is_active")}</span>`}
    <span class="grow"></span>
    ${!isActive && html`<button type="button" class="btn small" onClick=${onActivate}>${t("settings.make_active")}</button>`}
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
    try { await api(`/api/settings/profiles/${name}`, { method: "DELETE" }); onDone(); }
    catch (x) { setErr(x.message); }
  };
  const editingProfile = editingName && d.profiles.find(p => p.name === editingName);
  const activatingProfile = activating && d.profiles.find(p => p.name === activating);
  return html`<section class="learn">
    <h3>${t("profiles.title")}</h3>
    <p class="small mut">${t("profiles.hint")}</p>
    <div class="profilelist">
      ${d.profiles.map(p => html`<${ProfileRow} profile=${p} isActive=${p.name === d.default_profile}
        onActivate=${() => setActivating(p.name)} onEdit=${() => setEditingName(p.name)} onDelete=${() => del(p.name)} />`)}
    </div>
    ${err && html`<div class="c-bad small">${err}</div>`}
    ${adding
      ? html`<${ProfileCreateForm} onCancel=${() => setAdding(false)} onDone=${() => { setAdding(false); onDone(); }} />`
      : html`<button type="button" class="btn" onClick=${() => setAdding(true)}>${t("profiles.add")}</button>`}
    ${editingProfile && html`<${ProfileEditDialog} profile=${editingProfile} combos=${d.enabled_models} ro=${ro}
      onClose=${() => setEditingName(null)} onDone=${onDone} />`}
    ${activatingProfile && html`<${ActivateDialog} profile=${activatingProfile}
      onClose=${() => setActivating(null)} onDone=${onDone} />`}
  </section>`;
}

function UploadCard({ d, onDone }) {
  const [file, setFile] = useState(null), [pw, setPw] = useState(""), [stage, setStage] = useState(""), [proj, setProj] = useState("");
  const [pct, setPct] = useState(0), [ok, setOk] = useState(""), [bad, setBad] = useState(""), [over, setOver] = useState(false);
  const busy = stage === "sending" || stage === "extracting";
  const blocked = !d.can_edit ? t("upload.admin_only") : !d.src_empty ? t("upload.empty_src") : "";
  const off = !!blocked || busy;
  const pick = f => {
    setBad(""); setOk(""); setFile(null);
    if (!f) return;
    if (!ARCHIVE_RE.test(f.name)) { setBad(t("upload.bad_ext")); return; }
    if (f.size > d.upload_max_mb * 1048576) { setBad(t("error.upload_too_large", { max_mb: d.upload_max_mb })); return; }
    setFile(f);
    // A starting point for the new audit's name: the file name without extension or "-main"/"-master".
    setProj(f.name.replace(/\.(zip|tgz|tar\.gz)$/i, "").replace(/[-_](main|master)$/i, "").replace(/[^\p{L}\p{N} ._-]+/gu, "-").slice(0, 80));
  };
  const projOk = /^[\p{L}\p{N}_][\p{L}\p{N}_ .-]{0,79}$/u.test(proj.trim()) && !/[ .]$/.test(proj.trim());
  const isZip = file && /\.zip$/i.test(file.name);
  const go = async () => {
    setBad(""); setOk(""); setStage("sending"); setPct(0);
    try {
      const up = await putFile(file, setPct);
      setStage("extracting");
      const r = await post(`/api/upload/${up.id}/extract`, { project: proj.trim(), ...(isZip && pw ? { password: pw } : {}) });
      setPw("");
      const job = await follow(r.id);
      if (job.status === "done") {
        const res = job.result || {};
        setStage("done"); setFile(null);
        setOk(t("upload.done", { files: res.files, mb: ((res.bytes || 0) / 1048576).toFixed(1) }) + " " + t("upload.named", { name: res.project || proj }));
        onDone();
      } else {
        setStage(""); setBad(job.error ? errText(job.error) : t("upload.failed"));
      }
    } catch (e) { setStage(""); setBad(e.message); }
  };
  // The bundled sample project: the server prepares it as a pending upload, then it goes through the
  // same extract step as a file of your own (a first try needs no archive at hand).
  const useSample = async () => {
    setBad(""); setOk(""); setStage("extracting");
    try {
      const up = await post("/api/upload/sample", {});
      const r = await post(`/api/upload/${up.id}/extract`, { project: "Sample app" });
      const job = await follow(r.id);
      if (job.status === "done") {
        const res = job.result || {};
        setStage("done"); setFile(null);
        setOk(t("upload.done", { files: res.files, mb: ((res.bytes || 0) / 1048576).toFixed(1) }) + " " + t("upload.named", { name: res.project || "Sample app" }));
        onDone();
      } else {
        setStage(""); setBad(job.error ? errText(job.error) : t("upload.failed"));
      }
    } catch (e) { setStage(""); setBad(e.message); }
  };
  const drop = e => { e.preventDefault(); setOver(false); if (!off) pick(e.dataTransfer.files[0]); };
  return html`<section class="learn upload">
    <h3>${t("upload.title")}</h3>
    <p class="small mut">${t("upload.hint")}</p>
    <label class=${"dropzone" + (off ? "" : " live") + (over ? " over" : "")} aria-disabled=${off ? "true" : "false"}
      onDragOver=${e => { e.preventDefault(); if (!off) setOver(true); }} onDragLeave=${() => setOver(false)} onDrop=${drop}>
      <input type="file" hidden disabled=${off} accept=".zip,.tgz,.tar.gz,application/zip,application/gzip"
        onChange=${e => pick(e.target.files[0])} />
      <span class="dzicon"><${Icon} name="upload" /></span>
      <span>${file ? html`<b class="mono">${file.name}</b> · ${(file.size / 1048576).toFixed(1)} MB` : t("upload.drop")}</span>
      <span class="small mut mono">.tar.gz · .tgz · .zip · ≤ ${d.upload_max_mb} MB</span>
    </label>
    ${file && !busy && html`<label class="small">${t("upload.project")}
      <input class="pwfield" autocomplete="off" spellcheck="false" maxlength="80" value=${proj} onInput=${e => setProj(e.target.value)} /></label>
      <p class="small mut">${t("upload.project_hint")}</p>
      ${proj && !projOk && html`<p class="small c-warn">${t("error.project_name_invalid")}</p>`}`}
    ${isZip && !busy && html`<label class="small">${t("upload.password")}
      <input type="password" class="pwfield" autocomplete="off" value=${pw} onInput=${e => setPw(e.target.value)} /></label>
      <p class="small mut">${t("upload.password_hint")}</p>`}
    ${blocked && html`<p class="small c-warn">${blocked}</p>`}
    ${stage === "sending" && html`<p class="small"><progress max="1" value=${pct}></progress> ${t("upload.sending", { pct: Math.round(pct * 100) })}</p>`}
    ${stage === "extracting" && html`<p class="small">${t("upload.extracting")}</p>`}
    ${ok && html`<p class="small c-ok">${ok} <a href="#/">${t("report.back")} →</a></p>`}
    ${bad && html`<p class="small c-bad">${bad}</p>`}
    <button class="btn primary" disabled=${off || !file || !projOk} onClick=${go}><${Icon} name="upload" /> ${t("upload.btn")}</button>
    <button class="btn" disabled=${off} onClick=${useSample}>${t("upload.sample_btn")}</button>
    <p class="small mut">${t("upload.sample_hint")}</p>
  </section>`;
}

export function Settings() {
  const [d, setD] = useState(null), [err, setErr] = useState("");
  const load = async () => {
    try { const r = await api("/api/settings"); setD(r); }
    catch (e) { setErr(e.message); }
  };
  useEffect(() => { load(); }, []);
  if (err && !d) return html`<p class="c-bad">${err}</p>`;
  if (!d) return html`<p class="mut">…</p>`;
  const ro = !d.can_edit;
  return html`<div class="settings">
    <p><a href="#/">← ${t("report.back")}</a></p>
    <h2>${t("settings.title")}</h2>
    ${ro && html`<div class="banner">${t("settings.readonly")}</div>`}

    ${d.can_edit && html`<${ProvidersCard} d=${d} onDone=${load} />`}
    ${d.can_edit && html`<${ProfilesCard} d=${d} onDone=${load} />`}

    <div class="setrow two">
      <${ArchiveCard} d=${d} onDone=${load} />
      <${UploadCard} d=${d} onDone=${load} />
    </div>

    <p class="small mut">${t("about.version", { version: d.version })}</p>

    ${d.updated_by && html`<p class="small mut">${t("settings.updated", { who: d.updated_by, when: new Date(d.updated_at * 1000).toLocaleString() })}</p>`}
  </div>`;
}
