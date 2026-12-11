# Roadmap

What is planned, roughly in order. Versions are targets, not promises; the Journey stays the
**only launch point** for everything below (plans and scheduling included).

## Done

- **v1.0** — Journey with live progress, findings, report (PDF and Markdown), recordings player,
  costs dashboard, "How it works", Settings (profiles and models per phase, admins only), "Assume"
  with a reason, seven languages, light/dark themes.
- **v1.1** — Encrypted archive (GnuPG AES-256) with verification, Archive screen, rescue, code upload
  through a hardened extractor with the new audit's name, empty without archiving, per-audit
  counters, HTTPS with a name-constrained local CA, one-command installer and uninstaller.
- **v1.2** — Model configuration as a real screen: *Providers* (local/OpenAI-compatible, Anthropic,
  a built-in mock) with their own models and model discovery, and *profiles* as a free mix of them
  per phase; API keys **write-only**, no restart; delete archived audits; an archive is a full
  snapshot (usage and job history) that a rescue restores; Emergency Stop; a "First steps" page; the
  installer sets up CodeCome itself and opencode on a bare Debian/Ubuntu.
- **v1.2.1** — Start an audit from the Journey's header, with a sample project; the mock validates and
  exploits any finding and leaves a (simulated) recording; findings print to PDF and download as
  Markdown; every page gets a header with practical data; the installer asks before the CodeQL
  download and covers every address of the host in the certificate.
- **v1.2.2** — Files an AI agent would take as orders are kept out of the audited code; the installer
  ends with a health check (and does opencode's slow first start); Python 3.11 is enough.
- **v1.2.3** — Local models and the Anthropic key set in Settings reach opencode; changes to providers
  and models are carried everywhere; Settings shows the version and checks for updates; one-line
  install (`get.sh`).
- **v1.2.4** — Review of models and keys: every phase has its own visible model; keys never reach
  another provider; what a run used is shown and kept; a rescue offers its profile back.
- **v1.2.5** — A refused phase says why; opencode is set up in the background while installing;
  emptying and archiving also remove the copies of the code kept by CodeCome and opencode.
- **v1.3** — Accounts and access: users managed from the web, a profile per user, optional two-step
  sign-in and sessions the server can end; Settings reorganised by zones; each phase receives only the
  key of its provider; failed phases say why; first detection rules (YARA) for proven findings; on the
  sample project, choose Mock or your profile at each launch.
- **v1.3.2** — Models edited with an explicit Save, a search for discovered ones; the web's own record
  of who ran each phase and when; changing a provider's address asks for its saved key again.

## Still planned — Administration

- **Admin view** for what still needs a shell:
  - upload the definitive TLS certificate (cert + chain + key): checked (key matches, covers the
    host, not expired) before swapping it in, never locking the admin out;
  - model prices;
  - trigger a local Ollama model's own setup step (e.g. a tag with a larger context window).
- **CI actions** of the project to current versions.
- **Totals across all audits** for administrators: cost, tokens, cache savings and machine time of
  the current, archived and discarded audits, per project and per month.

## v1.4 — From proof to vaccine

A proven vulnerability comes with a **temporary shield** while it is being fixed.

- **Validated detection signatures** generated from each exploit: **Suricata/Snort** (network),
  **ModSecurity/Coraza** (WAF), **Sigma** (logs) and **YARA** (when the exploit drops or uploads a
  file). Tied to the exact endpoint and parameter, not to a whole class of attacks.
- **Proven in the sandbox like the exploit:** the rule must fire on the exploit, must stay silent on
  normal traffic, and is tried against variants (encodings, case, spacing) to report how easy it is
  to evade.
- **In the report**, a "Temporary mitigations" section (always with "this does not replace the fix");
  **in the matrix**, a "contained" mark next to "exploited"; **download** the rules ready to deploy.
- **Code from a git repository** as an alternative to uploading an archive: URL plus branch, tag or
  commit, and the new audit's name; the worker clones it into an empty `src/` (shallow; no
  submodules, hooks or LFS fetched implicitly; size caps like uploads). Private repositories with a
  read-only deploy key or token, stored write-only. The audited commit is recorded and shown in the
  report.

## v1.5 — Automatic containment

- **Send a validated signature to a SOAR**, starting with **Torq**: a generic outgoing webhook with
  Torq as the first template (the same mechanism can serve Tines, XSOAR or Splunk SOAR), so a
  workflow can deploy the rule to the WAF/IPS, open a ticket and notify.
- **Always with a human in the loop:** an admin-only "Send to Torq" per finding after reviewing the
  rule and its validation (or approval inside the Torq workflow); a bad rule in an IPS can block
  legitimate traffic.
- **Minimum data out:** finding id, severity, CWE, service, endpoint and parameter, the rules and
  their validation, a link to the report; never the full exploit. Sent by the worker; the endpoint
  and token are stored write-only.
- **Traceability:** every send is recorded (who, when, rule version, the SOAR's answer) and shows in
  the report as "temporary mitigation deployed".

## v1.6 — Plans and automation

- **One engine for "launch 1 → 3" and "automate 4 · 5":** an ordered list of steps the worker takes
  one by one, each checked (gates, launch reasons) when it is about to run; a failure or a model
  refusal stops the plan and says so; one-click stop; live spend, a spend cap and an estimate before
  starting.
- **Select / skip per finding** for phases 4 and 5, so fifty findings do not mean fifty clicks.
- **"Next run"** next to "Last run" on each phase, showing the model it would use.
- **Refusals:** detect when a model refuses a phase and offer to retry it on another profile (for
  example a local model reserved for validation and exploitation).
- **Spend cap with a hard and a soft limit:** warn on repeated attempts at the same step, not just on
  total spend; a hard limit blocks any new job once the plan's cap is reached; a soft limit stops the
  *next* step but lets the job already running finish, instead of leaving it half-done.
- Smaller: "done" chips in the matrix open their job; going back from a job returns to the Journey;
  the Jobs tab becomes a debug view.

## v2 — Projects

- Several audits side by side, each in its own CodeCome workspace, with a history: name, date,
  phase, findings and cost per project, and a project selector on the home page.
- A safe inventory of uploaded code (what would be built or executed, secrets, text aimed at the
  agent) shown before phase 1 can run.
- An executive presentation view of the report - the same findings, read as a deck, not a technical
  document - downloadable as a slide deck.
- A configurable template for the PDF report: cover page, logo, document fields (version, auditor,
  client, date, confidentiality marking) - also downloadable as .docx with the same template, for
  hand-editing before handing it to a client.
- Parallel runs with several workers and caps (sandbox resources, API rate limits, spend).

## Later

- Other distributions (dnf) and a Docker Compose install.
- Section 4 of "How it works" (the web's own architecture and security boundaries).
- If CodeCome adds detection signatures as a phase of its own, v1.4's web-side generation steps
  aside in favour of it.
