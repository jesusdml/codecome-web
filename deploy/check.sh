#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
# Health check of an installation: services, web, CodeCome, mock model, opencode, Docker, CodeQL.
# install.sh runs it at the end; run it again any time something looks wrong:
#   sudo /opt/codecome-web/deploy/check.sh
# It changes nothing of yours. The opencode check starts it once as the worker (no model is called),
# which on a new machine also does its slow first-time setup. Exit code 1 if something essential fails.
set -uo pipefail

die() { printf 'xx %s\n' "$*" >&2; exit 2; }
NO_WAIT=""
case "${1-}" in "") ;; --no-wait) NO_WAIT=1 ;; *) die "Unknown option: $1" ;; esac
[ "$(id -u)" = 0 ] || die "Run as root: sudo $0"
PREFIX=$(cd "$(dirname "$0")/.." && pwd)
MANIFEST="$PREFIX/.install-manifest"
[ -r "$MANIFEST" ] || die "No installation found at $PREFIX (missing .install-manifest)."
declare -A M=()
while IFS='=' read -r k v; do [[ "$k" =~ ^[A-Z_]+$ ]] && M[$k]=$v; done < "$MANIFEST"  # read, never sourced
for k in CODECOME DATA WEB_USER WORKER_USER WORKER_HOME IP PORT TLS_DIR; do
  [ -n "${M[$k]-}" ] || die "The manifest has no $k: re-run install.sh."
done
MOCK_PORT=18080
SLOW_AFTER=30  # seconds: from here on, or at once in a virtual machine, say what may be going on
VM=""; if systemd-detect-virt --vm --quiet 2>/dev/null; then VM=1; fi

# ---------------------------------------------------------------- output
TTY=0; [ -t 1 ] && TTY=1
if [ "$(locale charmap 2>/dev/null)" = UTF-8 ]; then
  OK="✔" BAD="✖" WARN="!" FRAMES=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏) DOTS="…"
else
  OK="ok" BAD="xx" WARN="!" FRAMES=('|' '/' '-' '\') DOTS="..."
fi
if [ "$TTY" = 1 ] && [ -z "${NO_COLOR-}" ]; then G=$'\033[32m' R=$'\033[31m' Y=$'\033[33m' D=$'\033[2m' Z=$'\033[0m'
else G="" R="" Y="" D="" Z=""; fi

OUT=$(mktemp); PID=""; FAILED=0; WARNED=0
cleanup() { [ -z "$PID" ] || kill -TERM "$PID" 2>/dev/null; rm -f "$OUT"; }
trap cleanup EXIT
trap 'exit 130' INT TERM

# check "Label" function "what to look at if it fails" ["warning"] ["advice if it fails"]
# The function returns 0 (fine), 2 (works, with a caveat) or anything else (broken); what it prints
# is the detail, except lines starting with "@ ", which say which stage it is in. The warning and the
# advice are shown only where they matter: in a virtual machine, or once it has proved slow.
slow() { [ -n "$VM" ] || [ $((SECONDS - $1)) -ge "$SLOW_AFTER" ]; }

check() {
  local label=$1 fn=$2 hint=$3 warning=${4-} advice=${5-} rc=0 i=0 start=$SECONDS color mark first stage text said=0
  "$fn" > "$OUT" 2>&1 &
  PID=$!
  while kill -0 "$PID" 2>/dev/null; do
    stage=$(sed -n 's/^@ //p' "$OUT" | tail -n 1)
    text=${stage:-checking$DOTS}
    if [ -n "$warning" ] && [ "$stage" != "second start" ] && slow "$start"; then
      text="${stage:+$stage; }$warning"
      if [ "$TTY" = 0 ] && [ "$said" = 0 ]; then printf ' . %-14s %s\n' "$label" "$warning"; said=1; fi
    fi
    if [ "$TTY" = 1 ]; then
      printf '\r\033[K %s %-14s %s%s %d s%s' "${FRAMES[i % ${#FRAMES[@]}]}" "$label" "$D" "$text" $((SECONDS - start)) "$Z"
    fi
    i=$((i + 1)); sleep 0.15
  done
  [ "$TTY" = 0 ] || printf '\r\033[K'
  wait "$PID" || rc=$?
  PID=""
  case $rc in
    0) color=$G mark=$OK ;;
    2) color=$Y mark=$WARN; WARNED=$((WARNED + 1)) ;;
    *) color=$R mark=$BAD; FAILED=$((FAILED + 1)) ;;
  esac
  first=$(grep -v '^@ ' "$OUT" | head -n 1)
  printf ' %s%s%s %-14s %s\n' "$color" "$mark" "$Z" "$label" "$first"
  if [ "$rc" != 0 ]; then
    grep -v '^@ ' "$OUT" | tail -n +2 | sed 's/^/      /'
    if [ "$rc" != 2 ]; then
      printf '      -> %s\n' "$hint"
      if [ -n "$advice" ] && slow "$start"; then printf '      -> %s\n' "$advice"; fi
    fi
  fi
}

as() { runuser -u "$1" -- "${@:2}"; }

# ---------------------------------------------------------------- checks
check_services() {
  local s down=()
  for s in codecome-web codecome-worker codecome-mock; do
    [ "$(systemctl is-active "$s")" = active ] && systemctl is-enabled -q "$s" || down+=("$s")
  done
  [ ${#down[@]} = 0 ] || { echo "not running or not enabled at boot: ${down[*]}"; return 1; }
  echo "web, worker and mock running, started at boot"
}

answers() { [ "$(curl -s -m 5 -o /dev/null -w '%{http_code}' --noproxy '*' --cacert "${M[TLS_DIR]}/ca.crt" "https://$1:${M[PORT]}/")" = 200 ]; }

check_web() {
  # The addresses were saved at install time; the machine may have changed network since.
  local ip tries=20 here now present=() missing=() gone=""
  now=$(ip -4 -o addr show scope global 2>/dev/null \
    | awk '$2 !~ /^(docker|br-|veth|virbr|lxc|cni|flannel|tailscale)/ {sub(/\/.*/, "", $4); print $4}' | tr '\n' ' '); now=${now% }
  here=" $(ip -4 -o addr show 2>/dev/null | awk '{sub(/\/.*/, "", $4); print $4}' | tr '\n' ' ')"
  for ip in ${M[IP]}; do
    if [[ "$here" == *" $ip "* ]]; then present+=("$ip"); else missing+=("$ip"); fi
  done
  if [ ${#missing[@]} -gt 0 ]; then
    gone="saved at install but no longer on this machine: ${missing[*]} (it now has: ${now:-none})"
    [ -z "$now" ] || gone+="
to cover the new ones, in the source folder: sudo ./install.sh --ip \"$now\" --host 0.0.0.0"
  fi
  # None of them is here: try them once anyway (an address translated from outside is not on any interface).
  [ ${#present[@]} -gt 0 ] || { present=("${missing[@]}"); tries=1; }
  while [ "$tries" -gt 0 ]; do
    for ip in "${present[@]}"; do
      if answers "$ip"; then
        echo "answers at https://$ip:${M[PORT]}/"
        [ -z "$gone" ] || { echo "$gone"; return 2; }
        return 0
      fi
    done
    tries=$((tries - 1)); [ "$tries" = 0 ] || sleep 1
  done
  echo "does not answer at https://${present[0]}:${M[PORT]}/"
  [ -z "$gone" ] || echo "$gone"
  return 1
}

check_codecome() {
  local c=${M[CODECOME]} bad=()
  [ -f "$c/Makefile" ] || bad+=("$c/Makefile is missing")
  [ -x "$c/.venv/bin/python" ] || bad+=("no virtualenv: run 'make venv' in $c")
  as "${M[WORKER_USER]}" test -w "$c/itemdb" || bad+=("${M[WORKER_USER]} cannot write in $c/itemdb")
  as "${M[WEB_USER]}" test -r "$c/itemdb" || bad+=("${M[WEB_USER]} cannot read $c/itemdb")
  [ ! -e "$c/codecome.yml" ] || as "${M[WORKER_USER]}" test -w "$c/codecome.yml" || bad+=("${M[WORKER_USER]} cannot write codecome.yml")
  if [ ! -f "$c/tools/gate-check.py" ]; then bad+=("$c/tools/gate-check.py is missing")
  elif [ -n "$(find "$c/tools/gate-check.py" -perm /022)" ]; then bad+=("gate-check.py is group/world writable: the web will not run it"); fi
  [ ${#bad[@]} = 0 ] || { echo "problems in $c"; printf '%s\n' "${bad[@]}"; return 1; }
  echo "$c: permissions and setup in order"
}

check_mock() {
  for _ in $(seq 1 10); do
    curl -sf -m 3 --noproxy '*' "http://127.0.0.1:$MOCK_PORT/v1/models" >/dev/null && { echo "answers (test runs with no cost)"; return 0; }
    sleep 1
  done
  echo "does not answer on 127.0.0.1:$MOCK_PORT"; return 1
}

check_opencode() {  # ends in exec: a Ctrl+C here must reach opencode, not only this subshell
  command -v opencode >/dev/null || { echo "not installed: no phase can run without it"; return 1; }
  # --no-wait (the installer): the first-time setup it started goes on by itself.
  local n=20  # on a machine that already had opencode it takes seconds: worth waiting that little
  while [ -n "$NO_WAIT" ] && [ "$n" -gt 0 ] && systemctl is-active --quiet codecome-opencode-warmup; do sleep 1; n=$((n - 1)); done
  if [ -n "$NO_WAIT" ] && systemctl is-active --quiet codecome-opencode-warmup; then
    echo "still being set up in the background (a few minutes, only once)"
    echo "the first phase waits for it; to see how it ended: sudo $PREFIX/deploy/check.sh"
    return 2
  fi
  # The environment of the worker's jobs, not root's.
  exec runuser -u "${M[WORKER_USER]}" -- env -i HOME="${M[WORKER_HOME]}" USER="${M[WORKER_USER]}" LANG=C.UTF-8 TERM=dumb \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    OPENCODE_CONFIG="$PREFIX/config/opencode.json" OPENCODE_ENABLE_EXA=1 MOCKLLM_PORT="$MOCK_PORT" \
    "$PREFIX/.venv/bin/python" -I "$PREFIX/tools/opencode_warmup.py" "${M[CODECOME]}"
}

check_docker() {
  command -v docker >/dev/null || { echo "not installed: phases 4 and 5 need it for the sandbox"; return 2; }
  as "${M[WORKER_USER]}" timeout 60 docker info >/dev/null 2>&1 \
    || { echo "${M[WORKER_USER]} cannot use it: phases 4 and 5 need it"; return 2; }
  echo "usable by the worker"
}

check_codeql() {
  grep -q "codeql.py install" "${M[CODECOME]}/Makefile" 2>/dev/null || { echo "not used by this CodeCome"; return 0; }
  ls "${M[CODECOME]}"/.tools/codeql/*/current/codeql >/dev/null 2>&1 \
    || { echo "not downloaded (optional): cd ${M[CODECOME]} && sudo make venv"; return 2; }
  echo "downloaded"
}

check "Services" check_services "journalctl -u codecome-web -u codecome-worker -u codecome-mock -n 50"
check "CodeCome Web" check_web "journalctl -u codecome-web -n 50"
check "CodeCome" check_codecome "re-run install.sh and accept the permissions it offers"
check "Mock model" check_mock "journalctl -u codecome-mock -n 50"
check "opencode" check_opencode "fix what it says and run: sudo $PREFIX/deploy/check.sh" \
  "can take up to 10 min, busy CPU is normal" \
  "slow network or machine? Look at VPN or proxy${VM:+, and in a virtual machine use a bridged adapter, not NAT}"
check "Docker" check_docker ""
check "CodeQL" check_codeql ""

echo
if [ "$FAILED" -gt 0 ]; then
  printf '%s%d check(s) failed%s: audits will not work until that is fixed.\n' "$R" "$FAILED" "$Z"
  exit 1
fi
if [ "$WARNED" -gt 0 ]; then printf 'Ready, with %d warning(s) above.\n' "$WARNED"
else printf '%sEverything is ready.%s\n' "$G" "$Z"; fi
