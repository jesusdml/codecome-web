// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// Settings → Users (admins). The server enforces every rule; the page only explains them.
import { html, useState, useEffect } from "/static/js/lib.js";
import { api, post, del } from "/static/js/api.js";
import { t } from "/static/js/i18n.js";
import { profileName } from "/static/js/format.js";
import { AccountDialog } from "/static/js/components/AccountDialog.js";

const put = (path, body) => api(path, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const url = (name, tail = "") => `/api/users/${encodeURIComponent(name)}${tail}`;

// One entry per dialog: what it asks and what it sends.
const ACTIONS = {
  add: () => ({ title: t("users.add"), submit: t("users.add"),
    fields: [{ key: "name", label: t("users.name"), type: "text" },
      { key: "password", label: t("form.new_password"), repeat: true },
      { key: "admin", label: t("users.admin_check"), type: "checkbox" }],
    run: b => post("/api/users", b) }),
  password: u => ({ title: t("users.reset_password_title", { name: u.name }), submit: t("users.reset_password"),
    fields: [{ key: "password", label: t("form.new_password"), repeat: true }],
    run: b => put(url(u.name, "/password"), b) }),
  role: u => ({ title: t(u.admin ? "users.remove_admin_title" : "users.make_admin_title", { name: u.name }),
    submit: t(u.admin ? "users.remove_admin" : "users.make_admin"),
    run: b => put(url(u.name, "/admin"), { ...b, admin: !u.admin }) }),
  mfa: u => ({ title: t("users.reset_mfa_title", { name: u.name }), hint: t("users.reset_mfa_hint"),
    submit: t("users.reset_mfa"), danger: true, run: b => post(url(u.name, "/mfa/reset"), b) }),
  remove: u => ({ title: t("users.delete_title", { name: u.name }), hint: t("users.delete_hint", { name: u.name }),
    submit: t("users.delete"), danger: true, fields: [{ key: "confirm", label: t("users.name"), type: "text" }],
    run: b => del(url(u.name), b) }),
};

const PROBLEM = { none: "users.problem_none", missing: "users.problem_missing",
  disabled: "users.problem_disabled", incomplete: "users.problem_incomplete" };

export function UsersCard({ me, onDone }) {
  const [users, setUsers] = useState(null), [dialog, setDialog] = useState(null), [names, setNames] = useState([]);
  const [done, setDone] = useState(""), [err, setErr] = useState("");
  const load = async () => {
    try { const r = await api("/api/users"); setUsers(r.users); setNames(r.profiles); }
    catch (x) { setErr(x.message); }
  };
  useEffect(() => { load(); }, [me.mfa]);
  const open = (kind, u) => { setDone(""); setErr(""); setDialog(ACTIONS[kind](u)); };
  const close = () => setDialog(null);
  const closeSessions = async u => {
    setErr("");
    try { const r = await post(url(u.name, "/sessions/revoke")); setDone(t("account.revoked", { n: r.closed })); load(); }
    catch (x) { setErr(x.message); }
  };
  const assign = async (u, profile) => {
    setErr(""); setDone("");
    try { await put(url(u.name, "/profile"), { profile: profile || null }); setDone(t("users.saved")); await load(); onDone(); }
    catch (x) { setErr(x.message); }
  };
  // Administrators pick profiles in Models; everybody else works with the one given here.
  const picker = u => !u.admin && html`<label class="small userprofile">${t("users.profile")}
      <select value=${u.profile || ""} onChange=${e => assign(u, e.target.value)}>
        <option value="">${t("users.no_profile")}</option>
        ${u.profile && !names.includes(u.profile) && html`<option value=${u.profile}>${profileName(u.profile)}</option>`}
        ${names.map(n => html`<option value=${n}>${profileName(n)}</option>`)}
      </select></label>
    ${u.profile_problem && html`<span class="chip c-warn" role="alert">${t(PROBLEM[u.profile_problem])}</span>`}`;
  if (!users) return html`<section class="learn"><h3>${t("users.title")}</h3>${err ? html`<div class="c-bad small">${err}</div>` : "…"}</section>`;
  return html`<section class="learn">
    <h3>${t("users.list")}</h3>
    <div class="userlist">
      ${users.map(u => html`<div class="userrow" key=${u.name}>
        <b>${u.name}</b>
        ${u.you && html`<span class="small mut">${t("users.you")}</span>`}
        <span class="tag">${u.admin ? t("users.admin") : t("users.user")}</span>
        ${u.pinned && html`<span class="small mut">${t("users.pinned")}</span>`}
        <span class=${"small " + (u.mfa ? "c-ok" : "mut")}>${u.mfa ? t("users.mfa_yes") : t("users.mfa_no")}</span>
        <span class="small mut">${t("users.sessions", { n: u.sessions })}</span>
        ${picker(u)}
        <span class="grow"></span>
        ${!u.you && html`
          ${!u.pinned && html`<button type="button" class="btn small" onClick=${() => open("role", u)}>${u.admin ? t("users.remove_admin") : t("users.make_admin")}</button>`}
          <button type="button" class="btn small" onClick=${() => open("password", u)}>${t("users.reset_password")}</button>
          ${u.mfa && html`<button type="button" class="btn small" onClick=${() => open("mfa", u)}>${t("users.reset_mfa")}</button>`}
          ${u.sessions > 0 && html`<button type="button" class="btn small" onClick=${() => closeSessions(u)}>${t("users.close_sessions")}</button>`}
          ${!u.pinned && html`<button type="button" class="btn small danger outline" onClick=${() => open("remove", u)}>${t("users.delete")}</button>`}`}
      </div>`)}
    </div>
    ${done && html`<div class="c-ok small" role="status">${done}</div>`}
    ${err && html`<div class="c-bad small" role="alert">${err}</div>`}
    <button type="button" class="btn" onClick=${() => open("add")}>${t("users.add")}</button>
    ${dialog && html`<${AccountDialog} ...${dialog} mfa=${me.mfa} confirmed=${me.confirmed} proofLabel=${t("form.admin_password")} onClose=${close}
      run=${async b => { await dialog.run(b); setDone(t("users.saved")); await load(); onDone(); }} />`}
  </section>`;
}
