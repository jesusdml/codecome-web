// SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
// SPDX-FileCopyrightText: 2026 @jesusdml
// The audit's own lifecycle, moved out of Settings (user, 2026-12-01: they are actions on the audit,
// not settings). Shown in dialogs opened from page headers, never as always-open forms (they looked
// bolted on): archive / empty from the Archive page's header, upload / sample project from the
// Journey's header when there is no audit yet. All take `d` = GET /api/settings.
import { html, useState, useEffect, useRef } from "/static/js/lib.js";
import { Icon } from "/static/js/components/Icon.js";
import { post, follow, ApiError } from "/static/js/api.js";
import { t, errText } from "/static/js/i18n.js";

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
function ResetBox({ d, nothing, onDone, bare }) {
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
  const body = html`<p class="small">${t("reset.hint")}</p>
    <label class="small">${t("archive.type_name", { name: d.archive_confirm })}
      <input class="pwfield mono" autocomplete="off" spellcheck="false" disabled=${busy} value=${name}
        placeholder=${d.archive_confirm} onInput=${e => setName(e.target.value)} /></label>
    <label class="small check"><input type="checkbox" disabled=${busy} checked=${ack} onChange=${e => setAck(e.target.checked)} />
      ${t("reset.ack")}</label>
    ${busy && html`<p class="small">${t("reset.working")}</p>`}
    ${ok && html`<p class="small c-ok">${ok}</p>`}
    ${bad && html`<p class="small c-bad">${bad}</p>`}
    <button class="btn danger outline" disabled=${!ready} onClick=${go}><${Icon} name="reset" /> ${t("reset.btn")}</button>`;
  if (bare) return html`<div class="dlgbody">${body}</div>`;
  return html`<details class="resetbox" open=${!!ok || undefined}>
    <summary>${t("reset.summary")}</summary>${body}</details>`;
}

// Archive & reset: admin only. Typing the project name + the password twice + the "I understand"
// box. The password is never stored: if it is lost, the archive cannot be opened.
export function ArchiveCard({ d, onDone, bare }) {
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
  const body = html`<p class="small mut">${t("archive.hint")}</p>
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
    <button class="btn danger" disabled=${!ready} onClick=${go}><${Icon} name="reset" /> ${t("settings.reset_btn")}</button>`;
  if (bare) return html`<div class="dlgbody">${body}</div>`;
  return html`<section class="learn danger archive"><h3>${t("settings.reset")}</h3>${body}
    ${d.can_edit && html`<${ResetBox} d=${d} nothing=${nothing} onDone=${onDone} />`}</section>`;
}

// The bundled sample project: the server prepares it as a pending upload, then it goes through the
// same extract step as a file of your own. Resolves to the job's result, rejects with a readable error.
export async function loadSample() {
  const up = await post("/api/upload/sample", {});
  const r = await post(`/api/upload/${up.id}/extract`, { project: "Sample app" });
  const job = await follow(r.id);
  if (job.status !== "done") throw new Error(job.error ? errText(job.error) : t("upload.failed"));
  return job.result || {};
}

// Files the server left out because the AI agent would have taken them as orders. The names come from
// the uploaded archive: rendered as text only.
export function LeftOut({ res }) {
  if (!res || !res.skipped_count) return null;
  const more = res.skipped_count - res.skipped.length;
  return html`<div class="small c-warn">${t("upload.left_out", { count: res.skipped_count })}
    <ul class="mono">${res.skipped.map(n => html`<li>${n}</li>`)}${more > 0 && html`<li>… +${more}</li>`}</ul></div>`;
}

export function UploadCard({ d, onDone, bare }) {
  const [file, setFile] = useState(null), [pw, setPw] = useState(""), [stage, setStage] = useState(""), [proj, setProj] = useState("");
  const [res0, setRes] = useState(null);
  const [pct, setPct] = useState(0), [ok, setOk] = useState(""), [bad, setBad] = useState(""), [over, setOver] = useState(false);
  const busy = stage === "sending" || stage === "extracting";
  // after a successful upload src/ is no longer empty: that is not something to warn about
  const blocked = !d.can_upload ? t("profile.ask_admin") : !d.src_empty && stage !== "done" ? t("upload.empty_src") : "";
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
    setBad(""); setOk(""); setRes(null); setStage("sending"); setPct(0);
    try {
      const up = await putFile(file, setPct);
      setStage("extracting");
      const r = await post(`/api/upload/${up.id}/extract`, { project: proj.trim(), ...(isZip && pw ? { password: pw } : {}) });
      setPw("");
      const job = await follow(r.id);
      if (job.status === "done") {
        const res = job.result || {};
        setStage("done"); setFile(null); setRes(res);
        setOk(t("upload.done", { files: res.files, mb: ((res.bytes || 0) / 1048576).toFixed(1) }) + " " + t("upload.named", { name: res.project || proj }));
        onDone();
      } else {
        setStage(""); setBad(job.error ? errText(job.error) : t("upload.failed"));
      }
    } catch (e) { setStage(""); setBad(e.message); }
  };
  const useSample = async () => {
    setBad(""); setOk(""); setStage("extracting");
    try {
      const res = await loadSample();
      setStage("done"); setFile(null);
      setOk(t("upload.done", { files: res.files, mb: ((res.bytes || 0) / 1048576).toFixed(1) }) + " " + t("upload.named", { name: res.project || "Sample app" }));
      onDone();
    } catch (e) { setStage(""); setBad(e.message); }
  };
  const drop = e => { e.preventDefault(); setOver(false); if (!off) pick(e.dataTransfer.files[0]); };
  const body = html`<p class="small mut">${t("upload.hint")}</p>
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
    <${LeftOut} res=${res0} />
    ${bad && html`<p class="small c-bad">${bad}</p>`}
    <button class="btn primary" disabled=${off || !file || !projOk} onClick=${go}><${Icon} name="upload" /> ${t("upload.btn")}</button>`;
  if (bare) return html`<div class="dlgbody">${body}</div>`;  // the sample button lives next to the dialog's opener
  return html`<section class="learn upload"><h3>${t("upload.title")}</h3>${body}
    <button class="btn" disabled=${off} onClick=${useSample}>${t("upload.sample_btn")}</button>
    <p class="small mut">${t("upload.sample_hint")}</p></section>`;
}

const DIALOGS = {
  archive: { title: "settings.reset", icon: "reset", Body: ArchiveCard },
  reset: { title: "reset.btn", icon: "reset", Body: ({ d, onDone }) => html`<${ResetBox} d=${d} nothing=${false} onDone=${onDone} bare=${true} />` },
  upload: { title: "upload.title", icon: "upload", Body: UploadCard },
};

// One dialog for the three actions, same look and keys as Rescue: Esc or the backdrop closes it
// (unless it is working), and onClose(done) tells the page whether to refresh.
export function AuditDialog({ kind, d, onClose }) {
  const { title, icon, Body } = DIALOGS[kind];
  const [done, setDone] = useState(false);
  const box = useRef(null);
  useEffect(() => {
    const esc = e => { if (e.key === "Escape") onClose(done); };
    document.addEventListener("keydown", esc);
    if (box.current) box.current.focus();
    return () => document.removeEventListener("keydown", esc);
  }, [done]);
  return html`<div class="modalbg" onMouseDown=${e => { if (e.target === e.currentTarget) onClose(done); }}>
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="audit-dlg-title" tabindex="-1" ref=${box}>
      <h3 id="audit-dlg-title"><${Icon} name=${icon} /> ${t(title)}</h3>
      <${Body} d=${d} onDone=${() => setDone(true)} bare=${true} />
      <div class="modalbtns"><button type="button" class="btn" onClick=${() => onClose(done)}>${done ? t("dlg.close") : t("assume.cancel")}</button></div>
    </div>
  </div>`;
}

