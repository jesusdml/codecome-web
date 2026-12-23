#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
#
# CodeCome Web installer for Debian / Ubuntu (systemd). Run it from the unpacked source tree:
#
#     sudo ./install.sh                 interactive (recommended the first time)
#     sudo ./install.sh --yes [opts]    non-interactive: defaults + the options below
#
# It does everything, nothing to do outside it: system packages, service users and group,
# directories and permissions, the Python virtualenv, systemd units, HTTPS with a local CA,
# the first admin account; then it starts the services and checks they answer.
# Re-running it upgrades an existing installation (the answers are kept in its manifest).
# CodeCome itself: if it is not already there, this installer OFFERS to install it too (git clone
# a pinned tag + its own `make venv`) - asked first, same as before, nothing changes if declined.
#
# Options (all optional; interactive mode asks for anything not given):
#   --codecome DIR        where CodeCome is (or should be cloned)  (default /opt/CodeCome)
#   --codecome-ref REF    CodeCome version to clone if missing     (default: a pinned commit; tag, branch or full hash)
#   --install-codecome    with --yes: actually clone it if missing (default: ask; see note below)
#   --prefix DIR          where CodeCome Web goes                 (default /opt/codecome-web)
#   --data DIR            runtime data                            (default PREFIX/data)
#   --archives DIR        encrypted archives                      (default /opt/codecome-archives)
#   --web-user NAME       user of the web service                 (default codecomeweb)
#   --worker-user NAME    user of the worker (runs phases, Docker) (default codecome)
#   --group NAME          group shared by both                    (default codecome-web)
#   --ip "IP1 IP2"        address(es) the HTTPS certificate is for (default: every IPv4 of this host)
#   --names "n1 n2"       DNS names for the certificate           (default: host name)
#   --host ADDR           address the web listens on              (default: same as --ip)
#   --port N              HTTPS port                              (default 8100)
#   --admin NAME          first admin web user (password: asked, or one line on stdin with --yes)
#   --admin-password-file F   read that password from F (first line; keep it 0600, delete it after)
#   --skip-docker         do not check or offer Docker (e.g. it is managed elsewhere)
#   --install-opencode    with --yes: install opencode if missing (default: ask)
#   --install-codeql      with --yes: let CodeCome download CodeQL (~400 MB) (default: ask)
#   --opencode-version V  opencode version to install if missing   (default: 1.19.6)
#   --yes                 do not ask; accept defaults and the warnings shown
#
# Note on --install-codecome: cloning CodeCome reaches the network and runs its own setup, unlike
# every other --yes default here - so --yes ALONE still exits (same as before) if CodeCome is
# missing; pass --install-codecome too for a fully unattended run that installs it.
set -euo pipefail
umask 022

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TLS_DIR=/etc/codecome-web/tls
UNIT_DIR=/etc/systemd/system
PKGS=(python3 python3-venv gpg openssl rsync acl ca-certificates curl iproute2 git)
CODECOME_PKGS=(make python3 python3-venv git ca-certificates)  # what CodeCome's own `make venv` needs
CODECOME_REPO="https://github.com/pruiz/CodeCome"
# The CodeCome this web is built and tested against: v0.85-244-g3fcfe1b, i.e. 244 commits past its only
# tag. The tag itself is too old (one Phase 1 prompt instead of 1a/1b/1c: the mock ran "successfully"
# and produced nothing, seen for real 2026-11-30), so a full commit hash is pinned. Bump it when this
# web is tested against a newer CodeCome.
CODECOME_DEFAULT_REF="3fcfe1b7e11349e8fd6bbf769eee8269b13effba"
YES=0
SKIP_DOCKER=0
INSTALL_CODECOME=0
INSTALL_OPENCODE=0
INSTALL_CODEQL=0
OPENCODE_VERSION="1.19.6"   # what the maintainer runs; the official installer only does OpenCode 1
OPENCODE_LINK=""
declare -A OPT=()
CREATED_USERS=() CREATED_GROUPS=() ADDED_TO_GROUPS=() ACLS=() INSTALLED_PKGS=()

# ---------------------------------------------------------------- helpers
say()  { printf '%s\n' "$*"; }
step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
warn() { printf '\033[33m!! %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31mxx %s\033[0m\n' "$*" >&2; exit 1; }

ask() {  # ask VAR "question" "default"
  local __var=$1 q=$2 def=${3-} ans
  if [ -n "${OPT[$__var]-}" ]; then printf -v "$__var" '%s' "${OPT[$__var]}"; return; fi
  if [ "$YES" = 1 ]; then printf -v "$__var" '%s' "$def"; return; fi
  read -r -p "$q [${def}]: " ans </dev/tty || true
  printf -v "$__var" '%s' "${ans:-$def}"
}

confirm() {  # confirm "question" [default y|n]  -> 0 yes, 1 no
  local q=$1 def=${2:-y} ans
  if [ "$YES" = 1 ]; then return 0; fi  # --yes accepts the defaults AND the warnings shown
  read -r -p "$q [$([ "$def" = y ] && echo Y/n || echo y/N)]: " ans </dev/tty || true
  ans=${ans:-$def}
  [[ "$ans" =~ ^[YySs] ]]
}

safe_path() {  # absolute, no spaces or shell/sed specials: these end up in unit files
  [[ "$1" =~ ^/[A-Za-z0-9._/-]*$ ]] && [[ "$1" != *..* ]] || die "Unsupported path: '$1' (letters, digits, . _ - / only)"
}
safe_name() { [[ "$1" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || die "Unsupported user/group name: '$1'"; }

as_user() { runuser -u "$1" -- "${@:2}"; }

under_home() { case "$1" in /home/*|/root/*) return 0 ;; *) return 1 ;; esac; }

# ---------------------------------------------------------------- options
while [ $# -gt 0 ]; do
  case "$1" in
    --yes|-y) YES=1 ;;
    --codecome) OPT[CODECOME]=$2; shift ;;
    --codecome-ref) OPT[CODECOME_REF]=$2; shift ;;
    --prefix) OPT[PREFIX]=$2; shift ;;
    --data) OPT[DATA]=$2; shift ;;
    --archives) OPT[ARCHIVES]=$2; shift ;;
    --web-user) OPT[WEB_USER]=$2; shift ;;
    --worker-user) OPT[WORKER_USER]=$2; shift ;;
    --group) OPT[GROUP]=$2; shift ;;
    --ip) OPT[IP]=$2; shift ;;
    --names) OPT[NAMES]=$2; shift ;;
    --host) OPT[HOST]=$2; shift ;;
    --port) OPT[PORT]=$2; shift ;;
    --admin) OPT[ADMIN]=$2; shift ;;
    --admin-password-file) OPT[ADMIN_PW_FILE]=$2; shift ;;
    --skip-docker) SKIP_DOCKER=1 ;;
    --install-opencode) INSTALL_OPENCODE=1 ;;
    --install-codeql) INSTALL_CODEQL=1 ;;
    --opencode-version) OPENCODE_VERSION=$2; shift ;;
    --install-codecome) INSTALL_CODECOME=1 ;;
    -h|--help) sed -n '5,32s/^# \{0,1\}//p' "$0"; exit 0 ;;
    *) die "Unknown option: $1 (see --help)" ;;
  esac
  shift
done

[ "$(id -u)" -eq 0 ] || die "Run it with sudo: sudo $0"
[ -f "$SRC/app/main.py" ] && [ -f "$SRC/worker.py" ] || die "Run it from the CodeCome Web source tree."
. /etc/os-release 2>/dev/null || true
[[ " ${ID:-} ${ID_LIKE:-} " == *" debian "* || "${ID:-}" == debian || "${ID:-}" == ubuntu ]] \
  || die "This installer supports Debian and Ubuntu (found: ${PRETTY_NAME:-unknown})."
command -v systemctl >/dev/null || die "systemd is required."

say "CodeCome Web installer — $(sed -n 's/^version = "\(.*\)"/\1/p' "$SRC/pyproject.toml")"

# Python first, before anything is cloned, downloaded or installed: a too old Python used to show only
# after CodeCome's whole setup and the CodeQL download (seen for real 2026-12-02).
check_python() {
  local v
  if command -v python3 >/dev/null; then
    v=$(python3 -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])')
  else  # not installed yet (it is in PKGS): look at what apt would install
    v=$(LC_ALL=C apt-cache policy python3 2>/dev/null | sed -n 's/^ *Candidate: *//p')
    [[ "$v" =~ ^[0-9]+\.[0-9]+ ]] || return 0  # no package lists yet: checked again once installed
  fi
  dpkg --compare-versions "$v" ge 3.11 \
    || die "Python 3.11 or newer is required (this system has $v): use Debian 12 or Ubuntu 24.04, or newer."
}
check_python

# CodeCome's own setup: `make venv` needs make and python3-venv, which a minimal Debian lacks
# (seen for real 2026-11-30) and which the general package step comes too late to provide.
codecome_venv() {
  local m=() p
  for p in "${CODECOME_PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || m+=("$p"); done
  if [ "${#m[@]}" -gt 0 ]; then
    say "Installing what CodeCome's setup needs: ${m[*]}"
    DEBIAN_FRONTEND=noninteractive apt-get update -q \
      && DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${m[@]}" \
      || die "Could not install: ${m[*]}"
    INSTALLED_PKGS+=("${m[@]}")
  fi
  # CodeCome's own setup ends by downloading CodeQL (~400 MB), silently and for a long time on a slow
  # link (seen for real 2026-11-30). Ask first, like every other third-party download here; when
  # declined, CodeCome's Makefile honours CODEQL=0 and records CodeQL as disabled.
  local codeql_env=()
  if grep -q "codeql.py install" "$CODECOME/Makefile" 2>/dev/null && ! ls "$CODECOME"/.tools/codeql/*/current/codeql >/dev/null 2>&1; then
    warn "CodeCome's setup downloads CodeQL (about 400 MB; it can take a long time on a slow connection)."
    echo "    CodeQL has its own licence (GitHub): check it before analysing code that is not open source."
    if [ "$INSTALL_CODEQL" = 1 ] || { [ "$YES" != 1 ] && confirm "Download CodeQL now?" y; }; then
      :
    else
      codeql_env=(CODEQL=0)
      warn "Skipping CodeQL. To add it later: cd $CODECOME && sudo make venv"
    fi
  fi
  say "Setting up CodeCome's own virtualenv (make venv - its own requirements.txt, nothing duplicated here)..."
  # CodeCome's CodeQL download (~400 MB) prints no progress, so a minute-long silence looks like a hang
  # (user, 2026-11-30). It writes a growing zip under its own tmp/: watch that file and say how far it got.
  ( cd "$CODECOME" && env "${codeql_env[@]}" make venv ) &
  local mpid=$! rc=0
  (
    last=0
    while kill -0 "$mpid" 2>/dev/null; do
      f=$(ls -t "$CODECOME"/tmp/codecome-codeql-*/*.zip 2>/dev/null | head -1 || true)
      if [ -n "$f" ]; then
        sz=$(stat -c %s "$f" 2>/dev/null || echo 0)
        printf '  CodeQL download: %d MB so far (%d kB/s)\n' $((sz / 1048576)) $(( (sz - last) / 1024 / 15 ))
        last=$sz
      fi
      sleep 15
    done
  ) &
  local wpid=$!
  wait "$mpid" || rc=$?
  kill "$wpid" 2>/dev/null || true; wait "$wpid" 2>/dev/null || true
  [ "$rc" -eq 0 ] \
    || die "CodeCome's own 'make venv' failed in $CODECOME - read the error above (network? missing package?), then re-run this installer."
}

# An installation already here, wherever it was put: its web unit says where, its manifest the rest.
UNIT_PREFIX=$(sed -n 's/^WorkingDirectory=//p' "$UNIT_DIR/codecome-web.service" 2>/dev/null | head -n 1 || true)
OLD_MANIFEST="${OPT[PREFIX]:-${UNIT_PREFIX:-/opt/codecome-web}}"
OLD_MANIFEST="${OLD_MANIFEST%/}/.install-manifest"
if [ -z "${OPT[CODECOME]-}" ] && [ -f "$OLD_MANIFEST" ]; then
  OPT[CODECOME]=$(sed -n 's/^CODECOME=//p' "$OLD_MANIFEST")
fi

# ---------------------------------------------------------------- 1. CodeCome first
step "1/9 CodeCome"
ask CODECOME "Where is CodeCome installed?" "${OPT[CODECOME]:-/opt/CodeCome}"
CODECOME=${CODECOME%/}
safe_path "$CODECOME"
if [ ! -d "$CODECOME" ] || [ ! -f "$CODECOME/Makefile" ] || [ ! -d "$CODECOME/itemdb" ]; then
  warn "CodeCome was not found in $CODECOME (it needs at least a Makefile and an itemdb/ folder)."
  if [ -e "$CODECOME" ] && [ -n "$(ls -A "$CODECOME" 2>/dev/null)" ]; then
    say  "$CODECOME already exists and is not empty, so it will not be cloned into automatically."
    say  "Install CodeCome first ($CODECOME_REPO), then run this installer again."
    say  "Nothing has been changed."
    exit 3
  fi
  # Under --yes (unattended), fetching and running a third-party project's own setup is NOT
  # implied by "accept the defaults" alone - unlike every other --yes default here, it reaches
  # out to the network and runs code this installer does not control. Needs the explicit
  # --install-codecome flag in that mode; interactively it's still just a normal confirm().
  INSTALL_IT=0
  if [ "${INSTALL_CODECOME:-0}" = 1 ] || { [ "$YES" != 1 ] && confirm "Install CodeCome now (git clone into $CODECOME)?" y; }; then
    INSTALL_IT=1
  fi
  if [ "$INSTALL_IT" = 1 ]; then
    ask CODECOME_REF "Which CodeCome version (tag/branch)?" "${OPT[CODECOME_REF]:-$CODECOME_DEFAULT_REF}"
    command -v git >/dev/null || { DEBIAN_FRONTEND=noninteractive apt-get update -q \
      && DEBIAN_FRONTEND=noninteractive apt-get install -y -q git && INSTALLED_PKGS+=(git); }
    command -v git >/dev/null || die "git is required to install CodeCome automatically."
    say "Cloning CodeCome ($CODECOME_REF) into $CODECOME..."
    if [[ "$CODECOME_REF" =~ ^[0-9a-f]{40}$ ]]; then  # a full commit hash: clone cannot take one, fetch can
      { git init -q "$CODECOME" && git -C "$CODECOME" remote add origin "$CODECOME_REPO" \
          && git -C "$CODECOME" fetch -q --depth 1 origin "$CODECOME_REF" \
          && git -C "$CODECOME" -c advice.detachedHead=false checkout -q FETCH_HEAD; } \
        || { rm -rf "$CODECOME"; die "Could not fetch CodeCome $CODECOME_REF from $CODECOME_REPO."; }
    else
      git clone --quiet --depth 1 --branch "$CODECOME_REF" "$CODECOME_REPO" "$CODECOME" \
        || die "Could not clone CodeCome from $CODECOME_REPO (ref $CODECOME_REF)."
    fi
    codecome_venv
    say "CodeCome installed in $CODECOME"
  else
    say "Install CodeCome first ($CODECOME_REPO), then run this installer again."
    say "Nothing has been changed."
    exit 3
  fi
else
  for f in codecome.yml tools/gate-check.py src; do
    [ -e "$CODECOME/$f" ] || { warn "$CODECOME/$f is missing (an adapted CodeCome?)."; confirm "Use this CodeCome anyway?" y || exit 3; }
  done
  say "CodeCome found in $CODECOME"
  if [ ! -x "$CODECOME/.venv/bin/python" ]; then  # e.g. a clone whose setup failed on a previous run
    warn "$CODECOME has no .venv (CodeCome's own 'make venv' has not been run)."
    if [ "${INSTALL_CODECOME:-0}" = 1 ] || { [ "$YES" != 1 ] && confirm "Run CodeCome's setup now (make venv)?" y; }; then
      codecome_venv
    else
      warn "Continuing: phases will fail until 'make venv' has been run in $CODECOME."
    fi
  fi
fi

# ---------------------------------------------------------------- 2. where we go (and upgrade?)
step "2/9 Where CodeCome Web goes"
ask PREFIX "Install CodeCome Web in" "${UNIT_PREFIX:-/opt/codecome-web}"
PREFIX=${PREFIX%/}; safe_path "$PREFIX"
MANIFEST="$PREFIX/.install-manifest"
OPENCODE_LOCAL_DIR=/etc/codecome-web   # root's: the administrator's own opencode providers (AR-02)
if [ -f "$MANIFEST" ]; then
  say "An existing installation was found: it will be UPGRADED with its previous answers."
  while IFS='=' read -r k v; do
    case "$k" in DATA|ARCHIVES|WEB_USER|WORKER_USER|GROUP|IP|NAMES|HOST|PORT|ADMINS)
      [ -n "${OPT[$k]-}" ] || OPT[$k]=$v ;; esac
  done < "$MANIFEST"
  UPGRADE=1
else
  UPGRADE=0
fi
ask DATA "Runtime data in" "$PREFIX/data";              DATA=${DATA%/}; safe_path "$DATA"
ask ARCHIVES "Encrypted archives in" "/opt/codecome-archives"; ARCHIVES=${ARCHIVES%/}; safe_path "$ARCHIVES"
for p in "$DATA" "$ARCHIVES"; do
  case "$p/" in "$CODECOME"/*) die "$p must not be inside CodeCome's folder." ;; esac
done

# Upgrading restarts the worker, which kills whatever phase it is running (and wastes what it cost).
if [ "$UPGRADE" = 1 ] && [ -f "$DATA/jobs.db" ] && systemctl is-active --quiet codecome-worker; then
  RUNNING=$(as_user "${OPT[WEB_USER]:-codecomeweb}" python3 -c 'import sqlite3, sys
print(sqlite3.connect(sys.argv[1], timeout=10).execute("SELECT COUNT(*) FROM jobs WHERE status=?", ("running",)).fetchone()[0])' "$DATA/jobs.db") \
    || die "Could not check whether a job is running ($DATA/jobs.db)."
  if [ "$RUNNING" != 0 ]; then
    warn "A job is running: upgrading now would stop it."
    [ "$YES" != 1 ] && confirm "Upgrade anyway and stop it?" n || die "Nothing changed. Run it again when the job has ended."
  fi
fi

# ---------------------------------------------------------------- 3. users
step "3/9 Service users"
say "Two users are recommended: the web (no privileges) and the worker (runs the phases, uses Docker)."
ask WEB_USER "User for the web service" "codecomeweb";    safe_name "$WEB_USER"
ask WORKER_USER "User for the worker" "codecome";         safe_name "$WORKER_USER"
ask GROUP "Group shared by both" "codecome-web";          safe_name "$GROUP"
if [ "$WEB_USER" = "$WORKER_USER" ]; then
  warn "One user for both services loses the separation: a compromised web would hold the API keys and Docker."
  confirm "I understand; continue with a single user?" n || die "Choose two different users."
fi
if id "$WORKER_USER" >/dev/null 2>&1 && [ "$(id -u "$WORKER_USER")" -ge 1000 ]; then
  warn "$WORKER_USER is a personal account: joining the 'docker' group makes it equivalent to root on this host."
  confirm "Continue with $WORKER_USER as the worker?" n || die "Choose another worker user."
fi

# ---------------------------------------------------------------- 4. packages
step "4/9 System packages"
MISSING=()
for p in "${PKGS[@]}"; do dpkg -s "$p" >/dev/null 2>&1 || MISSING+=("$p"); done
if [ ${#MISSING[@]} -gt 0 ]; then
  say "Missing: ${MISSING[*]}"
  confirm "Install them with apt?" y || die "These packages are required."
  apt-get update -q
  DEBIAN_FRONTEND=noninteractive apt-get install -y -q "${MISSING[@]}"
  INSTALLED_PKGS+=("${MISSING[@]}")
else
  say "All present: ${PKGS[*]}"
fi
check_python  # again: python3 may have been installed just now
if [ "$SKIP_DOCKER" = 0 ] && ! command -v docker >/dev/null; then
  warn "Docker is not installed. CodeCome runs its sandboxes with it."
  if confirm "Install Docker from the distribution (docker.io)?" y; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io; INSTALLED_PKGS+=(docker.io)
  else
    warn "Continuing without Docker: phases that need a sandbox will fail until it is installed."
  fi
fi

# CodeCome's sandboxes are Compose projects, and distributions ship `docker compose` and its builder
# apart from Docker itself. Without buildx, Compose falls back to the old builder, which keeps the
# intermediate images with the audited code in them.
apt_candidate() { LC_ALL=C apt-cache policy "$1" 2>/dev/null | sed -n 's/^ *Candidate: *\([0-9]*:\)\{0,1\}//p'; }

docker_plugin() {  # docker_plugin NAME VERSION_REGEX PACKAGE...: the first package offering that version
  local name=$1 want=$2 p; shift 2
  docker "$name" version >/dev/null 2>&1 && return 0
  for p in "$@"; do
    [[ "$(apt_candidate "$p")" =~ $want ]] || continue
    if confirm "Install '$p' (docker $name, needed by CodeCome's sandboxes)?" y; then
      # --no-remove: never swap the Docker already there for another one to get a plugin
      if DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-remove "$p"; then INSTALLED_PKGS+=("$p"); return 0; fi
    fi
    break
  done
  warn "'docker $name' is not available: install it, or the sandboxes will not work as they should."
}

if [ "$SKIP_DOCKER" = 0 ] && command -v docker >/dev/null \
  && ! { docker compose version && docker buildx version; } >/dev/null 2>&1; then
  apt-get update -q || warn "apt-get update failed: the package lists may be old."
  # "-plugin": Docker's own repository. Debian 12's "docker-compose" is the old 1.x: not that one.
  docker_plugin compose '^[2-9]' docker-compose-plugin docker-compose-v2 docker-compose
  docker_plugin buildx '^[0-9]' docker-buildx-plugin docker-buildx
fi

# ---------------------------------------------------------------- 5. users, group, permissions
step "5/9 Users, group and permissions"
if ! getent group "$GROUP" >/dev/null; then groupadd --system "$GROUP"; CREATED_GROUPS+=("$GROUP"); say "group $GROUP created"; fi
for u in "$WEB_USER" "$WORKER_USER"; do
  if ! id "$u" >/dev/null 2>&1; then
    useradd --system --user-group --create-home --home-dir "/var/lib/$u" --shell /usr/sbin/nologin "$u"
    CREATED_USERS+=("$u"); say "user $u created (home /var/lib/$u)"
  fi
  if ! id -nG "$u" | tr ' ' '\n' | grep -qx "$GROUP"; then usermod -aG "$GROUP" "$u"; ADDED_TO_GROUPS+=("$u:$GROUP"); fi
done
WORKER_HOME=$(getent passwd "$WORKER_USER" | cut -d: -f6)
WEB_PRIMARY=$(id -gn "$WEB_USER")
if command -v docker >/dev/null && getent group docker >/dev/null && ! id -nG "$WORKER_USER" | tr ' ' '\n' | grep -qx docker; then
  if confirm "Add $WORKER_USER to the 'docker' group (needed to run CodeCome's sandboxes)?" y; then
    usermod -aG docker "$WORKER_USER"; ADDED_TO_GROUPS+=("$WORKER_USER:docker")
  fi
fi

# opencode: CodeCome runs EVERY phase through it (even the mock profile), so without it nothing runs
# (seen for real 2026-11-30 on a minimal Debian). It is the official installer of a third party, so
# it is asked about, shown, and - under --yes - needs its own flag, like cloning CodeCome. It runs
# as the worker (its home gets ~/.opencode), then /usr/local/bin gets a link so the service finds it.
if ! command -v opencode >/dev/null; then
  warn "opencode (the agent CLI CodeCome runs on) is not installed: no phase can run without it."
  if [ "$INSTALL_OPENCODE" = 1 ] || { [ "$YES" != 1 ] && confirm "Install opencode $OPENCODE_VERSION now (official installer, https://opencode.ai/install, run as $WORKER_USER)?" y; }; then
    OC_TMP=$(mktemp); trap 'rm -f "$OC_TMP"' EXIT
    curl -fsSL https://opencode.ai/install -o "$OC_TMP" || die "Could not download the opencode installer."
    chmod 0644 "$OC_TMP"
    as_user "$WORKER_USER" env HOME="$WORKER_HOME" bash "$OC_TMP" --version "$OPENCODE_VERSION" --no-modify-path \
      || die "The opencode installer failed - see its output above."
    [ -x "$WORKER_HOME/.opencode/bin/opencode" ] || die "opencode was not found in $WORKER_HOME/.opencode/bin after installing."
    ln -sf "$WORKER_HOME/.opencode/bin/opencode" /usr/local/bin/opencode
    OPENCODE_LINK=/usr/local/bin/opencode
    say "opencode $(as_user "$WORKER_USER" /usr/local/bin/opencode --version 2>/dev/null || echo "$OPENCODE_VERSION") installed ($OPENCODE_LINK)"
  else
    warn "Continuing without opencode: install it (https://opencode.ai/docs/#install) before running any phase."
  fi
fi

grant_traverse() {  # grant_traverse USER PATH: +x on every parent the user cannot cross (ACL, not chmod)
  local u=$1 d; d=$(dirname "$2")
  while [ "$d" != / ]; do
    if [ -d "$d" ] && ! as_user "$u" test -x "$d"; then
      if confirm "$u cannot enter $d. Grant it with an ACL (setfacl -m u:$u:x)?" y; then
        setfacl -m "u:$u:x" "$d"; ACLS+=("$d|u:$u")
      else die "$u needs to reach $2."; fi
    fi
    d=$(dirname "$d")
  done
}
for p in "$PREFIX" "$DATA" "$ARCHIVES" "$CODECOME"; do
  grant_traverse "$WEB_USER" "$p/x"; grant_traverse "$WORKER_USER" "$p/x"
done
# CodeCome's workspace: the worker writes there, the web reads it.
if ! as_user "$WORKER_USER" test -w "$CODECOME" -a -w "$CODECOME/itemdb"; then
  if confirm "$WORKER_USER cannot write in $CODECOME. Grant read/write with ACLs (recursive, also for new files)?" y; then
    setfacl -R -m "u:$WORKER_USER:rwX" "$CODECOME"; setfacl -R -d -m "u:$WORKER_USER:rwX" "$CODECOME"
    ACLS+=("$CODECOME|u:$WORKER_USER|R")
  else warn "The worker will not be able to run phases until it can write in $CODECOME."; fi
fi
if ! as_user "$WEB_USER" test -r "$CODECOME/itemdb" -a -x "$CODECOME/itemdb"; then
  if confirm "$WEB_USER cannot read $CODECOME. Grant read-only with ACLs (recursive, also for new files)?" y; then
    setfacl -R -m "u:$WEB_USER:rX" "$CODECOME"; setfacl -R -d -m "u:$WEB_USER:rX" "$CODECOME"
    ACLS+=("$CODECOME|u:$WEB_USER|R")
  else warn "The web will not be able to show findings until it can read $CODECOME."; fi
fi
# codecome.yml itself (seen for real, 2026-11-30): the ACLs above cover new files, but an existing
# codecome.yml - CodeCome's own, not ours - may still refuse the worker write access it needs to
# rename an audit on upload (app/project_cfg.py set_name() rewrites it in place on purpose).
bash "$SRC/tools/fix-codecome-perms.sh" "$CODECOME" "$WORKER_USER" || true

# ---------------------------------------------------------------- 6. code, venv, config, dirs
step "6/9 Code, Python environment and directories"
if [ "$UPGRADE" = 1 ]; then systemctl stop codecome-web codecome-worker 2>/dev/null || true; fi
install -d -o root -g root -m 0755 "$PREFIX" "$PREFIX/deploy"
# config/ is shared: the web writes profiles.json and providers.json from Settings (seen for real on the
# first deployment: it was root-only and every save failed), so it is group-writable by the service group.
install -d -o root -g "$GROUP" -m 2775 "$PREFIX/config"
rsync -a --delete --exclude __pycache__ "$SRC/app" "$SRC/tools" "$PREFIX/"
install -o root -g root -m 0644 "$SRC/worker.py" "$SRC/requirements.txt" "$SRC/pyproject.toml" \
  "$SRC/LICENSE" "$SRC/AGPL-LICENSE" "$SRC/NOTICE" "$PREFIX/"
install -o root -g root -m 0755 "$SRC/deploy/tls-setup.sh" "$PREFIX/deploy/tls-setup.sh"
install -o root -g root -m 0755 "$SRC/deploy/check.sh" "$PREFIX/deploy/check.sh"
install -o root -g root -m 0755 "$SRC/deploy/migrate-opencode-cfg.py" "$PREFIX/deploy/migrate-opencode-cfg.py"
install -o root -g root -m 0755 "$SRC/uninstall.sh" "$PREFIX/uninstall.sh"
rsync -a --delete "$SRC/deploy/templates" "$PREFIX/deploy/"
[ -e "$PREFIX/config/profiles.json" ] || install -m 0644 "$SRC/config/profiles.example.json" "$PREFIX/config/profiles.json"
[ -e "$PREFIX/config/providers.json" ] || install -m 0644 "$SRC/config/providers.example.json" "$PREFIX/config/providers.json"
install -m 0644 "$SRC/config/prices.json" "$PREFIX/config/prices.json"   # ours: refreshed on upgrade
[ -d "$SRC/config/mock" ] && rsync -a "$SRC/config/mock" "$PREFIX/config/"
chown -R root:root "$PREFIX/app" "$PREFIX/tools"; chmod -R go-w "$PREFIX/app" "$PREFIX/tools"
chown -R root:"$GROUP" "$PREFIX/config"
chmod 0664 "$PREFIX/config/profiles.json" "$PREFIX/config/providers.json"
chmod 0644 "$PREFIX/config/prices.json"   # ours, refreshed on upgrade: not writable by the services
[ -x "$PREFIX/.venv/bin/python" ] || python3 -m venv "$PREFIX/.venv"
"$PREFIX/.venv/bin/pip" install -q --disable-pip-version-check -r "$PREFIX/requirements.txt"
# AR-02: the file opencode reads is written by the worker from providers.json (the web only writes data).
# The administrator's own provider entries live in a file only root writes; an old config/opencode.json
# (which the web used to write) is carried over once, then kept aside, root-only.
install -d -o root -g root -m 0755 "$OPENCODE_LOCAL_DIR"
python3 "$PREFIX/deploy/migrate-opencode-cfg.py" --config "$PREFIX/config" --local "$OPENCODE_LOCAL_DIR/opencode.local.json" \
  --backup-dir "$OPENCODE_LOCAL_DIR" || warn "The opencode.json migration did not finish: see above (nothing was lost)."
# Data: web and worker share it through GROUP (setgid keeps the group on new files).
install -d -o "$WEB_USER" -g "$GROUP" -m 2770 "$DATA" "$DATA/logs" "$DATA/secrets" "$DATA/uploads"
install -d -o "$WORKER_USER" -g "$GROUP" -m 2750 "$ARCHIVES"
[ -e "$WORKER_HOME/worker.env" ] || install -o "$WORKER_USER" -g "$(id -gn "$WORKER_USER")" -m 0600 /dev/null "$WORKER_HOME/worker.env"
say "code in $PREFIX, data in $DATA, archives in $ARCHIVES"

# The file opencode reads must exist before anything starts it (the warm-up below, the first phase).
as_user "$WORKER_USER" env HOME="$WORKER_HOME" CODECOME_PROFILES="$PREFIX/config/profiles.json" CODECOME_DATA="$DATA" \
  "$PREFIX/.venv/bin/python" "$PREFIX/worker.py" --write-opencode-config \
  || warn "Could not write opencode's configuration now: the worker will do it when it starts."

# opencode's first start takes minutes: it runs on its own from here, while the rest goes on, and
# carries on after this installer ends. Whatever needs opencode meanwhile waits for it (a lock).
systemctl stop codecome-opencode-warmup 2>/dev/null || true
systemctl reset-failed codecome-opencode-warmup 2>/dev/null || true
if command -v opencode >/dev/null; then
  if systemd-run --quiet --unit=codecome-opencode-warmup --uid="$WORKER_USER" \
       --setenv=HOME="$WORKER_HOME" --setenv=USER="$WORKER_USER" --setenv=LANG=C.UTF-8 --setenv=TERM=dumb \
       --setenv=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
       --setenv=OPENCODE_ENABLE_EXA=1 --setenv=MOCKLLM_PORT=18080 \
       "$PREFIX/.venv/bin/python" -I "$PREFIX/tools/opencode_warmup.py" "$CODECOME"; then
    say "opencode's first-time setup started in the background"
  else
    warn "Could not start opencode's setup in the background: it will be done at the final check."
  fi
fi

# ---------------------------------------------------------------- 7. HTTPS
step "7/9 HTTPS (local CA)"
# Every IPv4 this host can be reached on, the default route's first (user, 2026-11-30: in a VirtualBox
# VM the default route is the NAT address, while the browser reaches it on the host-only one).
# Container and virtual bridges are left out: nobody browses to docker0.
ROUTE_IP=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p' | head -1)
ALL_IPS=$(ip -4 -o addr show scope global 2>/dev/null | awk '$2 !~ /^(lo$|docker|br-|veth|virbr|lxc|cni|flannel|tailscale)/ {sub(/\/.*/, "", $4); print $4}')
DEF_IP=$(printf '%s\n' $ROUTE_IP $ALL_IPS | awk 'NF && !seen[$0]++' | tr '\n' ' ' | sed 's/ $//')
DEF_NAMES=$(printf '%s\n' "$(hostname -s)" "$(hostname -f 2>/dev/null || true)" | grep -E '^[A-Za-z0-9.-]+$' | sort -u | tr '\n' ' ' | sed 's/ $//')
ask IP "IP addresses for the certificate (space or comma separated)" "$DEF_IP"
IP=$(printf '%s' "$IP" | tr ',' ' ' | xargs)   # one space-separated list, however it was typed
for a in $IP; do [[ "$a" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]] || die "Not an IPv4 address: $a"; done
FIRST_IP=${IP%% *}
ask NAMES "DNS names for the certificate (space separated)" "$DEF_NAMES"
# One address: listen on it. Several: listen on all of them (0.0.0.0), the certificate covers each.
ask HOST "Address the web listens on" "$([ "$IP" = "$FIRST_IP" ] && echo "$FIRST_IP" || echo 0.0.0.0)"
ask PORT "HTTPS port" "8100"
[[ "$PORT" =~ ^[0-9]{2,5}$ ]] && [ "$PORT" -ge 1024 ] && [ "$PORT" -le 65535 ] || die "Port must be 1024-65535 (no extra privileges)."
[[ "$HOST" =~ ^[0-9.]+$|^::?$|^[0-9a-fA-F:]+$ ]] || die "Listen address must be an IP (e.g. $FIRST_IP or 0.0.0.0)."
"$PREFIX/deploy/tls-setup.sh" --dir "$TLS_DIR" --group "$WEB_PRIMARY" --ip "$IP" --names "$NAMES"

# ---------------------------------------------------------------- 8. first admin + units
step "8/9 First administrator and services"
ADMINS=${OPT[ADMINS]-}
# Administrators added by hand to the web unit stay: the unit is written again below.
UNIT_ADMINS=$(sed -n 's/^Environment=CODECOME_ADMINS=//p' "$UNIT_DIR/codecome-web.service" 2>/dev/null | head -n 1 || true)
if [ "$UPGRADE" = 1 ] && [[ "$UNIT_ADMINS" =~ ^[A-Za-z0-9_.,-]+$ ]]; then ADMINS=$UNIT_ADMINS; fi
USERS_FILE="$DATA/users.json"
if [ -n "${OPT[ADMIN]-}" ] || [ ! -s "$USERS_FILE" ]; then
  ask ADMIN "Name of the first admin web user" "${SUDO_USER:-admin}"
  [[ "$ADMIN" =~ ^[A-Za-z0-9_.-]{1,64}$ ]] || die "Admin name: letters, digits, _ . - only."
  # A new users file starts with its first administrator marked in it; an existing one is not re-rolled.
  ROLE=(); [ -s "$USERS_FILE" ] || ROLE=(--admin)
  if [ -n "${OPT[ADMIN_PW_FILE]-}" ]; then
    [ -r "${OPT[ADMIN_PW_FILE]}" ] || die "Cannot read ${OPT[ADMIN_PW_FILE]}"
    as_user "$WEB_USER" env CODECOME_USERS="$USERS_FILE" "$PREFIX/.venv/bin/python" "$PREFIX/tools/adduser.py" \
      ${ROLE[@]+"${ROLE[@]}"} --password-stdin "$ADMIN" < "${OPT[ADMIN_PW_FILE]}"
  elif [ "$YES" = 1 ]; then
    as_user "$WEB_USER" env CODECOME_USERS="$USERS_FILE" "$PREFIX/.venv/bin/python" "$PREFIX/tools/adduser.py" ${ROLE[@]+"${ROLE[@]}"} --password-stdin "$ADMIN"
  else
    say "Password for $ADMIN (at least 12 characters; not shown while typing):"
    as_user "$WEB_USER" env CODECOME_USERS="$USERS_FILE" "$PREFIX/.venv/bin/python" "$PREFIX/tools/adduser.py" ${ROLE[@]+"${ROLE[@]}"} "$ADMIN" </dev/tty
  fi
  case ",$ADMINS," in *",$ADMIN,"*) ;; *) ADMINS=${ADMINS:+$ADMINS,}$ADMIN ;; esac
fi

PROTECT=true; WORKER_RW=""
for p in "$PREFIX" "$DATA" "$ARCHIVES" "$CODECOME" "$WORKER_HOME"; do
  if under_home "$p"; then PROTECT=read-only; fi
done
if [ "$PROTECT" = read-only ]; then  # only what the worker writes; ProtectSystem=full already allows /opt
  WORKER_RW="ReadWritePaths=$CODECOME $DATA $ARCHIVES $WORKER_HOME"
  say "Some paths are under /home: /home is read-only for the services except those paths."
fi
# AR-02: the web does not see the worker's home. If something it must read lives inside it, only the
# folder with what opencode reads is hidden (hiding the whole home would hide that too).
WEB_HIDDEN=$WORKER_HOME
for p in "$PREFIX" "$DATA" "$ARCHIVES" "$CODECOME"; do
  case "$p/" in "${WORKER_HOME%/}"/*) WEB_HIDDEN=${WORKER_HOME%/}/.codecome-web ;; esac
done
render() {  # render TEMPLATE OUT
  sed -e "s|@WEB_USER@|$WEB_USER|g" -e "s|@WORKER_USER@|$WORKER_USER|g" -e "s|@GROUP@|$GROUP|g" \
      -e "s|@PREFIX@|$PREFIX|g" -e "s|@DATA@|$DATA|g" -e "s|@ARCHIVES@|$ARCHIVES|g" -e "s|@CODECOME@|$CODECOME|g" \
      -e "s|@HOST@|$HOST|g" -e "s|@PORT@|$PORT|g" -e "s|@TLS_DIR@|$TLS_DIR|g" -e "s|@ADMINS@|$ADMINS|g" \
      -e "s|@WEB_GROUP@|$WEB_PRIMARY|g" -e "s|@WORKER_GROUP@|$(id -gn "$WORKER_USER")|g" \
      -e "s|@WORKER_HOME@|$WORKER_HOME|g" -e "s|@WEB_HIDDEN@|$WEB_HIDDEN|g" -e "s|@PROTECT_HOME@|$PROTECT|g" -e "s|@WORKER_RW@|$WORKER_RW|g" "$1" > "$2"
  ! grep -q '@[A-Z_]*@' "$2" || die "Unfilled placeholder in $2"
  chmod 0644 "$2"
}
render "$PREFIX/deploy/templates/codecome-web.service.in" "$UNIT_DIR/codecome-web.service"
render "$PREFIX/deploy/templates/codecome-worker.service.in" "$UNIT_DIR/codecome-worker.service"
# The mock model (loopback only, no cost): lets a first run be tried with no GPU and no API key.
render "$PREFIX/deploy/templates/codecome-mock.service.in" "$UNIT_DIR/codecome-mock.service"
systemctl daemon-reload
systemctl enable --now codecome-mock codecome-worker codecome-web >/dev/null
# "enable --now" leaves a service that was never stopped running its old code.
if [ "$UPGRADE" = 1 ]; then systemctl restart codecome-mock; fi

# What earlier runs created is kept, so uninstall can undo all of it. Plain bash: values contain '|'.
merged() {  # merged KEY current-items... -> previous + current, unique, space separated
  local k=$1 prev=""; shift
  [ -f "$MANIFEST" ] && prev=$(grep -m1 "^$k=" "$MANIFEST" | cut -d= -f2-)
  printf '%s\n' $prev "$@" | sed '/^$/d' | sort -u | tr '\n' ' ' | sed 's/ $//'
}
{ echo "# CodeCome Web installation manifest: written by install.sh, read by install.sh (upgrade) and uninstall.sh"
  echo "VERSION=$(sed -n 's/^version = "\(.*\)"/\1/p' "$SRC/pyproject.toml")"
  echo "INSTALLED_AT=$(date -Is)"
  for k in CODECOME PREFIX DATA ARCHIVES WEB_USER WORKER_USER GROUP IP NAMES HOST PORT ADMINS TLS_DIR WORKER_HOME; do echo "$k=${!k}"; done
  echo "CREATED_USERS=$(merged CREATED_USERS "${CREATED_USERS[@]}")"
  echo "CREATED_GROUPS=$(merged CREATED_GROUPS "${CREATED_GROUPS[@]}")"
  echo "ADDED_TO_GROUPS=$(merged ADDED_TO_GROUPS "${ADDED_TO_GROUPS[@]}")"
  echo "ACLS=$(merged ACLS "${ACLS[@]}")"
  echo "INSTALLED_PKGS=$(merged INSTALLED_PKGS "${INSTALLED_PKGS[@]}")"
  echo "OPENCODE_LINK=${OPENCODE_LINK:-$(grep -m1 '^OPENCODE_LINK=' "$MANIFEST" 2>/dev/null | cut -d= -f2-)}"
} > "$MANIFEST.new"
mv "$MANIFEST.new" "$MANIFEST"; chmod 0644 "$MANIFEST"

# ---------------------------------------------------------------- 9. check
step "9/9 Checking that everything works"
URL="https://$FIRST_IP:$PORT/"
# opencode's first-time setup may still be running in the background: not waited for here.
CHECK_FAILED=0
"$PREFIX/deploy/check.sh" --no-wait || CHECK_FAILED=1

say ""
say "CodeCome Web:  $URL"
for a in ${IP#"$FIRST_IP"}; do say "               https://$a:$PORT/"; done
for n in $NAMES; do say "               https://$n:$PORT/"; done
say ""
say "If you (or your team) bookmarked an old http://...:$PORT/ link from before HTTPS was added,"
say "it will not load any more - update it to https://...:$PORT/ instead."
say ""
say "LEFT FOR YOU TO DO"
say "Trust the local CA once in each browser: open ${URL}ca.crt and install it as a trusted ROOT"
say "  (Windows: 'Place all certificates in the following store' -> 'Trusted Root Certification Authorities';"
say "   Firefox: Settings -> Certificates -> Authorities -> Import). Check the fingerprint:"
say "  SHA-256 $(openssl x509 -in "$TLS_DIR/ca.crt" -noout -fingerprint -sha256 | cut -d= -f2)"
say "  SHA-1   $(openssl x509 -in "$TLS_DIR/ca.crt" -noout -fingerprint -sha1 | cut -d= -f2)"
say ""
say "To audit with a real model, add an API key or a local model: set them in the web (Settings -> Providers); they are write-only and need no restart."
say "More web users, and two-step sign-in: in the web (Settings -> Users / My account)."
say "From the console (rescue): sudo -u $WEB_USER env CODECOME_USERS=$USERS_FILE $PREFIX/.venv/bin/python $PREFIX/tools/adduser.py NAME"
say "Uninstall: sudo $PREFIX/uninstall.sh   (keeps configuration, data, archives and users unless --purge)"
say "Check this installation again at any time: sudo $PREFIX/deploy/check.sh"
[ "$CHECK_FAILED" = 0 ] || die "Installed, but the check above found problems: fix them before the first audit."
