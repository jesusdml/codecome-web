#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
# Installs or upgrades CodeCome Web from its latest release:
#   curl -fsSL https://raw.githubusercontent.com/jesusdml/codecome-web/main/get.sh | sudo bash
# Options after "--tag vX.Y.Z" (that release instead of the latest) go to install.sh:
#   curl -fsSL .../get.sh | sudo bash -s -- --yes --admin NAME --admin-password-file FILE
# Everything is inside main(), called on the last line: a download cut short runs nothing.

main() {
  set -euo pipefail
  local repo=jesusdml/codecome-web tag="" tmp
  die() { printf 'xx %s\n' "$*" >&2; exit 1; }
  if [ "${1-}" = --tag ]; then tag=${2-}; [ -n "$tag" ] || die "--tag needs a release, e.g. v1.2.3"; shift 2; fi
  [ "$(id -u)" = 0 ] || die "Run it as root: curl ... | sudo bash"
  command -v curl >/dev/null && command -v tar >/dev/null || die "curl and tar are needed."
  if [ -z "$tag" ]; then
    tag=$(curl -fsSL --proto '=https' "https://api.github.com/repos/$repo/releases/latest" \
      | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -n 1) || die "Could not ask GitHub for the latest release."
  fi
  [[ "$tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Not a release name: '${tag}'"

  tmp=$(mktemp -d)
  # shellcheck disable=SC2064
  trap "rm -rf '$tmp'" EXIT
  chmod 755 "$tmp"; mkdir -m 755 "$tmp/src"
  printf '== Downloading CodeCome Web %s\n' "$tag"
  curl -fsSL --proto '=https' -o "$tmp/src.tar.gz" "https://github.com/$repo/archive/refs/tags/$tag.tar.gz" \
    || die "Could not download $tag."
  tar -xzf "$tmp/src.tar.gz" -C "$tmp/src" --strip-components=1 --no-same-owner
  [ -f "$tmp/src/install.sh" ] || die "The download has no install.sh."

  # Piped into bash, standard input is this script: give the installer the keyboard back.
  if { : </dev/tty; } 2>/dev/null; then bash "$tmp/src/install.sh" "$@" </dev/tty
  else bash "$tmp/src/install.sh" "$@" </dev/null; fi
}

main "$@"
