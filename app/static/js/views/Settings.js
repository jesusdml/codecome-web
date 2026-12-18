// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState, useEffect, useRef } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { api, post, follow } from "/static/js/api.js";
import { t, errText, lang } from "/static/js/i18n.js";
import { profileName, tok, effOut } from "/static/js/format.js";
import { PageHero } from "/static/js/components/PageHero.js";
import { VersionCard } from "/static/js/components/VersionCard.js";
import { AccountCard } from "/static/js/components/AccountCard.js";
import { UsersCard } from "/static/js/components/UsersCard.js";
import { ProfileNotice } from "/static/js/profiles.js";
import { usePoll } from "/static/js/poll.js";
import { Help } from "/static/js/components/Help.js";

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

// An API key is masked but is NOT a password field: browsers take a password field for a sign-in and
// fill it (and the text field before it) with the saved login, whatever autocomplete says. Where the
// text cannot be masked by the stylesheet it stays a password field: never shown in clear.
const MASKABLE = !!(window.CSS && CSS.supports("-webkit-text-security", "disc"));
function KeyInput({ id, value, placeholder, onInput }) {
  return html`<input id=${id} type=${MASKABLE ? "text" : "password"} class=${MASKABLE ? "secret" : ""}
    autocomplete=${MASKABLE ? "off" : "new-password"} autocapitalize="off" spellcheck="false"
    onCopy=${e => e.preventDefault()} onCut=${e => e.preventDefault()} onDragStart=${e => e.preventDefault()}
    data-lpignore="true" data-1p-ignore="true" value=${value} placeholder=${placeholder} onInput=${onInput} />`;
}

// A field of the provider window: its name, the "?" that explains it, and the control.
function Field({ id, label, help, children }) {
  return html`<div class="hfield">
    <div class="hhead">${id ? html`<label class="small" for=${id}>${label}</label>` : html`<span class="small">${label}</span>`}
      <${Help} text=${help} /></div>
    ${children}
  </div>`;
}

// The window around adding or editing a provider. Escape and a click outside ask to leave it.
function ProviderWindow({ title, onLeave, children }) {
  const leave = useRef(onLeave), box = useRef(null);
  leave.current = onLeave;
  useEffect(() => {
    // The first field when there is one to fill in, else the window itself: Tab starts inside it.
    (box.current.querySelector("[autofocus]") || box.current).focus();
    const esc = e => { if (e.key === "Escape") leave.current(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, []);
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) leave.current(); }}>
    <div class="modal wide provmodal" ref=${box} tabindex="-1" role="dialog" aria-modal="true" aria-labelledby="provider-window-title">
      <h3 id="provider-window-title">${title}</h3>
      ${children}
    </div>
  </div>`;
}

// Creating a provider: the connection only. Changing one later is the editor below (a draft with Save).
function ProviderForm({ onDone, onCancel }) {
  const [kind, setKind] = useState("local"), [id, setId] = useState(""), [label, setLabel] = useState("");
  const [baseUrl, setBaseUrl] = useState(""), [apiKey, setApiKey] = useState(""), [color, setColor] = useState(COLORS[0]);
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const save = async e => {
    e.preventDefault();
    setErr(""); setBusy(true);
    const body = { kind, label: label || id, base_url: kind === "local" ? (baseUrl || null) : null, color, create: true };
    if (apiKey) body.api_key = apiKey;
    try {
      await api(`/api/settings/providers/${encodeURIComponent(id)}`, { method: "PUT",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      onDone(id);
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  const leave = () => {
    if (busy || ((id || label || baseUrl || apiKey) && !confirm(t("providers.leave_unsaved")))) return;
    onCancel();
  };
  return html`<${ProviderWindow} title=${t("providers.add")} onLeave=${leave}>
    <form class="provform" onSubmit=${save}>
    <div class="provbody profileform">
      <${Field} label=${t("providers.type")} help=${t("providers.help_type")}>
        <div class="kindgrid">
          ${PROVIDER_KINDS.map(k => html`<button type="button" class=${"kindcard" + (kind === k.key ? " on" : "")}
              onClick=${() => setKind(k.key)}>
            <${Icon} name=${k.icon} /><b>${k.label()}</b><span class="small mut">${k.hint()}</span></button>`)}
        </div>
      <//>
      <${Field} id="pf-id" label=${t("providers.id")} help=${t("providers.help_id")}>
        <input id="pf-id" type="text" value=${id} required autofocus
          spellcheck="false" maxlength="60" placeholder="laptop-ollama" onInput=${e => setId(e.target.value)} /><//>
      <${Field} id="pf-label" label=${t("providers.label")} help=${t("providers.help_name")}>
        <input id="pf-label" type="text" value=${label} required
          placeholder="Laptop Ollama" onInput=${e => setLabel(e.target.value)} /><//>
      <${Field} label=${t("providers.color")} help=${t("providers.help_color")}>
        <${ColorPicker} value=${color} onPick=${setColor} /><//>
      ${kind === "local" && html`<${Field} id="pf-url" label=${t("providers.base_url")} help=${t("providers.help_url")}>
        <input id="pf-url" type="text" value=${baseUrl} placeholder="http://localhost:11434/v1" onInput=${e => setBaseUrl(e.target.value)} /><//>`}
      <${Field} id="pf-key" label=${t("providers.api_key")} help=${t("providers.help_key")}>
        <${KeyInput} id="pf-key" value=${apiKey} placeholder=${t("providers.api_key_placeholder")}
          onInput=${e => setApiKey(e.target.value)} /><//>
      <p class="small mut">${t("providers.api_key_hint")}</p>
      ${err && html`<div class="c-bad small" role="alert">${err}</div>`}
    </div>
    <div class="savebar">
      <span class="grow"></span>
      <button type="button" class="btn" disabled=${busy} onClick=${leave}>${t("assume.cancel")}</button>
      <button class="btn primary" disabled=${busy || !label || !id}>${t("providers.save")}</button>
    </div>
    </form>
  <//>`;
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

// Read only: what each model of the provider is and what it will get. Changing anything is under Edit.
function ModelSpecList({ provider, active, listed }) {
  const models = Object.entries(provider.models || {});
  if (!models.length) return html`<p class="small mut">${t("providers.model_none")}</p>`;
  const phasesOf = name => active ? Object.entries(active.phase_models || {})
    .filter(([, v]) => v === `${provider.id}/${name}`).map(([k]) => k).sort() : [];
  return html`<div class="modellist specs">
    ${models.map(([name, m]) => {
      const ph = phasesOf(name), local = provider.kind === "local", out = effOut(m);
      return html`<div class=${"modelrow spec" + (m.enabled ? "" : " off")}>
        <span class=${"dot " + (m.enabled ? "on" : "off")} aria-hidden="true"></span>
        <b>${m.label}</b> <span class="mono small mut">${name}</span>
        ${!m.enabled && html`<span class="tag">${t("providers.tag_off")}</span>`}
        ${provider.kind !== "mock" && (m.price ? html`<span class="tag">${t("providers.tag_price_set")}</span>`
          : (listed || {})[name] ? html`<span class="tag">${t("providers.tag_price_file")}</span>`
          : provider.kind === "anthropic" && html`<span class="tag warn">${t("providers.tag_no_price")}</span>`)}
        ${ph.length > 0 && html`<span class="tag lock">${t("providers.used_by_active", { phases: ph.join(", ") })}</span>`}
        ${local && !m.context && html`<span class="tag warn" title=${t("providers.hint_default_ctx")}>${t("providers.tag_default_ctx")}</span>`}
        ${local && html`<span class="small mut">${t("providers.col_context")} <b>${tok(m.context || 65536)}</b> <span class="mono">${(m.context || 65536).toLocaleString(lang)}</span></span>
          <span class="small mut">${t("providers.col_output")} <b>${tok(out.value)}</b>${out.capped ? " " + t("providers.output_capped", { set: tok(out.set) }) : ""}</span>`}
      </div>`;
    })}
  </div>`;
}

// ---------- The provider editor: a DRAFT with an explicit Save (user, 2026-12-09: no save on change) ----------
// Nothing is sent until Save. Save goes in order: the connection, then one call per changed model, then the
// removals, one at a time; each row says how it went and a failed one keeps its draft so Save retries only it.
const MODELS_MAX = 300;  // the server refuses a new model beyond this (app/providers.py MODELS_MAX)
const CTX_CHIPS = [65536, 131072, 262144, 1048576], OUT_CHIPS = [4096, 8192, 16384, 32768];
const JSON_H = { "Content-Type": "application/json" };
const modelUrl = id => `/api/settings/providers/${encodeURIComponent(id)}/models`;
const draftOf = p => Object.fromEntries(Object.entries(p.models || {}).map(([n, m]) =>
  [n, { label: m.label, enabled: !!m.enabled, context: m.context || null, output: m.output || null, price: m.price || null }]));
const PRICE_KEYS = ["input", "output", "cache_read", "cache_write"];
const priceLabels = () => ({ input: t("providers.price_input"), output: t("providers.price_output"),
  cache_read: t("providers.price_cache_read"), cache_write: t("providers.price_cache_write") });
// What the fields say: null = no price, undefined = half filled (input and output go together).
const priceBody = price => {
  const got = PRICE_KEYS.filter(k => price && price[k] !== "" && price[k] != null);
  if (!got.length) return null;
  if (!got.includes("input") || !got.includes("output")) return undefined;
  return Object.fromEntries(got.map(k => [k, Number(price[k])]));
};
const sameModel = (a, b) => !!b && a.label === b.label && a.enabled === b.enabled
  && (a.context || null) === (b.context || null) && (a.output || null) === (b.output || null)
  && JSON.stringify(priceBody(a.price)) === JSON.stringify(priceBody(b.price));

function Chips({ values, current, onPick }) {
  return html`<span class="chips">${values.map(v => html`<button type="button" class=${"chipbtn" + (current === v ? " on" : "")} aria-pressed=${current === v}
    onClick=${() => onPick(v)}>${tok(v)}</button>`)}</span>`;
}

// "Discover models": queues a worker-side listing of the endpoint; what is picked goes into the draft, OFF.
function DiscoverModels({ provider, have, room, onAdd }) {
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  const [found, setFound] = useState(null), [picked, setPicked] = useState(() => new Set()), [q, setQ] = useState("");
  const go = async () => {
    setErr(""); setBusy(true); setFound(null); setQ("");
    try {
      const r = await post(`/api/settings/providers/${encodeURIComponent(provider.id)}/discover`, {});
      const job = await follow(r.id);
      if (job.status !== "done") { setErr(job.error ? errText(job.error) : t("upload.failed")); setBusy(false); return; }
      setFound(job.result.models || []);
      setPicked(new Set());  // nothing pre-ticked: the admin picks the few worth having
    } catch (x) { setErr(x.message); }
    setBusy(false);
  };
  const needle = q.trim().toLowerCase();
  const shown = found ? found.filter(m => !needle || m.id.toLowerCase().includes(needle) || String(m.label || "").toLowerCase().includes(needle)) : [];
  const free = shown.filter(m => !have(m.id) && !picked.has(m.id));
  const toggle = id => setPicked(s => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const tickAll = () => setPicked(s => { const n = new Set(s); free.slice(0, Math.max(0, room - n.size)).forEach(m => n.add(m.id)); return n; });
  const add = () => { onAdd(found.filter(x => picked.has(x.id))); setFound(null); setPicked(new Set()); };
  return html`<div class="discoverbox">
    ${!found && html`<div class="hfield"><div class="hhead"><button type="button" class="btn small" disabled=${busy} onClick=${go}>
      <${Icon} name="search" /> ${t("providers.discover")}</button><${Help} text=${t("providers.help_discover")} /></div></div>`}
    ${err && html`<div class="c-bad small">${err}</div>`}
    ${found && html`<div>
      <p class="small mut">${found.length ? t("providers.discover_found", { n: found.length }) : t("providers.discover_none")}
        ${" " + t("providers.discover_off_hint")}</p>
      ${found.length > 0 && html`<div class="adjrow">
        <input type="search" aria-label=${t("providers.discover_search")} placeholder=${t("providers.discover_search")} value=${q}
          onInput=${e => setQ(e.target.value)} onKeyDown=${e => { if (e.key === "Enter") e.preventDefault(); }} />
        <span class="small mut" aria-live="polite">${t("providers.discover_match", { n: shown.length, total: found.length })}</span>
        <button type="button" class="btn small" disabled=${!free.length || room <= picked.size} onClick=${tickAll}>
          ${t("providers.discover_tick_all", { n: Math.min(free.length, Math.max(0, room - picked.size)) })}</button>
      </div>`}
      ${room < 50 && html`<p class="small c-warn">${t("providers.discover_room", { n: Math.max(0, room) })}</p>`}
      <div class="discoverlist">
        ${shown.map(m => html`<label class="small check" key=${m.id}>
          <input type="checkbox" checked=${picked.has(m.id)} disabled=${have(m.id) || (!picked.has(m.id) && picked.size >= room)}
            onChange=${() => toggle(m.id)} />
          <b>${m.label}</b> <span class="mono small mut">${m.id}</span>
          ${have(m.id) && html`<span class="tag">${t("providers.discover_in_list")}</span>`}</label>`)}
      </div>
      <div class="modalbtns">
        <button type="button" class="btn" onClick=${() => { setFound(null); setPicked(new Set()); }}>${t("assume.cancel")}</button>
        ${!!found.length && html`<button type="button" class="btn primary" disabled=${!picked.size} onClick=${add}>
          ${t("providers.discover_add_ticked", { n: picked.size })}</button>`}
      </div>
    </div>`}
  </div>`;
}

function ProviderEditor({ provider: p, profiles, listed, onClose, onReload }) {
  const local = p.kind === "local";
  const [baseConn, setBaseConn] = useState(() => ({ kind: p.kind, label: p.label, base_url: p.base_url || "", color: p.color }));
  const [conn, setConn] = useState(() => ({ kind: p.kind, label: p.label, base_url: p.base_url || "", color: p.color, api_key: "" }));
  const [base, setBase] = useState(() => draftOf(p)), [draft, setDraft] = useState(() => draftOf(p));
  const [adj, setAdj] = useState(() => new Set()), [res, setRes] = useState({});
  const [busy, setBusy] = useState(false), [connErr, setConnErr] = useState(""), [addErr, setAddErr] = useState("");
  const [nn, setNn] = useState(""), [nl, setNl] = useState(""), [nc, setNc] = useState("65536"), [mq, setMq] = useState("");
  const { data: lock } = usePoll(() => api("/api/settings/model-lock"), 4000);
  const locked = n => !!lock && (lock.combos || []).includes(`${p.id}/${n}`);
  const keyAlreadySet = p.api_key && p.api_key.set;
  // A new address with a saved key: the server wants the key typed again, or given up.
  const sameUrl = u => (u || "").replace(/\/+$/, "").replace(/^[a-z]+:\/\/[^/]*/i, m => m.toLowerCase());
  const rebind = conn.kind === "local" && !!conn.base_url && (p.has_api_key || keyAlreadySet)
    && sameUrl(conn.base_url) !== sameUrl(baseConn.kind === "local" ? baseConn.base_url : "");
  const [forgetKey, setForgetKey] = useState(false);
  const connChanged = ["kind", "label", "base_url", "color"].some(k => conn[k] !== baseConn[k]) || !!conn.api_key;
  const changed = n => { const m = draft[n]; return !!m && (!!m._new || !!m._removed || !sameModel(m, base[n])); };
  const names = Object.keys(draft), pending = names.filter(changed);
  const mneedle = names.length > 8 ? mq.trim().toLowerCase() : "";  // the search box only exists above 8 models
  const shownNames = names.filter(n => !mneedle || n.toLowerCase().includes(mneedle) || String(draft[n].label || "").toLowerCase().includes(mneedle));
  const count = pending.length + (connChanged ? 1 : 0);
  const failed = Object.values(res).filter(r => r.err).length, done = Object.values(res).filter(r => r.ok).length;
  // An empty or non-numeric field is "no change", never a stored null.
  const num = (e, fn) => { const v = Number(e.target.value); if (e.target.value !== "" && Number.isFinite(v) && v > 0) fn(v); };
  const set = (n, patch) => setDraft(d => ({ ...d, [n]: { ...d[n], ...patch } }));
  const inUse = n => usedBy(profiles, v => v === `${p.id}/${n}`);
  const toggleAdj = n => setAdj(s => { const x = new Set(s); x.has(n) ? x.delete(n) : x.add(n); return x; });
  const toggleOn = (n, box) => {
    const on = box.checked, used = on ? "" : inUse(n);
    if (used && !confirm(t("providers.model_off_confirm", { name: n }) + used)) { box.checked = true; return; }
    set(n, { enabled: on });
  };
  const remove = n => {
    if (inUse(n) && !confirm(t("providers.model_remove_confirm", { name: n }) + inUse(n))) return;
    if (draft[n]._new) {
      setDraft(d => { const x = { ...d }; delete x[n]; return x; });
      setAdj(a => { const x = new Set(a); x.delete(n); return x; });
      setRes(r => { const x = { ...r }; delete x[n]; return x; });
    }
    else set(n, { _removed: true });
  };
  const addOne = () => {
    setAddErr("");
    const n = nn.trim();
    if (!n) return;
    if (draft[n] && !draft[n]._removed) { setAddErr(t("providers.model_exists")); return; }
    if (draft[n]) set(n, { _removed: false, ...(nl ? { label: nl.slice(0, 60) } : {}) });
    else setDraft(d => ({ ...d, [n]: { label: (nl || n).slice(0, 60), enabled: true, context: local && nc ? Number(nc) : null, output: null, price: null, _new: true } }));
    setNn(""); setNl("");
  };
  const addFound = list => setDraft(d => {
    const x = { ...d };
    for (const m of list) if (!x[m.id]) x[m.id] = { label: String(m.label || m.id).slice(0, 60), enabled: false, context: null, output: null, price: null, _new: true };
    return x;
  });
  const save = async () => {
    setBusy(true); setConnErr(""); setAddErr("");
    const out = {}, nb = { ...base }, nd = { ...draft };
    let stop = false;
    if (connChanged) {
      const body = { kind: conn.kind, label: conn.label || p.id, base_url: conn.kind === "local" ? (conn.base_url || null) : null, color: conn.color };
      if (conn.api_key) body.api_key = conn.api_key;
      else if (rebind && forgetKey) body.forget_key = true;
      try {
        await api(`/api/settings/providers/${encodeURIComponent(p.id)}`, { method: "PUT", headers: JSON_H, body: JSON.stringify(body) });
        setBaseConn({ kind: conn.kind, label: conn.label, base_url: conn.base_url, color: conn.color });
        setConn(c => ({ ...c, api_key: "" }));
        setForgetKey(false);
      } catch (x) { setConnErr(x.message); stop = true; }
    }
    if (!stop) {
      const order = [...pending.filter(n => !draft[n]._removed), ...pending.filter(n => draft[n]._removed)];
      for (const n of order) {
        const m = draft[n];
        try {
          if (m._removed) {
            if (!m._new) await api(modelUrl(p.id), { method: "DELETE", headers: JSON_H, body: JSON.stringify({ name: n }) });
            delete nd[n]; delete nb[n]; out[n] = { ok: "removed" };
          } else {
            const was = nb[n] || {}, body = { name: n, label: m.label, enabled: m.enabled };
            if (m.context && m.context !== was.context) body.context = m.context;
            if (m.output && m.output !== was.output) body.output = m.output;
            const price = priceBody(m.price);
            if (price === undefined) { out[n] = { err: t("providers.price_incomplete") }; continue; }
            if (JSON.stringify(price) !== JSON.stringify(priceBody(was.price))) body.price = price;
            await api(modelUrl(p.id), { method: "PUT", headers: JSON_H, body: JSON.stringify(body) });
            nb[n] = { label: m.label, enabled: m.enabled, context: m.context || null, output: m.output || null, price };
            nd[n] = { ...nb[n] }; out[n] = { ok: m._new ? "added" : "saved" };
          }
        } catch (x) { out[n] = { err: x.message }; }
      }
    }
    setBase(nb); setDraft(nd); setRes(out); setBusy(false); onReload();
  };
  const leave = () => {
    if (count && !confirm(t("providers.leave_unsaved"))) return;
    onClose();
  };
  const removeKey = async () => {
    if (!confirm(t("providers.remove_key_confirm", { label: p.label }))) return;
    setBusy(true); setConnErr("");
    try { await api(`/api/settings/providers/${encodeURIComponent(p.id)}/api-key`, { method: "DELETE" }); await onReload(); }
    catch (x) { setConnErr(x.message); }
    setBusy(false);
  };
  const gone = Object.entries(res).filter(([n, r]) => r.ok === "removed" && !draft[n]).map(([n]) => n);
  // The saved value of a field when the draft differs from it (existing models only), else null.
  const wasOf = (n, f, dflt) => { const b = base[n], m = draft[n]; return b && (m[f] || dflt) !== (b[f] || dflt) ? (b[f] || dflt) : null; };
  const adjustPanel = (n, m) => {
    const out = effOut({ context: m.context, output: m.output });
    return html`<div class="adjust">
      <${Field} id=${"pa-label-" + n} label=${t("providers.model_label")} help=${t("providers.help_model_label")}>
        <input id=${"pa-label-" + n} type="text" maxlength="60" value=${m.label} onInput=${e => set(n, { label: e.target.value })} /><//>
      ${local && html`<div class="hfield"><div class="hhead"><label class="small" for=${"pa-ctx-" + n}>${t("providers.col_context")}</label>
        <${Help} text=${t("providers.help_context")} /></div>
      <div class="adjrow">
        <input id=${"pa-ctx-" + n} type="number" class=${wasOf(n, "context", 65536) != null ? "chg" : ""} min="1024" max="2000000" step="1" value=${m.context || 65536}
          onInput=${e => num(e, v => set(n, { context: v }))} />
        <span class="small mut">${t("providers.tokens_eq", { v: tok(m.context || 65536) })}${wasOf(n, "context", 65536) != null ? " · " + t("providers.was", { v: tok(wasOf(n, "context", 65536)) }) : ""}</span>
        <${Chips} values=${CTX_CHIPS} current=${m.context || 65536} onPick=${v => set(n, { context: v })} />
      </div></div>
      ${!m.context && html`<p class="small mut">${t("providers.hint_default_ctx")}</p>`}
      <div class="hfield"><div class="hhead"><label class="small" for=${"pa-out-" + n}>${t("providers.col_output")}</label>
        <${Help} text=${t("providers.help_output")} /></div>
      <div class="adjrow">
        <input id=${"pa-out-" + n} type="number" class=${wasOf(n, "output", 4096) != null ? "chg" : ""} min="256" max="200000" step="1" value=${m.output || 4096}
          onInput=${e => num(e, v => set(n, { output: v }))} />
        <span class="small mut">${t("providers.tokens_eq", { v: tok(out.value) })}${wasOf(n, "output", 4096) != null ? " · " + t("providers.was", { v: tok(wasOf(n, "output", 4096)) }) : ""}${out.capped ? " " + t("providers.output_capped", { set: tok(out.set) }) : ""}</span>
        <${Chips} values=${OUT_CHIPS} current=${m.output || 4096} onPick=${v => set(n, { output: v })} />
      </div></div>`}
      ${p.kind !== "mock" && html`<div class="hfield"><div class="hhead"><span class="small">${t("providers.price")}</span>
        <${Help} text=${t("providers.help_price")} /></div>
      <div class="adjrow numrow">
        ${PRICE_KEYS.map(k => html`<label class="small" key=${k}>${priceLabels()[k]}
          <input type="number" min="0" max="1000" step="any" value=${m.price && m.price[k] != null ? m.price[k] : ""}
            placeholder=${(listed || {})[n] && priceBody(m.price) === null ? String(listed[n][k]) : ""}
            onInput=${e => set(n, { price: { ...(m.price || {}), [k]: e.target.value } })} /></label>`)}
        ${priceBody(m.price) !== null && html`<button type="button" class="btn small" onClick=${() => set(n, { price: null })}>${t("providers.price_remove")}</button>`}
      </div>
      ${(listed || {})[n] && html`<p class="small mut">${t("providers.price_from_file")}</p>`}</div>`}
      <div><button type="button" class="btn small danger outline" onClick=${() => remove(n)}>${t("providers.model_remove")}</button></div>
    </div>`;
  };
  return html`<${ProviderWindow} title=${t("providers.edit") + " · " + p.label} onLeave=${() => { if (!busy) leave(); }}>
    <div class="provbody">
    <fieldset class="edfs" disabled=${busy}>
    <p class="small mut">${t("providers.draft_hint")}</p>
    <h4 class="small mut">${t("providers.connection")}</h4>
    <div class="profileform">
      <${Field} label=${t("providers.type")} help=${t("providers.help_type")}>
        <div class="kindgrid">
          ${PROVIDER_KINDS.map(k => html`<button type="button" class=${"kindcard" + (conn.kind === k.key ? " on" : "")}
              onClick=${() => setConn(c => ({ ...c, kind: k.key }))}>
            <${Icon} name=${k.icon} /><b>${k.label()}</b><span class="small mut">${k.hint()}</span></button>`)}
        </div>
      <//>
      <${Field} id="pe-label" label=${t("providers.label")} help=${t("providers.help_name")}>
        <input id="pe-label" type="text" value=${conn.label} onInput=${e => setConn(c => ({ ...c, label: e.target.value }))} /><//>
      <${Field} label=${t("providers.color")} help=${t("providers.help_color")}>
        <${ColorPicker} value=${conn.color} onPick=${v => setConn(c => ({ ...c, color: v }))} /><//>
      ${conn.kind === "local" && html`<${Field} id="pe-url" label=${t("providers.base_url")} help=${t("providers.help_url")}>
        <input id="pe-url" type="text" value=${conn.base_url} placeholder="http://localhost:11434/v1"
          onInput=${e => setConn(c => ({ ...c, base_url: e.target.value }))} /><//>`}
      <${Field} id="pe-key" label=${t("providers.api_key")} help=${t("providers.help_key")}>
        <${KeyInput} id="pe-key" value=${conn.api_key}
          placeholder=${keyAlreadySet ? t("providers.api_key_set_placeholder", { masked: p.api_key.masked }) : t("providers.api_key_placeholder")}
          onInput=${e => setConn(c => ({ ...c, api_key: e.target.value }))} /><//>
      ${(p.has_api_key || keyAlreadySet) && html`<div><button type="button" class="btn small danger outline"
        onClick=${removeKey}>${t("providers.remove_key")}</button></div>`}
      ${rebind && html`<div class="warnbox" role="status">${t("providers.rebind_note")}
        ${!conn.api_key && html`<label class="check"><input type="checkbox" checked=${forgetKey}
          onChange=${e => setForgetKey(e.target.checked)} /> ${t("providers.rebind_forget")}</label>`}</div>`}
      <p class="small mut">${t("providers.api_key_hint")}</p>
      ${connErr && html`<div class="c-bad small" role="alert">${connErr}</div>`}
    </div>
    <div class="hfield"><div class="hhead"><h4 class="small mut">${t("providers.models_title")}</h4>
      <${Help} text=${t("providers.help_models")} /></div></div>
    ${names.length > 8 && html`<input type="search" class="modelsearch" aria-label=${t("providers.search_models")}
      placeholder=${t("providers.search_models")} value=${mq} onInput=${e => setMq(e.target.value)}
      onKeyDown=${e => { if (e.key === "Enter") e.preventDefault(); }} />`}
    <div class="modellist">
      ${!names.length && html`<p class="small mut">${t("providers.model_none")}</p>`}
      ${shownNames.length === 0 && names.length > 0 && html`<p class="small mut">${t("providers.discover_match", { n: 0, total: names.length })}</p>`}
      ${shownNames.map(n => {
        const m = draft[n], lk = locked(n), r = res[n], ch = changed(n), open = adj.has(n) && !m._removed && !lk;
        return html`<div class=${"mrow" + (ch ? " changed" : "") + (m._removed ? " removed" : "") + (r && r.err ? " bad" : "")} key=${n}>
          <div class="mline">
            <input type="checkbox" disabled=${lk || m._removed} checked=${m.enabled} aria-label=${m.label}
              onChange=${e => toggleOn(n, e.target)} />
            <b>${m.label}</b> <span class="mono small mut">${n}</span>
            ${m._new && html`<span class="tag ok">${t("providers.tag_new")}</span>`}
            ${!m._new && ch && !m._removed && html`<span class="tag warn">${t("providers.tag_changed")}</span>`}
            ${m._removed && html`<span class="tag">${t("providers.removed")}</span>`}
            ${lk && html`<span class="tag lock" title=${t("providers.locked_hint")}>${t("providers.locked_by", { id: lock.job.id })}</span>`}
            ${r && r.ok && html`<span class="tag ok">✓ ${t("providers." + r.ok)}</span>`}
            <span class="grow"></span>
            ${m._removed
              ? html`<button type="button" class="btn small" disabled=${lk} onClick=${() => set(n, { _removed: false })}>${t("providers.undo")}</button>`
              : html`<button type="button" class="btn small" disabled=${lk} aria-expanded=${open} onClick=${() => toggleAdj(n)}>
                  ${open ? t("providers.close") : t("providers.adjust")}</button>`}
          </div>
          ${r && r.err && html`<div class="c-bad small" role="alert">${r.err}</div>`}
          ${open && adjustPanel(n, m)}
        </div>`;
      })}
      ${gone.length > 0 && html`<p class="small mut">${gone.map(n => html`<span class="tag ok" key=${n}>✓ ${t("providers.removed")} · ${n}</span>`)}</p>`}
    </div>
    <${DiscoverModels} provider=${p} have=${id => !!draft[id]} room=${MODELS_MAX - names.length} onAdd=${addFound} />
    <div class="modelform">
      <${Field} id="pm-id" label=${t("providers.model_name")} help=${t("providers.help_model_id")}>
        <input id="pm-id" type="text" value=${nn} placeholder="llama3.1:8b"
          onInput=${e => setNn(e.target.value)} onKeyDown=${e => { if (e.key === "Enter") { e.preventDefault(); addOne(); } }} /><//>
      <${Field} id="pm-label" label=${t("providers.model_label")} help=${t("providers.help_model_label")}>
        <input id="pm-label" type="text" value=${nl} placeholder="Llama 3.1 8B" onInput=${e => setNl(e.target.value)} /><//>
      ${local && html`<${Field} id="pm-ctx" label=${t("providers.col_context")} help=${t("providers.help_context")}>
        <input id="pm-ctx" type="number" value=${nc} min="1024" max="2000000" step="1" onInput=${e => setNc(e.target.value)} /><//>`}
      <button type="button" class="btn small" disabled=${!nn.trim()} onClick=${addOne}>${t("providers.model_add")}</button>
      ${addErr && html`<div class="c-bad small" role="alert">${addErr}</div>`}
    </div>
    </fieldset>
    </div>
    <div class="savebar">
      <span class="small" role="status">${failed ? t("providers.not_saved", { n: failed, ok: done })
        : count ? t("providers.unsaved", { n: count })
        : done ? "✓ " + t("providers.saved") : t("providers.no_changes")}</span>
      <span class="grow"></span>
      <button type="button" class="btn" disabled=${busy} onClick=${leave}>${count ? t("assume.cancel") : t("providers.close")}</button>
      <button type="button" class="btn primary" disabled=${busy || !count} onClick=${save}>${t("providers.save_changes")}</button>
    </div>
  <//>`;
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
  const close = () => { setAdding(false); setEditing(null); };
  // Deleted elsewhere while its window was open: forget it. (Just created, it is not listed yet: wait.)
  const seen = useRef(false), present = !!editing && d.providers.some(p => p.id === editing.id);
  useEffect(() => {
    if (!editing) seen.current = false;
    else if (present) seen.current = true;
    else if (seen.current) setEditing(null);
  }, [editing, present]);
  return html`<section class="learn">
    <h3>${t("providers.title")}</h3>
    <p class="small mut">${t("providers.hint")}</p>
    <div class="providerlist">
      ${d.providers.map(p => {
        const shown = open.has(p.id);
        const models = Object.values(p.models || {});
        return html`<div class="providerblock">
        <div class="providerrow">
          <span class=${"swatch " + p.color}></span>
          <b>${p.label}</b>
          <span class="rowbtns">
            <button type="button" class="btn small" aria-expanded=${shown ? "true" : "false"}
              onClick=${() => toggleOpen(p.id)}>${shown ? t("providers.hide") : t("providers.show")}</button>
            ${p.kind !== "mock" && html`<button type="button" class="btn small" onClick=${() => setEditing({ id: p.id })}>${t("providers.edit")}</button>
              <button type="button" class="btn small danger outline" onClick=${() => del(p)}>${t("archive.delete")}</button>`}
          </span>
        </div>
        ${shown && html`<div class="providermodels">
          <div class="providermeta small mut">
            <span class="mono">${p.id}</span>
            <span class="tag">${(PROVIDER_KINDS.find(k => k.key === p.kind) || {}).label?.() || t("providers.kind_mock")}</span>
            <span>${t("providers.models_count", { n: models.length, on: models.filter(m => m.enabled).length })}</span>
            ${p.kind === "mock" ? html`<span>${t("providers.mock_hint")}</span>` : html`<span>${p.api_key && p.api_key.set
              ? t("providers.api_key_set_short", { masked: p.api_key.masked }) : t("providers.api_key_none")}</span>`}
          </div>
          <${ModelSpecList} provider=${p} listed=${d.file_prices} active=${d.profiles.find(x => x.name === d.default_profile)} />
        </div>`}
      </div>`;
      })}
    </div>
    ${err && html`<div class="c-bad small">${err}</div>`}
    <button type="button" class="btn" onClick=${() => setAdding(true)}>${t("providers.add")}</button>
    ${adding && html`<${ProviderForm} onCancel=${close} onDone=${pid => { setAdding(false); setEditing({ id: pid }); onDone(); }} />`}
    ${editing && d.providers.filter(p => p.id === editing.id).map(p => html`<${ProviderEditor} key=${p.id} provider=${p}
      profiles=${d.profiles} listed=${d.file_prices} onClose=${close} onReload=${onDone} />`)}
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
