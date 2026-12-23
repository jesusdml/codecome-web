# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""How install.sh asks apt which version a package would be."""
import re
import subprocess
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parent.parent / "install.sh"
FAKE = """#!/bin/sh
if [ "$LC_ALL" = C ]; then printf '%s:\\n  Installed: (none)\\n  Candidate: %s\\n' "$2" "$VERSION"
else printf '%s:\\n  Instalados: (ninguno)\\n  Candidato: %s\\n' "$2" "$VERSION"; fi
"""


@pytest.mark.parametrize("version,read", [("2.26.1-4", "2.26.1-4"), ("5:28.1-1~ubuntu", "28.1-1~ubuntu"), ("(none)", "(none)")])
def test_a_translated_apt_is_still_understood(tmp_path, version, read):
    function = re.search(r"^apt_candidate\(\).*$", INSTALL.read_text(), re.MULTILINE).group(0)
    fake = tmp_path / "apt-cache"
    fake.write_text(FAKE)
    fake.chmod(0o755)
    out = subprocess.run(["bash", "-c", f"{function}\napt_candidate docker-compose"], capture_output=True, text=True,
                         env={"PATH": f"{tmp_path}:/usr/bin:/bin", "LANG": "es_ES.UTF-8", "VERSION": version})
    assert out.stdout.strip() == read
