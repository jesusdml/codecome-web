# CodeCome Web

A web interface for [CodeCome](https://www.codecome.ai/) ([source](https://github.com/pruiz/CodeCome)),
the AI-assisted vulnerability research workspace.
It turns CodeCome's phases into a guided journey: start an audit, launch each phase and watch it
work live, review the findings, read and print the report, replay exploit recordings, and keep a
history of finished audits as encrypted archives, with accounts for your team. All the work is still
done by CodeCome; this project never changes it.

**▶ [A 47-second tour](media/codecome-web-1.3.0-spot.mp4)** (video, no sound; synthetic demo data).

![License: GPL-3.0-or-later OR AGPL-3.0-or-later](https://img.shields.io/badge/license-GPL--3.0--or--later%20OR%20AGPL--3.0--or--later-blue.svg)

![The Journey: the six phases, live progress, real cost and cache savings](media/screenshot-journey.webp)

The Journey and Archive screenshots show a real self-audit of an earlier version of CodeCome Web
(labelled "v1.pre01"), run on Anthropic and local models; the vulnerabilities it found have since been
fixed. The other screenshots use invented demo data.

- **Journey** — the whole audit on one page, and **the only place where anything is launched**.
  With no audit yet, its header is the first step: upload your code, or load the built-in sample
  project. Then the six phases (recon, hypotheses, counter-analysis, validation, exploit, report):
  what is done, what can run next and why not, live progress of the running job, an emergency stop,
  and the per-finding matrix for phases 4 and 5. A phase that fails says why: no credit, key rejected,
  provider unreachable, content filter, context too small and the like, with what to do next.
- **Providers and profiles** — a *Provider* is a connection (local/OpenAI-compatible such as Ollama,
  or Anthropic) with its own list of models, which it can discover by itself; a *profile* is your own
  mix of those models, phase by phase. API keys are write-only and need no restart.
- **Findings, Report, Jobs** — read-only views. The findings download as SARIF. The report and each finding render CodeCome's
  Markdown safely, print to PDF and download as Markdown; the report ends with the web's own record of
  who ran each phase, when and with which model. Exploit recordings play in a built-in
  terminal player and print as frames.
- **Detection rules (YARA)** — for a confirmed or exploited finding, a model writes rules to recognise
  what an attacker would send or plant. They are tested against the exploit and the project's code
  before you get them; that says nothing about false positives elsewhere.
- **"Assume"** — accept a finding without validating or exploiting it, with a required reason that
  goes into the report.
- **Costs** — tokens, cache savings, machine time and cost per phase, read from opencode's transcripts
  and priced from `config/prices.json` or the prices set in Settings. An estimate.
- **Archive** — encrypt the whole audit (code, notes, findings, evidence, reports, sandbox, job history
  and usage) into one file (GnuPG, AES-256), verify it, empty the workspace, and rescue it later exactly
  as it was, costs included. The sandbox's containers and images, the volumes they used and the
  build cache created or used during the audit are removed from Docker when the audit leaves (that cache
  has no owner's label: whatever else was built on the host meanwhile loses its cache too). Only the
  cache of Docker's built-in BuildKit is covered, and cache left by earlier versions needs one `docker builder
  prune -a` by hand.
- **Mock model** — a built-in fake model and a sample project, so the whole flow can be tried with no
  GPU, no API key and no cost. The sample's code can be downloaded, and people with a profile of their
  own choose at each launch: Mock, or a real audit of it.
- **Users and access** — administrators manage accounts from the web and give each person an audit
  profile; everybody can turn on two-step sign-in (TOTP) and close their other sessions.
- **First steps** and **How it works** — a checklist of this installation's state, and an illustrated
  explanation of the method for people new to the tool.
- Seven languages (en, es, de, fr, ca, gl, eu), light and dark themes, HTTPS out of the box.

<table>
  <tr>
    <td width="50%"><img src="media/screenshot-archive.webp" alt="Archive: encrypted audits with their cost and the models used"></td>
    <td width="50%"><img src="media/screenshot-settings-dark.webp" alt="Dark mode: Settings, Models section with tips, Providers and profiles"></td>
  </tr>
  <tr>
    <td><sub><b>Archive</b> — one encrypted file per audit, with its cost, tokens and the models it used.</sub></td>
    <td><sub><b>Settings → Models</b> — Providers with their models, profiles mixing them phase by phase, and tips for choosing (dark mode).</sub></td>
  </tr>
</table>

## Contents

- [Requirements](#requirements) · [Install](#install) · [After installing](#after-installing)
- [Architecture](#architecture) · [Security model](#security-model)
- [Development](#development) · [Limitations](#limitations) · [Roadmap](ROADMAP.md) · [License](#license)
- Found a security problem? See [SECURITY.md](SECURITY.md) (private reports, please).

## Requirements

- **Debian or Ubuntu** with systemd (tested on Ubuntu 24.04 and a minimal Debian 13), Python **3.11+**:
  Debian 12 or Ubuntu 24.04 or newer (the tests pass on 3.11; a full install on Debian 12 is not yet
  verified). With an older Python the installer stops at once.
- That is all you need beforehand: the installer checks the rest and **offers** to set it up, asking
  before each step — CodeCome itself, [opencode](https://opencode.ai/) (every phase runs through it),
  Docker with `docker compose` and `buildx` (CodeCome's sandboxes; on Debian 12 these two have to come
  from Docker's own repository) and CodeQL.
- For real audits: an API key (e.g. Anthropic) and/or a local model server (e.g. Ollama). The mock
  model needs neither.
  - **Going local-only?** Phases 1-3 (recon, hypotheses, counter-analysis) are mostly reading and
    summarizing - a small model (around 8-9B, quantized) can be enough, if slow on CPU. Phases 4-5
    (validation, exploit) need a model confident with sustained tool-use/agentic loops (prompts
    routinely pass 15-20k tokens with evidence attached) - a
    model too small for that will not just be slower, it may simply fail to finish the job. As a
    rough floor: 8GB+ of VRAM (or unified memory) for an 8-9B model at Q4 quantization, more for
    anything larger; a GPU helps a lot but CPU-only works, just much slower (tens of minutes per
    phase instead of a few). However much you have, test with a throwaway audit first.
  - **Local models: 64K of context at least.** Ollama gives new models a much smaller window: make a
    tag with a larger one and give that size in *Settings* when adding the model. The figure there only
    tells opencode what to expect, it does not enlarge anything on the server; `ollama ps` shows what
    is really served. A larger window also takes more memory.

## Install

The latest release, in one line:

```bash
curl -fsSL https://raw.githubusercontent.com/jesusdml/codecome-web/main/get.sh | sudo bash
```

Rather read it before running it as root (a good habit):

```bash
curl -fsSLO https://raw.githubusercontent.com/jesusdml/codecome-web/main/get.sh
```

```bash
less get.sh
```

```bash
sudo bash get.sh
```

It downloads that release's source and runs its `install.sh`; add `--tag vX.Y.Z` for another release.
What you trust is HTTPS and this GitHub repository (releases are not signed yet). Or, from an unpacked
source tree:

```bash
sudo ./install.sh
```

It goes step by step and asks before anything that downloads or changes the system:

1. **CodeCome** — where it is; if it is missing, it offers to clone it (pinned to the commit this
   release was tested against) and run its own setup. CodeCome's setup downloads CodeQL (~400 MB):
   asked first, and it can be skipped and added later. CodeQL is GitHub's, under
   [its own terms](https://github.com/github/codeql-cli-binaries/blob/main/LICENSE.md): without a paid
   GitHub licence it is meant for open-source code, among a few other uses; read them before auditing
   private code with it.
2. Where CodeCome Web, its data and the archives go (default `/opt/codecome-web`; a path under
   `/home` works too), and which users run the services (new ones are created by default).
3. **System packages and Docker**, then **opencode** if it is missing (installed for the worker).
4. The HTTPS certificate: it offers **every IPv4 address of the host** (VM NAT and host-only alike),
   the names, and the port (default **8100**); then the first administrator's password.

Then it does everything else: users and group, ACLs where needed, the virtualenv, systemd units
(web, worker and the loopback-only mock model), a local certificate authority, and a health check of every
piece (opencode's first-time setup takes a few minutes and runs in the background: the installer does not wait for it, and a phase launched meanwhile does).
It prints the URLs and the CA's fingerprints at the end.

- **Check it at any time:** `sudo /opt/codecome-web/deploy/check.sh`.
- **Re-running it upgrades** the installation (it remembers the answers in a manifest): the same
  one-line command does it. *Settings → Version* tells an administrator when there is a new release
  (only when asked: nothing is looked up by itself).
- **Non-interactive:** `sudo ./install.sh --yes --admin NAME --admin-password-file FILE [options]`.
  Downloads and third-party installers are never implied by `--yes` alone: add `--install-codecome`,
  `--install-opencode` and/or `--install-codeql`. See `./install.sh --help` for every option.
- **Uninstall:** `sudo /opt/codecome-web/uninstall.sh` keeps the configuration, data, archives, the CA and the users;
  add `--purge` to remove everything it created. It never removes system packages or touches CodeCome
  (except the ACLs the installer added).

## After installing

**Trust the local CA once per browser.** Open `https://<ip>:8100/ca.crt`, accept the one-time
warning to download it, and install it as a trusted **root** authority. Check the fingerprint the
installer printed.

- *Windows (Edge, Chrome):* double-click the file → Install certificate → Current user →
  **"Place all certificates in the following store"** → **Trusted Root Certification Authorities**.
  Letting Windows choose the store puts it under "Intermediate" and the browser keeps saying
  "Not secure". Windows shows the SHA-1 fingerprint. Restart the browser.
- *macOS:* Keychain Access → System → import → open it → Trust → *Always Trust*.
- *Firefox* (own store, any OS): Settings → Privacy & Security → Certificates → View Certificates →
  Authorities → Import → trust it to identify websites.
- The CA is **name-constrained**: it can only vouch for this host's addresses and names, nothing else.
  Covering a new address later needs a new CA (the setup script says so plainly).

**Then open *First steps*.** Its header shows what is already set up, and it walks through the rest:

![With no audit yet, the Journey's header is the first step: upload code or use the sample project](media/screenshot-start.webp)

1. **Start an audit** from the Journey: upload a `.tar.gz` / `.zip`, or load the sample project.
2. **Providers** (*Settings → Models*): a fresh install ships with the Mock plus two samples to edit into a
   real Ollama/OpenAI-compatible endpoint and a real Anthropic key. Keys are write-only and take
   effect without a restart.
3. **Models**: *Edit* the provider, then type the exact id the endpoint understands or *Discover models*
   (they arrive switched off); switch on the ones to use and *Save*.
4. **Profiles**: a name and a Provider/model per phase — your strongest model for validation and
   exploit, a faster one for the first phases. *Make active* the one the next launches use.
   Every phase needs one: a profile is only saved with all six, and if a model disappears or a phase
   fails you are asked which to use. A new installation only brings the Mock demo profile.
5. **Launch** from the Journey. The Mock profile runs the whole flow on the sample project for free.

**Users:** administrators manage them in *Settings → Users* (add, reset a password or two-step sign-in,
make or remove administrators, close sessions, delete). Someone who is not an administrator **needs an
audit profile assigned there** before they can upload code or launch anything. Everybody has *Settings → My account* to change the
password and to turn on **two-step sign-in** (any TOTP authenticator app, with ten single-use recovery codes).
Administrators named in `CODECOME_ADMINS` in the web unit cannot be demoted or deleted from the web.

![Settings → Users: each account with its role, sign-in and audit profile](media/screenshot-users.webp)

From the console, for rescue (a lost phone, no administrator left), run it as the web user:
`sudo -u codecomeweb env CODECOME_USERS=/opt/codecome-web/data/users.json /opt/codecome-web/.venv/bin/python /opt/codecome-web/tools/adduser.py --reset-mfa NAME`
(also `NAME` alone to create or change a password, `--admin NAME`, `--no-admin NAME`, `--list`).

**Renew the server certificate** (it lasts 825 days, the most browsers accept):
`sudo /opt/codecome-web/deploy/tls-setup.sh --renew` and restart `codecome-web`.

## Architecture

```
 browser ──HTTPS──▶ codecome-web (FastAPI, unprivileged)          codecome-worker (only process with Docker)
                     │ reads CodeCome's itemdb/, reports            │ takes one job at a time
                     │ enqueues jobs, never runs commands  ──jobs.db──▶ runs `make phase-N` in CodeCome
                     │ settings, providers, users, ledger (read)    │ archive / rescue / upload (Python)
                     └──────────── shared data dir (SQLite WAL, logs, one-shot secrets) ──┘
                                                                     codecome-mock: fake model, 127.0.0.1 only
```

- **Three services, two users.** The web cannot start processes, touch Docker or read API keys. It
  only enqueues jobs from a closed list (`phase-1…6`, plus archive/rescue/upload/reset and a few
  settings jobs). The worker builds the command itself (`make phase-N FINDING=CC-…`, never a shell)
  and publishes a real pulse: CPU, memory and I/O of the process group, opencode's transcript
  (tokens, retries) and the output. The mock model listens on loopback only.
- **CodeCome's files are the source of truth.** Phase status is derived from what is on disk
  (`itemdb/notes`, `findings/<STATUS>/`, `runs/`, reports) and CodeCome's own gates
  (`tools/gate-check.py`, run by `make` as the worker) decide what runs. The web checks the same
  conditions from disk to say why a launch is blocked, and adds only its own state (jobs,
  "assumed" marks, settings, the usage ledger) in SQLite.
- **Front end without a build step.** Preact + htm (vendored, pinned by hash), ES modules served as
  is, a strict Content-Security-Policy (no inline scripts or styles), no `innerHTML`: everything the
  agents wrote is rendered as text.
- **Files:** `app/` (API and front end), `worker.py`, `tools/` (adduser, mock model, demo),
  `config/` (providers, profiles, prices, the mock's scenario and sample project), `deploy/`
  (TLS setup, unit templates), `install.sh`, `uninstall.sh`, `tests/`.

## Security model

<img src="media/screenshot-upload.webp" align="right" width="300" alt="Upload code: the dialog where a .tar.gz or .zip is dropped">

- **Agent output is untrusted.** Markdown is parsed to a tree of allowed tags (links limited to
  safe schemes); recordings are parsed into plain text; files are read with `O_NOFOLLOW`, size caps
  and an inside-the-workspace check; images are served only after a magic-byte check; downloads of
  agent-written files are attachments, never rendered.
- **Sessions:** scrypt password hashes and optional TOTP; a random `Secure; HttpOnly; SameSite=Strict` cookie
  for a session kept by the server, so signing out, changing a password or restarting the web ends it
  (8 hours at most, 1 hour once the page is closed). Login rate limiting, a same-origin check on every
  state-changing request, and account changes ask for your password (and code) again (managing
  other users remembers it for 10 minutes; your own password and two-step sign-in are asked every time).
- **Admins vs auditors:** providers, profiles, keys, archiving and rescuing are admin decisions. Everybody
  else uploads code and audits with the profile an administrator assigns them in *Settings → Users* (on the
  sample project they choose Mock or that profile at each launch). The server enforces it, not only the UI. Give accounts only to people you
  trust: uploaded code is read by agents that are not isolated from the machine (see *Known limits*).
- **API keys** are write-only: they travel to the worker through a one-shot file and live in its own
  0600 file of the worker user; the web only knows whether one is set, and will not change the address
  of a provider with a key unless it is typed again. The agents run as that same
  user, so they can read the keys too (see *Known limits*).
- **Uploads:** type by content; extraction entry by entry by our own code (no `tar -x`/`unzip`):
  no absolute paths, `..`, links, devices or setuid; caps on entries, size and compression ratio;
  all-or-nothing.
- **Agent instruction files stay out of `src/`:** `AGENTS.md`, `CLAUDE.md`, `CONTEXT.md`,
  `opencode.json`, `.opencode/` and `.claude/` in an upload or a rescue are not written, and are listed
  on screen. Code copied there by hand is not checked.
- **Archives:** `gpg --symmetric` AES-256; the password reaches the worker through a one-shot file
  (never argv, environment, database or logs) and is **never stored**: a lost password means an
  unreadable archive. The workspace is emptied only after the archive has been decrypted again and
  checked file by file.
- **Emergency stop** asks for a countdown confirmation and today's weekday, checked by the server too.
- **Hardening:** the services run with `NoNewPrivileges`, `ProtectSystem` and `ProtectHome`; the
  code (`app/`, `tools/`) is owned by root and read-only for them. `config/` is writable by both services, but only
  as data (`providers.json`, `profiles.json`): the file opencode reads is generated by the worker in its own home,
  out of the web's reach, and your own provider entries go in `/etc/codecome-web/opencode.local.json` (root only).
- **Known limits:** read these before installing.
  - CodeCome's agents run with every permission (shell, file edits, web access) as the worker user,
    who is in the `docker` group, which on a host is as good as root. A prompt injection hidden in the
    audited code has a long reach. **Install it on a dedicated machine or VM** and use API keys with a
    spending limit.
  - Each phase only receives the key of the provider it uses, and keys are redacted from job logs, live
    status and the files a phase leaves behind. That limits accidents; it is not a barrier, because the
    agents run as the user that stores every key (see the line above).
  - The web reads the workspace but never executes anything from it. Its copy of the launch conditions
    can fall behind a CodeCome updated by hand (`check.sh` warns; the phase still runs CodeCome's gate).
  - Two-step sign-in protects against someone who has a password. It does not protect against a compromised
    worker: through `docker` it can read or replace the users file, which holds the TOTP secrets.
  - Behind a mandatory HTTP proxy the phases do not get out: the proxy variables are not passed on.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest                       # unit, API and guard tests
tools/run-demo.sh                                # the UI with invented data on http://127.0.0.1:8199
CODECOME_USERS=demo/data/users.json .venv/bin/python tools/adduser.py tester   # a user for the demo
sudo tools/test-install-container.sh             # install.sh for real in a throw-away container
tools/video/make-spot.sh                         # re-record the tour video (scenes: tools/video/scenes.py)
```

`tools/mock_llm.py` is an OpenAI-compatible fake model server for running phases without a GPU or
spending (used by the Mock provider). Its scenario, `config/mock/phase1.json`, is generated by
`tools/build_mock_scenario.py`: one script per phase, and for phases 4-5 one per finding of the
sample project (`config/mock/sample-src/`), including a simulated exploit recording. Guard tests keep
the licensing complete (`tests/test_licensing.py`) and private data out of the code
(`tests/test_public_clean.py`). User-facing text lives only in `app/locales/*.json` (same keys in
every language).

## Limitations

- Debian/Ubuntu only for now; one CodeCome workspace = one audit at a time (projects are on the
  roadmap); one worker runs one job at a time.
- CodeCome is pinned to the commit each release was tested against; a newer one may need a newer
  CodeCome Web.
- The mock model is a demo: its numbers are simulated (and shown as such) and nothing is executed.
- opencode's first start can take several minutes (260 s seen in a virtual machine). It runs in the
  background (up to 10 minutes); the installer does not wait and a phase launched meanwhile does. In a VM
  whose network is NAT it did not finish in that time: a bridged adapter did.
- The local CA covers the LAN case; a certificate of your own can replace the files in
  `/etc/codecome-web/tls` (an admin view for it is planned).
- Encrypted zip uploads: ZipCrypto only (git as source planned too).
- CodeCome Web is installed as an application directory with its own virtualenv, not as a pip package.

## License

Copyright (C) 2026 @jesusdml

Dual-licensed, like CodeCome, under your choice of the **GNU General Public License v3.0 or later**
or the **GNU Affero General Public License v3.0 or later** (`GPL-3.0-or-later OR AGPL-3.0-or-later`).
It is a network service: if you offer a modified version to others over a network, the AGPL asks you
to share its source. See [LICENSE](LICENSE), [AGPL-LICENSE](AGPL-LICENSE) and [NOTICE](NOTICE)
(third-party components: htm/Preact, Inter, JetBrains Mono, each with its own license).
