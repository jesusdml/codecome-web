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
- **v1.4** — Findings download as **SARIF** and are grouped by **OWASP Top 10**; model prices set from
  Settings; three security fixes; the installer points out CodeQL's own licence.

## v1.5 — From proof to vaccine

A proven vulnerability comes with a **temporary shield** while it is being fixed.

- **Validated detection signatures** generated from each exploit: **ModSecurity/Coraza** (WAF) first,
  then **Suricata** (network), and **Sigma** (logs) if the evidence allows it; the **YARA** rules of
  v1.3 are finished with them. Tied to the exact endpoint and parameter, not to a whole class of attacks.
- **Proven in the sandbox like the exploit:** the rule must fire on the exploit, must stay silent on
  normal traffic, and is tried against variants (encodings, case, spacing) to report how easy it is
  to evade.
- **In the report**, a "Temporary mitigations" section (always with "this does not replace the fix");
  **in the matrix**, a "contained" mark next to "exploited"; **download** the rules ready to deploy.
- First hardening steps of the sandbox, which running these checks asks for.

## v1.6 — Audit a repository by pasting its link

- **Code from a git repository** as an alternative to uploading an archive: URL plus branch, tag or
  commit; shallow, without submodules, hooks or LFS fetched implicitly, with size caps like uploads.
  Private repositories with a read-only key or token, stored write-only. The audited commit is shown in
  the report and in the SARIF file.
- Tighter permissions for what the installer creates.
- Upload your own TLS certificate from the web, checked before it replaces the current one.
- Totals across all audits for administrators: cost, tokens and machine time.

## v1.7 — Containment

- **Send a validated signature to a SOAR**, starting with **Torq**: a generic outgoing webhook with
  Torq as the first template, so a workflow can deploy the rule, open a ticket and notify.
- **Always with a human in the loop:** an administrator sends each one after reviewing the rule and its
  validation; a bad rule can block legitimate traffic.
- **Minimum data out:** never the full exploit. Every send is recorded and shown in the report.
- Chat notifications (Slack, Teams, Telegram) when a phase ends.

## v1.8 — Plans and automation

- **One engine for "launch 1 → 3" and "automate 4 · 5":** ordered steps, each checked when it is about
  to run; a failure or a model refusal stops the plan and says so; one-click stop.
- **Review a new commit** within the same audit: see which findings the change touched and revalidate
  only those.
- Select or skip findings, "Next run" with the model it would use, retry a refusal on another profile.
- Soft and hard spend caps, a local Ollama model's setup step.

## v1.9 — Review of changes

- **GitHub** for your own branches: review a pull request, send code scanning alerts, one comment.
- **Tickets** for confirmed findings (GitHub, then GitLab and Jira).
- **Verify the fix:** run the same exploit again against the new code.

## v2 — Projects, each in its own box

- **Isolation first:** keys behind a proxy, each phase with its own user and rootless Docker.
- Several audits side by side with a history, groups and administrators per project.
- A safe inventory of uploaded code before phase 1 can run.
- Parallel runs with several workers and caps.

## Later

- Importing SARIF from other tools, so that an audit can build on their results.
- An executive view of the report as a slide deck, and a template for the PDF and .docx report.
- Other distributions (dnf) and a Docker Compose install.
- Section 4 of "How it works" (the web's own architecture and security boundaries).
- If CodeCome adds detection signatures as a phase of its own, v1.5's web-side generation steps
  aside in favour of it.
