# Security policy

CodeCome Web is a tool for security work, so reports about its own security are very welcome.

## Reporting a vulnerability

**Please do not open a public issue.** Report it privately through GitHub:

1. Go to the repository's **Security** tab.
2. Click **Report a vulnerability** (GitHub's private vulnerability reporting).
3. Describe the problem. A good report includes:
   - the affected version (`version` in `pyproject.toml`, or the release tag),
   - what an attacker can do and from where (a logged-in auditor? anyone on the network? the
     code under audit? the output of an AI agent?),
   - steps to reproduce, or a proof of concept,
   - anything you know about a fix.

Only you and the maintainer see the report until it is published.

## What to expect

This is a personal project maintained in spare time, so there is no formal SLA. In practice:

- an acknowledgement within a few days;
- a first assessment (valid or not, severity) within about two weeks;
- a fix in a new release as soon as reasonably possible, with credit in the release notes if you
  want it.

Please give a reasonable time to ship a fix before disclosing details publicly.

## Supported versions

Only the **latest release** (currently the 1.2.x line) receives security fixes. Upgrading is a
re-run of `install.sh`.

## Scope

In scope: this repository — the web service, the worker, the installer and uninstaller, the TLS
setup, the release tooling, and how they handle untrusted input (uploaded archives, encrypted
archives, and everything the AI agents write: findings, notes, reports, recordings).

Out of scope:

- vulnerabilities in **CodeCome** itself: please report them to the
  [CodeCome project](https://github.com/pruiz/CodeCome);
- vulnerabilities in third-party components (FastAPI, Uvicorn, Preact, htm, GnuPG, OpenSSL…):
  report them upstream (a note here is still welcome if CodeCome Web uses them in an unsafe way);
- findings that need an already-compromised host or an administrator acting against their own
  installation;
- the invented data in the screenshots and the demo video.

## Design notes for researchers

The [README's security model](README.md#security-model) describes the boundaries this project
intends to keep: the web never runs the agents, the audited code or anything from CodeCome's tree (it checks the
launch conditions from the files on disk), agent output is always rendered as text,
uploads go through a hardened extractor, archive passwords are never stored, and both services
run hardened under systemd. A way around any of those is exactly the kind of report we want.

## Known limits

Not bugs to report, but what to know before installing (the README's "Known limits" has the detail):

- The agents CodeCome runs have every permission (shell, file edits, web access) as the worker user,
  who belongs to the `docker` group, which on a host is as good as root. A prompt injection hidden in
  the audited code therefore has a long reach. **Use a dedicated machine or VM** and keys with a spending
  limit.
- Each phase only receives its provider's key, and the worker redacts every key it knows from what the
  web shows or archives. The keys still live in files the worker user (and so an agent) can read: this
  limits accidents, it is not a boundary.
- A compromised web process can still change a provider's address in `providers.json` and so redirect the key
  that provider uses; binding each key to its address is planned.
- The web will not change the address of a provider with a saved key unless the key is typed again or
  given up. That stops an administrator redirecting another's key from Settings; it is not a boundary
  against a phase or a compromised web process, which can rewrite the files.
- Two-step sign-in protects against someone who has a password, not against a compromised worker: the TOTP
  secrets are stored in the web's users file, which the worker cannot read by file permissions but can through
  `docker`.
- Behind a mandatory HTTP proxy the phases do not get out: the proxy variables are not passed on.
