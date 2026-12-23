# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
import json
import os

import pytest

os.environ.setdefault("CODECOME_KEY_WAIT", "0")  # unit tests run no worker: nothing to wait for

from app import main
from app.gates import GateResult


ALL_MOCK = {k: "mock/mockmodel" for k in "123456"}  # a profile is only usable with a model per phase


def complete_profiles(tmp_path):
    """A one-profile installation with every phase assigned, for tests about something else."""
    from app.profiles import Profiles
    from app.providers import Providers
    path = tmp_path / "complete-profiles.json"
    path.write_text(json.dumps({"default": "default", "profiles": {"default": {"phase_models": ALL_MOCK}}}))
    return Profiles(path, providers=Providers(tmp_path / "complete-providers.json"))


class PassingGates:
    """Default for API tests: the fixture workspaces have no tools/gate-check.py."""

    def check(self, key, finding=None, max_age=None):
        return GateResult(True)


@pytest.fixture(autouse=True)
def _own_opencode_data(monkeypatch, tmp_path):
    """Archive and reset delete opencode's history of the checkout: never from the real account."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg-data"))


@pytest.fixture(autouse=True)
def _no_real_docker(monkeypatch):
    """Archive, reset and upload remove sandbox containers and images: never the real ones."""
    from app import purge
    monkeypatch.setattr(purge, "_run_docker", lambda args, **kw: "")


@pytest.fixture(autouse=True)
def _passing_gates(monkeypatch):
    monkeypatch.setattr(main, "gates", PassingGates())


@pytest.fixture(autouse=True)
def _no_real_opencode_credentials(tmp_path_factory, monkeypatch):
    """The worker reads opencode's auth.json (R8): a test must never see the one of whoever runs it."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path_factory.mktemp("xdg")))


@pytest.fixture(autouse=True)
def _code_present(request, monkeypatch):
    """Most tests build bare workspaces without src/: pretend the code is there, except in the
    tests that check the empty-src rule itself (marked `real_src`)."""
    if "real_src" not in request.keywords:
        from app import gates
        monkeypatch.setattr(gates, "src_has_code", lambda root: True)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_src: use the real empty-src/ launch rule")
