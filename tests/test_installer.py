# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Static checks of install.sh / uninstall.sh and the unit templates (the real run needs root and a
clean Debian/Ubuntu: tools/test-install-container.sh)."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = sorted((ROOT / "deploy/templates").glob("*.service.in"))


def test_scripts_parse():
    for s in ("install.sh", "uninstall.sh", "get.sh", "deploy/tls-setup.sh", "deploy/check.sh"):
        assert subprocess.run(["bash", "-n", str(ROOT / s)]).returncode == 0, s


def test_help_works_without_root():
    out = subprocess.run(["bash", str(ROOT / "install.sh"), "--help"], capture_output=True, text=True)
    assert out.returncode == 0 and "--codecome" in out.stdout and "--yes" in out.stdout
    assert "--codecome-ref" in out.stdout and "--install-codecome" in out.stdout


def test_codecome_autoclone_pins_a_real_version_and_offers_to_install():
    text = (ROOT / "install.sh").read_text()
    assert 'CODECOME_REPO="https://github.com/pruiz/CodeCome"' in text
    assert re.search(r'CODECOME_DEFAULT_REF="(v[\d.]+|[0-9a-f]{40})"', text)  # a tag, or a full commit hash
    assert "git clone" in text and "make venv" in text


def test_codecome_autoclone_needs_explicit_opt_in_under_yes():
    """--yes alone must still refuse to auto-install CodeCome (unlike every other --yes default
    here, it reaches the network and runs a third-party project's own setup) - confirm() must
    never even be called in that case. --install-codecome opts in explicitly for --yes runs."""
    prog = '''
set -euo pipefail
confirm() { echo "confirm() must not be called under --yes without --install-codecome" >&2; exit 9; }
check() {
  YES=$1 INSTALL_CODECOME=$2
  INSTALL_IT=0
  if [ "${INSTALL_CODECOME:-0}" = 1 ] || { [ "$YES" != 1 ] && confirm "x" y; }; then INSTALL_IT=1; fi
  echo "$INSTALL_IT"
}
check 1 0
check 1 1
'''
    out = subprocess.run(["bash", "-c", prog], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == ["0", "1"]


def test_every_template_placeholder_is_filled_by_the_installer():
    filled = set(re.findall(r"s\|@([A-Z_]+)@\|", (ROOT / "install.sh").read_text()))
    for t in TEMPLATES:
        used = set(re.findall(r"@([A-Z_]+)@", t.read_text()))
        assert used and used <= filled, (t.name, sorted(used - filled))


def test_rendered_units_keep_the_hardening():
    values = {"WEB_USER": "ccweb", "WORKER_USER": "ccwork", "GROUP": "cc", "WEB_GROUP": "ccweb", "WORKER_GROUP": "ccwork",
              "PREFIX": "/opt/ccw", "DATA": "/opt/ccw/data", "ARCHIVES": "/opt/cca", "CODECOME": "/opt/CodeCome",
              "HOST": "10.0.0.5", "PORT": "8100", "TLS_DIR": "/etc/codecome-web/tls", "ADMINS": "admin",
              "WORKER_HOME": "/var/lib/ccwork", "WEB_HIDDEN": "/var/lib/ccwork", "PROTECT_HOME": "true", "WORKER_RW": ""}
    units = {}
    for t in TEMPLATES:
        text = re.sub(r"@([A-Z_]+)@", lambda m: values[m.group(1)], t.read_text())
        units[t.name] = text
    web, worker = units["codecome-web.service.in"], units["codecome-worker.service.in"]
    assert "--ssl-keyfile /etc/codecome-web/tls/server.key" in web and "CODECOME_COOKIE_SECURE=1" in web
    assert "ProtectSystem=strict" in web and "NoNewPrivileges=true" in web
    # config/ needs to be writable too: the web writes profiles.json itself (seen for real,
    # 2026-11-30 - ProtectSystem=strict blocked it even once Unix permissions were fixed).
    assert "ReadWritePaths=/opt/ccw/data /opt/ccw/config" in web
    assert "ProtectSystem=full" in worker and "NoNewPrivileges=true" in worker
    # A phase shares the user of both and can kill them: they must come back even after a clean exit.
    assert "Restart=always" in worker and "Restart=always" in units["codecome-mock.service.in"]
    assert "EnvironmentFile=-/var/lib/ccwork/worker.env" in worker and "API" not in web.split("[Service]")[1].split("ExecStart")[0].replace("CODECOME", "")


def test_uninstall_never_removes_packages_or_codecome():
    text = (ROOT / "uninstall.sh").read_text()
    assert "apt-get remove" not in text and "apt remove" not in text and "purge -y" not in text
    assert not re.search(r"rm -rf \"?\$\{?CODECOME", text)


def test_manifest_merge_keeps_previous_entries_with_pipes(tmp_path):
    """Upgrades merge what earlier runs created; ACL entries contain '|' (this broke a sed once)."""
    script = (ROOT / "install.sh").read_text()
    func = script[script.index("merged() {"):script.index("\n}\n", script.index("merged() {")) + 3]
    m = tmp_path / "manifest"
    m.write_text("ACLS=/opt/CodeCome|u:codecome|R /home/x|u:web\nCREATED_USERS=codecome codecomeweb\n")
    prog = (f"set -euo pipefail; MANIFEST={m}\n{func}\nA=(); B=('/opt/CodeCome|u:codecome|R' '/new|u:w')\n"
            'echo "$(merged ACLS "${B[@]}")"; echo "$(merged CREATED_USERS "${A[@]}")"; echo "[$(merged NOPE "${A[@]}")]"')
    out = subprocess.run(["bash", "-c", prog], capture_output=True, text=True, check=True).stdout.splitlines()
    assert out == ["/home/x|u:web /new|u:w /opt/CodeCome|u:codecome|R", "codecome codecomeweb", "[]"]


def test_codecome_setup_installs_what_make_venv_needs_first():
    # Seen for real 2026-11-30 on a minimal Debian: `make: command not found`. CodeCome's own setup
    # runs BEFORE the general package step, so it must get make + python3-venv itself, and a clone
    # without a .venv (failed earlier run) must be offered the setup again rather than trusted.
    text = (ROOT / "install.sh").read_text()
    assert "CODECOME_PKGS=(make python3 python3-venv" in text
    assert "codecome_venv()" in text and text.count("codecome_venv\n") >= 2
    assert '.venv/bin/python' in text


def test_installer_offers_opencode_because_no_phase_runs_without_it():
    # Seen for real 2026-11-30: `[FAIL] OpenCode is not installed` on the first phase, even for the
    # mock profile. A third party's installer: asked about, pinned, and its own flag under --yes.
    text = (ROOT / "install.sh").read_text()
    assert "--install-opencode" in text and "--opencode-version" in text
    assert 'OPENCODE_VERSION="1.19.6"' in text and "--no-modify-path" in text
    assert "/usr/local/bin/opencode" in text and "OPENCODE_LINK" in (ROOT / "uninstall.sh").read_text()


def test_fresh_install_can_run_the_mock_and_save_settings():
    # Seen for real 2026-11-30 (Debian + CodeCome v0.85): `UnknownError` on the first mock phase,
    # because (1) CodeCome's own opencode.json has no "test" provider in that version, (2) nothing
    # started the mock model server, (3) the worker never pointed opencode at our config; and the
    # config dir was root-only, so Settings could not save. All four are fixed in the installer.
    from app import opencode_cfg  # the mock's entry is in code now: the web cannot edit it (AR-02)
    seed = opencode_cfg.BASE
    assert seed["provider"]["test"]["models"]["mockmodel"] == {}
    assert "MOCKLLM_PORT" in seed["provider"]["test"]["options"]["baseURL"]
    # AR-02: no unit points opencode at a file the web can write; the worker sets it per job itself
    # The static units and apply.sh are the maintainer's own deployment: not in the public export.
    own = [u for u in ("deploy/codecome-worker.service",) if (ROOT / u).exists()]
    for unit in ("deploy/templates/codecome-worker.service.in", *own):
        assert "OPENCODE_CONFIG" not in "".join(l for l in (ROOT / unit).read_text().splitlines(True) if not l.startswith("#")), unit
    assert "InaccessiblePaths=-@WEB_HIDDEN@" in (ROOT / "deploy/templates/codecome-web.service.in").read_text()
    if (ROOT / "deploy/codecome-web.service").exists():
        assert "InaccessiblePaths=-/var/lib/codecome" in (ROOT / "deploy/codecome-web.service").read_text()
    mock = (ROOT / "deploy/templates/codecome-mock.service.in").read_text()
    assert "--host 127.0.0.1" in mock and "--port 18080" in mock
    inst = (ROOT / "install.sh").read_text()
    assert "codecome-mock.service" in inst and "enable --now codecome-mock" in inst
    assert 'install -d -o root -g "$GROUP" -m 2775 "$PREFIX/config"' in inst
    assert "codecome-mock" in (ROOT / "uninstall.sh").read_text()


def test_installer_pins_the_codecome_this_web_was_built_against():
    # v0.85 (its only tag) has ONE Phase 1 prompt; the web and its mock scenarios need 1a/1b/1c.
    text = (ROOT / "install.sh").read_text()
    assert 'CODECOME_DEFAULT_REF="3fcfe1b7e11349e8fd6bbf769eee8269b13effba"' in text
    assert "fetch -q --depth 1 origin" in text  # a full hash cannot go through `clone --branch`


def test_installer_reports_progress_of_codecomes_silent_codeql_download():
    # CodeCome's downloader prints nothing for ~400 MB; its zip grows under <CodeCome>/tmp/codecome-codeql-*/.
    text = (ROOT / "install.sh").read_text()
    assert "tmp/codecome-codeql-*/*.zip" in text and "CodeQL download:" in text
    assert 'wait "$mpid" || rc=$?' in text  # the failure of `make venv` must still stop the install


def test_installer_asks_before_codecomes_codeql_download():
    # ~400 MB, silent and slow on a poor link (seen for real 2026-11-30): asked first, own flag
    # under --yes, and CodeCome's Makefile skips it with CODEQL=0 when declined.
    text = (ROOT / "install.sh").read_text()
    assert "--install-codeql" in text and 'confirm "Download CodeQL now?"' in text
    assert "codeql_env=(CODEQL=0)" in text and 'env "${codeql_env[@]}" make venv' in text


def test_certificate_covers_every_address_of_the_host():
    # VirtualBox: the default route is the NAT address, the browser uses the host-only one.
    inst = (ROOT / "install.sh").read_text()
    assert "ip -4 -o addr show scope global" in inst and "lo$|docker" in inst
    assert 'FIRST_IP=${IP%% *}' in inst and "0.0.0.0" in inst
    tls = (ROOT / "deploy" / "tls-setup.sh").read_text()
    assert "for a in $IP; do" in tls and "does not cover" in tls  # a new address needs a new CA: said plainly
    # decided by openssl verify (a CA may allow single addresses or a whole subnet: seen for real 2026-11-30)
    assert "openssl verify -CAfile ca.crt server.crt.new" in tls and "CA_TEXT" not in tls


def test_python_version_is_checked_before_anything_is_touched():
    text = (ROOT / "install.sh").read_text()
    first = text.index("\ncheck_python\n")
    assert first < text.index('step "1/9 CodeCome"')
    fn = text[text.index("check_python() {"):first]
    # (installed version or None, apt candidate, accepted)
    for have, candidate, ok in (("3.10.12", "", False), ("3.11.2", "", True), ("3.13.5", "", True),
                                (None, "3.10.6-1", False), (None, "3.11.2-1+b1", True), (None, "(none)", True)):
        prog = "set -euo pipefail\ndie() { echo \"$*\" >&2; exit 1; }\n"
        prog += f'python3() {{ echo "{have}"; }}\n' if have else "command() { return 1; }\n"
        prog += f'apt-cache() {{ echo "  Candidate: {candidate}"; }}\n' + fn + "\ncheck_python\n"
        out = subprocess.run(["bash", "-c", prog], capture_output=True, text=True)
        assert (out.returncode == 0) is ok, (have, candidate, out.stderr)


@pytest.mark.skipif(os.geteuid() == 0 or Path("/etc/systemd/system/codecome-web.service").exists(),
                    reason="runs uninstall.sh with stand-ins for root: never on a real installation")
@pytest.mark.parametrize("purge", [False, True])
def test_uninstall_keeps_the_configuration_unless_purged(tmp_path, purge):
    stubs, prefix = tmp_path / "bin", tmp_path / "prefix"
    for d in (stubs, prefix / "app", prefix / "config", tmp_path / "data", tmp_path / "archives", tmp_path / "tls"):
        d.mkdir(parents=True)
    for name, body in (("id", "echo 0"), ("systemctl", "true"), ("userdel", "true"), ("groupdel", "true")):
        (stubs / name).write_text(f"#!/bin/sh\n{body}\n")
        (stubs / name).chmod(0o755)
    shutil.copy(ROOT / "uninstall.sh", prefix / "uninstall.sh")
    (prefix / "config" / "providers.json").write_text("{}")
    (prefix / ".install-manifest").write_text(
        f"PREFIX={prefix}\nDATA={tmp_path}/data\nARCHIVES={tmp_path}/archives\nTLS_DIR={tmp_path}/tls\n")
    args = ["bash", str(prefix / "uninstall.sh"), "--yes"] + (["--purge"] if purge else [])
    r = subprocess.run(args, capture_output=True, text=True, env={**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (prefix / "app").exists()
    assert (prefix / "config" / "providers.json").exists() is not purge


def test_the_installer_no_longer_seeds_or_exposes_the_opencode_file():
    inst = (ROOT / "install.sh").read_text()
    assert "opencode.example.json" not in inst and 'config/opencode.json"' not in inst.replace("migrate", "")
    assert "migrate-opencode-cfg.py" in inst and "--write-opencode-config" in inst
    assert "OPENCODE_CONFIG=" not in inst
    if (ROOT / "deploy/apply.sh").exists():
        assert "migrate-opencode-cfg.py" in (ROOT / "deploy/apply.sh").read_text()
    assert "OPENCODE_CONFIG=" not in (ROOT / "deploy/check.sh").read_text()


def test_ar03_no_permission_is_changed_for_a_gate_the_web_no_longer_runs(tmp_path):
    calls = [l for l in (ROOT / "install.sh").read_text().splitlines() if "fix-codecome-perms.sh" in l and not l.lstrip().startswith("#")]
    assert len(calls) == 1 and "$WORKER_USER" in calls[0]
    (tmp_path / "tools").mkdir()
    gate = tmp_path / "tools" / "gate-check.py"
    gate.write_text("")
    gate.chmod(0o664)
    subprocess.run(["bash", str(ROOT / "tools/fix-codecome-perms.sh"), str(tmp_path), "nobody"], check=True, capture_output=True)
    assert gate.stat().st_mode & 0o777 == 0o664
    assert "codecome_gates.sha256" in (ROOT / "deploy/check.sh").read_text()


@pytest.mark.parametrize("codecome, hidden", [("/opt/CodeCome", "/srv/me"),
                                              ("/srv/me/CodeCome", "/srv/me/.codecome-web"),
                                              ("/srv/me2/CodeCome", "/srv/me")])
def test_the_web_is_never_blinded_by_hiding_the_workers_home(codecome, hidden):
    script = (ROOT / "install.sh").read_text()
    block = script[script.index("WEB_HIDDEN=$WORKER_HOME"):script.index("render() {  # render TEMPLATE OUT")]
    head = f"WORKER_HOME=/srv/me PREFIX=/opt/w DATA=/opt/w/data ARCHIVES=/opt/a CODECOME={codecome}\n"
    out = subprocess.run(["bash", "-euc", head + block + 'echo "$WEB_HIDDEN"'], capture_output=True, text=True)
    assert out.stdout.strip() == hidden, out.stderr
