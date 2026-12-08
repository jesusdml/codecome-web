#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
#
# Normalizes the one CodeCome-owned file permission codecome-web depends on (seen for real,
# 2026-11-30): codecome.yml MUST be writable by the worker. Naming a new audit on upload
# (app/project_cfg.py set_name()) rewrites the EXISTING file in place on purpose (so its
# owner/group/mode survive), which only works if that original file - owned by whoever manages
# CodeCome, not by codecome-web - already allows it.
#
# One specific file, not a blanket "make everything writable": safe to re-run any time, e.g. after
# CodeCome itself is upgraded by hand (git pull, a fresh checkout).
#
# Usage: tools/fix-codecome-perms.sh [CODECOME_ROOT] [WORKER_USER]
#   CODECOME_ROOT defaults to the CODECOME= line of an existing codecome-web install manifest
#   ($PREFIX/.install-manifest, PREFIX defaulting to /opt/codecome-web).
#   WORKER_USER likewise defaults to that manifest's WORKER_USER= line.
set -euo pipefail

PREFIX=${PREFIX:-/opt/codecome-web}
MANIFEST="$PREFIX/.install-manifest"
manifest_get() { [ -f "$MANIFEST" ] && grep -m1 "^$1=" "$MANIFEST" | cut -d= -f2- || true; }

CODECOME=${1:-$(manifest_get CODECOME)}
WORKER_USER=${2:-$(manifest_get WORKER_USER)}
[ -n "$CODECOME" ] || { echo "CodeCome path not given and not found in $MANIFEST" >&2; exit 1; }
[ -d "$CODECOME" ] || { echo "$CODECOME is not a directory" >&2; exit 1; }

changed=0

# Mode-bits-only check (no getfacl dependency): true if WORKER_USER's own write path - owner,
# group membership, or other - already has the write bit, ignoring any extra ACL that might also
# grant it (a false "no" there just means we try to fix something that already works - harmless).
can_write() {
  local f=$1 u=$2 mode owner group
  mode=$(stat -c '%a' "$f"); owner=$(stat -c '%U' "$f"); group=$(stat -c '%G' "$f")
  if [ "$owner" = "$u" ] && [ $(( 8#$mode & 8#200 )) -ne 0 ]; then return 0; fi
  if [ $(( 8#$mode & 8#020 )) -ne 0 ] && id -nG "$u" 2>/dev/null | tr ' ' '\n' | grep -qx "$group"; then return 0; fi
  [ $(( 8#$mode & 8#002 )) -ne 0 ]
}

if [ -n "$WORKER_USER" ]; then
  cfg="$CODECOME/codecome.yml"
  if [ -f "$cfg" ] && ! can_write "$cfg" "$WORKER_USER"; then
    group=$(stat -c '%G' "$cfg")
    if id -nG "$WORKER_USER" 2>/dev/null | tr ' ' '\n' | grep -qx "$group"; then
      chmod g+w "$cfg"
      echo "fixed: added group-write to $cfg (group $group already includes $WORKER_USER)"
      changed=1
    elif command -v setfacl >/dev/null 2>&1; then
      setfacl -m "u:$WORKER_USER:rw" "$cfg"
      echo "fixed: granted $WORKER_USER an rw ACL on $cfg"
      changed=1
    else
      echo "!! $WORKER_USER cannot write $cfg, and no safe automatic fix applies here" >&2
      echo "   ($WORKER_USER is not in group $group, and setfacl is not installed)." >&2
      echo "   Fix by hand: chgrp <a group $WORKER_USER belongs to> $cfg && chmod g+w $cfg" >&2
      echo "   or: sudo apt install acl && setfacl -m u:$WORKER_USER:rw $cfg" >&2
    fi
  fi
else
  echo "(no WORKER_USER given or found - skipping the codecome.yml check)"
fi

if [ "$changed" = 1 ]; then echo "Done."; else echo "Nothing to fix - permissions already correct."; fi
