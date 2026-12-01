// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
import { html, useState, useEffect, useRef } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { post } from "/static/js/api.js";
import { t } from "/static/js/i18n.js";

const COUNTDOWN_S = 5;

// Three inline steps (docs/TODO.md "EMERGENCY STOP", agreed 2026-11-28): click, a counting-down
// re-confirm, then a typed challenge (today's day of the week - the server re-checks it too, see
// app/main.py _today_day_names). Esc, or the countdown reaching 0, reverts to the plain button -
// never a popup. Shown next to a phase card's Launch/Repeat button and in a running 4·5 matrix cell.
// The idle button is a plain grey one, not a red warning (user, 2026-12-01: it read as an error
// message); with no `job` running it is shown disabled, so it is always in the same place.
export function EmergencyStop({ job, compact }) {
  const [stage, setStage] = useState("idle"); // idle | confirm | challenge | sending
  const [count, setCount] = useState(COUNTDOWN_S);
  const [val, setVal] = useState("");
  const [err, setErr] = useState("");
  const input = useRef(null);

  useEffect(() => {
    if (stage !== "confirm") return;
    if (count <= 0) { setStage("idle"); return; }
    const timer = setTimeout(() => setCount(c => c - 1), 1000);
    return () => clearTimeout(timer);
  }, [stage, count]);

  const reset = () => { setStage("idle"); setCount(COUNTDOWN_S); setVal(""); setErr(""); };

  useEffect(() => {
    if (stage === "idle" || stage === "sending") return;
    const esc = e => { if (e.key === "Escape") reset(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [stage]);

  useEffect(() => { if (stage === "challenge" && input.current) input.current.focus(); }, [stage]);

  const submit = async e => {
    e.preventDefault();
    if (!val.trim()) return;
    setStage("sending"); setErr("");
    try {
      await post(`/api/jobs/${job}/cancel`, { challenge: val.trim() });
      // No local "stopped" state: the next poll of the parent view drops this control the moment
      // the job's status leaves running/queued (see Journey.js LiveLine / Cell).
    } catch (x) {
      setErr(x.message); setStage("challenge");
    }
  };

  return html`<div class=${"estop" + (compact ? " compact" : "")}>
    ${stage === "idle" && html`
      ${compact
        ? html`<button type="button" class="btn small iconbtn" disabled=${!job} title=${t("estop.button")}
            aria-label=${t("estop.button")} onClick=${() => setStage("confirm")}><${Icon} name="stop" /></button>`
        : html`<button type="button" class="btn" disabled=${!job} title=${t("estop.hint")}
            onClick=${() => setStage("confirm")}><${Icon} name="stop" /> ${t("estop.button")}</button>`}`}
    ${stage === "confirm" && html`<span class="estop-row">
      <button type="button" class="btn danger small" onClick=${() => setStage("challenge")}>
        <${Icon} name="warn" /> ${t("estop.confirm", { n: count })}</button>
      <a href="#" class="small" onClick=${e => { e.preventDefault(); reset(); }}>${t("estop.confirm_hint")}</a>
    </span>`}
    ${stage === "challenge" && html`<form class="estop-challenge" onSubmit=${submit}>
      <div class="small mut">${t("estop.explain")}</div>
      <label class="small estop-label">${t("estop.challenge_label")}
        <input ref=${input} value=${val} onInput=${e => setVal(e.target.value)}
          placeholder=${t("estop.challenge_placeholder")} autocomplete="off" spellcheck="false" />
      </label>
      <span class="estop-row">
        <button type="submit" class="btn danger small"><${Icon} name="warn" /> ${t("estop.button")}</button>
        <a href="#" class="small" onClick=${e => { e.preventDefault(); reset(); }}>${t("estop.confirm_hint")}</a>
      </span>
      ${err && html`<div class="c-bad small">${err}</div>`}
    </form>`}
    ${stage === "sending" && html`<span class="small mut">…</span>`}
  </div>`;
}
