// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// After a rescue (user, 2026-12-04): if the audit was run with a profile that is gone, has other
// models now or is not the active one, ask whether to create it again or apply an existing one.
// Nothing changes until the admin says so.
import { html, useState, useEffect } from "/static/js/lib.js";
import { api } from "/static/js/api.js";
import { t } from "/static/js/i18n.js";
import { profileName, launchError } from "/static/js/format.js";

const PH = ["1", "2", "3", "4", "5", "6"];
const comboOf = m => m.provider_id + "/" + m.model;
const send = (path, body) => api(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function freeName(wanted, taken) {
  let name = wanted;
  for (let n = 2; taken.includes(name); n++) name = `${wanted.slice(0, 56)} ${n}`;
  return name;
}

export function RescuedModels({ back }) {
  const [info, setInfo] = useState(null), [st, setSt] = useState(null);
  const [way, setWay] = useState(""), [name, setName] = useState(""), [picks, setPicks] = useState({});
  const [existing, setExisting] = useState(""), [done, setDone] = useState("");
  const [busy, setBusy] = useState(false), [err, setErr] = useState("");
  useEffect(() => {
    Promise.all([api("/api/audit/models"), api("/api/settings")])
      .then(([i, s]) => { setInfo(i); setSt(s); }).catch(x => setErr(x.message));
  }, []);
  const leave = html`<div class="modalbtns"><a class="btn primary" href="#/">${t("report.back")} →</a></div>`;
  if (done) return html`<p class="c-ok">${t("rescued.done", { name: profileName(done) })}</p>${leave}`;
  if (!info || !st || !info.ask || !st.can_edit)
    return html`${err && html`<p class="c-bad small">${err}</p>`}${leave}`;

  const combos = st.enabled_models.filter(m => m.launchable !== false);
  const ok = v => combos.some(m => comboOf(m) === v);
  const usable = st.profiles.filter(p => p.enabled && PH.every(k => ok((p.phase_models || {})[k])));
  const active = st.profiles.find(p => p.name === st.default_profile) || {};
  const create = () => {
    const first = {};
    for (const k of PH) first[k] = [info.used[k], (active.phase_models || {})[k]].find(ok) || "";
    setPicks(first);
    setName(freeName(info.profile, st.profiles.map(p => p.name)));
    setErr(""); setWay("create");
  };
  const apply = () => {
    const first = usable.find(p => p.name === info.profile) || usable.find(p => p.name === st.default_profile);
    setExisting(first ? first.name : "");
    setErr(""); setWay("apply");
  };
  const activate = async (wanted, before) => {
    setBusy(true); setErr("");
    try {
      if (before) await before();
      await send("/api/settings", { active_profile: wanted });
      setDone(wanted);
    } catch (x) { setErr(launchError(x)); }
    setBusy(false);
  };
  const save = () => activate(name.trim(), () =>
    send(`/api/settings/profiles/${encodeURIComponent(name.trim())}`, { create: true, phase_models: picks }));
  const why = !info.exists ? "rescued.gone" : !info.same ? "rescued.changed" : "rescued.inactive";

  return html`<div class="rescued">
    <p class="small"><b>${why === "rescued.gone" ? t("rescued.gone", { name: profileName(info.profile) })
      : why === "rescued.changed" ? t("rescued.changed", { name: profileName(info.profile) })
      : t("rescued.inactive", { name: profileName(info.profile) })}</b></p>
    <div class="modalbtns">
      <button type="button" class=${"btn" + (way === "create" ? " primary" : "")} disabled=${busy} onClick=${create}>${t("rescued.create")}</button>
      <button type="button" class=${"btn" + (way === "apply" ? " primary" : "")} disabled=${busy} onClick=${apply}>${t("rescued.apply")}</button>
    </div>
    ${way === "create" && html`
      <label class="small">${t("rescued.name")}
        <input type="text" maxlength="60" value=${name} onInput=${e => setName(e.target.value)} /></label>
      <table class="small">
        <tr><th>${t("rescued.phase")}</th><th>${t("rescued.used")}</th><th>${t("rescued.will")}</th></tr>
        ${PH.map(k => html`<tr>
          <td>${k}</td>
          <td class="mono">${info.used[k] || "—"}${info.used[k] && !ok(info.used[k])
            ? html` <span class="c-bad">${t("model.unavailable")}</span>` : ""}</td>
          <td><select aria-label=${`${t("rescued.phase")} ${k}`} value=${picks[k]}
              onChange=${e => setPicks({ ...picks, [k]: e.target.value })}>
            <option value="">${t("settings.none")}</option>
            ${combos.map(m => html`<option value=${comboOf(m)} selected=${picks[k] === comboOf(m)}>${comboOf(m)}</option>`)}
          </select></td></tr>`)}
      </table>
      <div class="modalbtns"><button type="button" class="btn primary" disabled=${busy || !name.trim() || PH.some(k => !picks[k])}
        onClick=${save}>${t("rescued.save")}</button></div>`}
    ${way === "apply" && html`
      <label class="small">${t("rescued.profile")}
        <select value=${existing} onChange=${e => setExisting(e.target.value)}>
          <option value="">—</option>
          ${usable.map(p => html`<option value=${p.name} selected=${existing === p.name}>${profileName(p.name)}</option>`)}
        </select></label>
      <div class="modalbtns"><button type="button" class="btn primary" disabled=${busy || !existing}
        onClick=${() => activate(existing)}>${t("settings.make_active")}</button></div>`}
    ${err && html`<p class="c-bad small">${err}</p>`}
    <p class="small"><a href="#/">${t("rescued.leave")}</a></p>
  </div>`;
}
