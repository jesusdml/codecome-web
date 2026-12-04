#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
# Records the promotional spot from invented demo data (see tools/video/spot.py). Usage:
#   tools/video/make-spot.sh [--out FILE] [--scenes FILE] [--keep]
# SPOT_HOME holds a Python venv with Playwright (venv/) and its browsers (browsers/); CODECOME_TOOLS
# (optional) is CodeCome's tools/ dir, so the readiness gates shown are the real ones.
set -euo pipefail
cd "$(dirname "$0")/../.."
SPOT_HOME="${SPOT_HOME:-$HOME/.local/share/codecome-video}"
export PLAYWRIGHT_BROWSERS_PATH="${PLAYWRIGHT_BROWSERS_PATH:-$SPOT_HOME/browsers}"
if [[ -z "${CODECOME_TOOLS:-}" && -d "$SPOT_HOME/codecome-tools" ]]; then
  export CODECOME_TOOLS="$SPOT_HOME/codecome-tools"
fi
exec "${SPOT_PYTHON:-$SPOT_HOME/venv/bin/python}" tools/video/spot.py "$@"
