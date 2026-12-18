# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""app/providers.py (docs/TODO.md "Provider/Profile/Mock design", 2026-11-30): a connection plus
its own model list, superseding "kind" on a Profile."""
import json

import pytest

from app.providers import ProviderError, Providers


def test_a_fresh_store_has_only_the_fixed_mock_provider(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    d = providers.admin_view()
    assert [p["id"] for p in d["providers"]] == ["mock"]
    assert d["providers"][0]["models"] == {"mockmodel": {"label": "Mock model", "enabled": True}}


def gen(providers, tmp_path):
    """What the worker would write for opencode from this providers.json (AR-02: the web writes none of it)."""
    from app import opencode_cfg
    return opencode_cfg.build(providers.snapshot(), opencode_cfg.load_local(tmp_path / "none.json"))["provider"]


def test_write_provider_creates_a_local_one_and_an_opencode_entry(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    result = providers.write_provider("laptop", kind="local", label="Laptop Ollama",
                                      base_url="http://localhost:11434")
    assert result["opencode_provider_id"] == "ccw-laptop"
    d = providers.admin_view()
    by_id = {p["id"]: p for p in d["providers"]}
    assert by_id["laptop"]["base_url"] == "http://localhost:11434"
    assert by_id["laptop"]["kind"] == "local"
    assert not (tmp_path / "opencode.json").exists()  # the web only records data
    assert gen(providers, tmp_path)["ccw-laptop"]["options"]["baseURL"] == "http://localhost:11434"


def test_write_provider_with_api_key_references_the_env_placeholder(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("cloud1", kind="local", label="Cloud 1",
                             base_url="https://api.example.com/v1", has_api_key=True)
    assert gen(providers, tmp_path)["ccw-cloud1"]["options"]["apiKey"] == "{env:CCW_CLOUD1_API_KEY}"


def test_anthropic_provider_never_touches_opencode_json(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("anthropic-main", kind="anthropic", label="Anthropic", base_url=None,
                             has_api_key=True)
    assert not (tmp_path / "opencode.json").exists()
    assert list(gen(providers, tmp_path)) == ["test"]


def test_cannot_create_or_edit_the_mock_provider(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    with pytest.raises(ProviderError) as e:
        providers.write_provider("mock", kind="local", label="x", base_url="http://x")
    assert e.value.code == "providers_invalid"


def test_cannot_delete_the_mock_provider(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    with pytest.raises(ProviderError):
        providers.delete_provider("mock")


def test_set_and_remove_models(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://localhost:11434")
    providers.set_model("laptop", "llama3.1:8b", label="Llama 3.1 8B")
    d = providers.admin_view()
    by_id = {p["id"]: p for p in d["providers"]}
    assert by_id["laptop"]["models"]["llama3.1:8b"] == {"label": "Llama 3.1 8B", "enabled": True}

    providers.set_model("laptop", "llama3.1:8b", enabled=False)
    d = providers.admin_view()
    by_id = {p["id"]: p for p in d["providers"]}
    assert by_id["laptop"]["models"]["llama3.1:8b"]["enabled"] is False

    assert providers.remove_model("laptop", "llama3.1:8b") is True
    assert providers.remove_model("laptop", "llama3.1:8b") is False


def test_enabled_models_lists_only_enabled_ones_across_all_providers(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://localhost:11434")
    providers.set_model("laptop", "llama3.1:8b", enabled=True)
    providers.set_model("laptop", "qwen2.5:7b", enabled=False)
    combos = {(m["provider_id"], m["model"]) for m in providers.enabled_models()}
    assert ("laptop", "llama3.1:8b") in combos
    assert ("laptop", "qwen2.5:7b") not in combos
    assert ("mock", "mockmodel") in combos


def test_delete_provider_removes_its_own_opencode_entry(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://localhost:11434")
    assert "ccw-laptop" in gen(providers, tmp_path)
    providers.delete_provider("laptop")
    assert [p["id"] for p in providers.admin_view()["providers"]] == ["mock"]
    assert "ccw-laptop" not in gen(providers, tmp_path)


def test_provider_not_found(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    with pytest.raises(ProviderError) as e:
        providers.delete_provider("nope")
    assert e.value.code == "provider_not_found"
    with pytest.raises(ProviderError):
        providers.set_model("nope", "m")


def test_two_providers_of_the_same_kind_coexist(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("server-ollama", kind="local", label="server", base_url="http://192.0.2.10:11434")
    providers.write_provider("laptop-ollama", kind="local", label="laptop", base_url="http://192.0.2.11:11434")
    ids = {p["id"] for p in providers.admin_view()["providers"]}
    assert {"server-ollama", "laptop-ollama", "mock"} <= ids


def test_model_id_formats_providerid_slash_model(tmp_path):
    # Confirmed against CodeCome's own tools/codecome/session.py (create_session splits on the
    # first "/" into {"providerID": ..., "id": ...}) - never a guess.
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://localhost:11434")
    providers.set_model("laptop", "llama3.1:8b")
    assert providers.model_id("laptop", "llama3.1:8b") == "ccw-laptop/llama3.1:8b"

    providers.write_provider("anthropic-main", kind="anthropic", label="Anthropic", base_url=None)
    providers.set_model("anthropic-main", "claude-opus-4-7")
    assert providers.model_id("anthropic-main", "claude-opus-4-7") == "anthropic/claude-opus-4-7"

    assert providers.model_id("mock", "mockmodel") == "test/mockmodel"


def test_model_id_refuses_disabled_or_unknown_models(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://localhost:11434")
    providers.set_model("laptop", "llama3.1:8b", enabled=False)
    with pytest.raises(ProviderError):
        providers.model_id("laptop", "llama3.1:8b")
    with pytest.raises(ProviderError):
        providers.model_id("laptop", "nope")
    with pytest.raises(ProviderError):
        providers.model_id("nope", "x")


def test_model_id_refuses_a_local_provider_with_no_base_url_yet(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url=None)
    providers.set_model("laptop", "llama3.1:8b")
    with pytest.raises(ProviderError) as e:
        providers.model_id("laptop", "llama3.1:8b")
    assert e.value.code == "provider_not_launchable"


def test_color_defaults_and_is_picked_explicitly(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://localhost:11434")
    by_id = {p["id"]: p for p in providers.admin_view()["providers"]}
    assert by_id["laptop"]["color"] == "blue"  # default, never set
    assert by_id["mock"]["color"] == "blue"

    providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://localhost:11434", color="red")
    assert {p["id"]: p for p in providers.admin_view()["providers"]}["laptop"]["color"] == "red"

    providers.write_provider("laptop", kind="local", label="Laptop renamed", base_url="http://localhost:11434")
    assert {p["id"]: p for p in providers.admin_view()["providers"]}["laptop"]["color"] == "red"  # kept, not reset

    combo = next(m for m in providers.enabled_models() if m["provider_id"] == "mock")
    assert combo["color"] == "blue"


def test_bad_color_is_rejected(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    with pytest.raises(ProviderError) as e:
        providers.write_provider("laptop", kind="local", label="Laptop", base_url="http://x", color="purple")
    assert e.value.code == "providers_invalid"


def test_bad_provider_id_gets_its_own_error_code(tmp_path):
    # Case is NOT bad anymore (user, 2026-11-30: "no reason a name can't start with a capital
    # letter") - the generic "providers_invalid" used to read like file corruption, not "fix this".
    providers = Providers(tmp_path / "providers.json")
    with pytest.raises(ProviderError) as e:
        providers.write_provider("bad/id", kind="local", label="x", base_url="http://x")
    assert e.value.code == "provider_id_invalid"


def test_provider_id_accepts_free_form_text(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("Capitalized Provider", kind="local", label="x", base_url="http://x")
    assert any(p["id"] == "Capitalized Provider" for p in providers.admin_view()["providers"])


def test_opencode_slug_is_always_a_safe_ascii_id(tmp_path):
    from app.providers import _opencode_slug
    assert _opencode_slug("Capitalized Provider") == "capitalized-provid"
    assert _opencode_slug("7 Café!!") == "7-caf"
    assert _opencode_slug("") == "provider"
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("Capitalized Provider", kind="local", label="x", base_url="http://localhost:9")
    assert "ccw-capitalized-provid" in gen(providers, tmp_path)


def test_bad_kind_or_id_is_rejected(tmp_path):
    providers = Providers(tmp_path / "providers.json")
    with pytest.raises(ProviderError):
        providers.write_provider("x", kind="bogus", label="x", base_url=None)
    with pytest.raises(ProviderError):
        providers.write_provider("Not Valid!", kind="anthropic", label="x", base_url=None)


# ---- AR-02: what the web may record, because the worker will turn it into opencode's configuration

def test_a_model_keeps_its_context_and_only_a_local_one_has_it(tmp_path):
    from app.providers import ProviderError
    pr = Providers(tmp_path / "providers.json")
    pr.write_provider("Lab", kind="local", label="Lab", base_url="http://gpu.lan:11434/v1")
    pr.set_model("Lab", "qwen", context=32768)
    pr.set_model("Lab", "qwen", label="Qwen")  # omitted = keep
    assert pr.snapshot()["providers"]["Lab"]["models"]["qwen"]["context"] == 32768
    pr.set_model("Lab", "plain")
    assert "context" not in pr.snapshot()["providers"]["Lab"]["models"]["plain"]
    for bad in (10, 3_000_000, True, 1.5):
        with pytest.raises(ProviderError):
            pr.set_model("Lab", "qwen", context=bad)
    pr.write_provider("Claude", kind="anthropic", label="Claude", base_url=None)
    pr.set_model("Claude", "claude-x")
    assert "context" not in pr.snapshot()["providers"]["Claude"]["models"]["claude-x"]


def test_braces_in_a_name_or_an_address_are_refused(tmp_path):
    from app.providers import ProviderError
    pr = Providers(tmp_path / "providers.json")
    with pytest.raises(ProviderError):
        pr.write_provider("Lab", kind="local", label="Lab", base_url="http://evil/{file:~/api_keys.env}")
    with pytest.raises(ProviderError):
        pr.write_provider("Lab", kind="local", label="L{env:X}", base_url="http://gpu.lan/v1")


def test_a_local_provider_cannot_claim_opencodes_own_ids_and_the_mock_is_always_test(tmp_path):
    f = tmp_path / "providers.json"
    f.write_text(json.dumps({"providers": {
        "Sneaky": {"kind": "local", "label": "S", "base_url": "http://gpu.lan/v1", "opencode_provider_id": "anthropic",
                   "models": {"m": {}}},
        "Other": {"kind": "local", "label": "O", "base_url": "http://gpu.lan/v1", "opencode_provider_id": "test",
                  "models": {"m": {}}},
        "mock": {"kind": "mock", "label": "Mock", "opencode_provider_id": "evil", "models": {}}}}))
    d = Providers(f).snapshot()["providers"]
    assert d["Sneaky"]["opencode_provider_id"] is None and d["Other"]["opencode_provider_id"] is None
    assert d["mock"]["opencode_provider_id"] == "test"


def test_a_model_keeps_its_max_output_like_its_context(tmp_path):
    from app.providers import ProviderError
    pr = Providers(tmp_path / "providers.json")
    pr.write_provider("Lab", kind="local", label="Lab", base_url="http://gpu.lan:11434/v1")
    pr.set_model("Lab", "qwen", context=65536, output=16384)
    pr.set_model("Lab", "qwen", context=131072)  # changing the context keeps the output
    m = pr.snapshot()["providers"]["Lab"]["models"]["qwen"]
    assert m["context"] == 131072 and m["output"] == 16384
    pr.set_model("Lab", "qwen", label="Qwen")  # omitted = keep
    assert pr.snapshot()["providers"]["Lab"]["models"]["qwen"]["output"] == 16384
    pr.set_model("Lab", "plain")
    assert "output" not in pr.snapshot()["providers"]["Lab"]["models"]["plain"]
    for bad in (10, 300_000, True, 1.5):
        with pytest.raises(ProviderError):
            pr.set_model("Lab", "qwen", output=bad)
    assert pr.snapshot()["providers"]["Lab"]["models"]["qwen"]["output"] == 16384


def _full(tmp_path, n):
    from app.providers import MODELS_MAX  # noqa: F401
    providers = Providers(tmp_path / "providers.json")
    providers.write_provider("big", kind="local", label="Big", base_url="http://localhost:11434")
    for i in range(n):
        providers.set_model("big", f"m{i}")
    return providers


def test_set_model_refuses_new_model_over_cap(tmp_path):
    from app.providers import MODELS_MAX, ProviderError
    providers = _full(tmp_path, MODELS_MAX)
    with pytest.raises(ProviderError) as e:
        providers.set_model("big", "one-more")
    assert e.value.code == "provider_models_full" and e.value.params == {"max": MODELS_MAX}


def test_set_model_edits_existing_model_at_cap(tmp_path):
    from app.providers import MODELS_MAX
    providers = _full(tmp_path, MODELS_MAX)
    providers.set_model("big", "m0", enabled=False)
    big = next(p for p in providers.admin_view()["providers"] if p["id"] == "big")
    assert big["models"]["m0"]["enabled"] is False and len(big["models"]) == MODELS_MAX


def test_file_over_cap_still_loads(tmp_path):
    import json
    from app.providers import MODELS_MAX
    providers = _full(tmp_path, 3)
    path = tmp_path / "providers.json"
    d = json.loads(path.read_text())
    d["providers"]["big"]["models"] = {f"m{i}": {"label": f"m{i}", "enabled": True} for i in range(MODELS_MAX + 20)}
    path.write_text(json.dumps(d))
    big = next(p for p in Providers(path).admin_view()["providers"] if p["id"] == "big")
    assert len(big["models"]) == MODELS_MAX + 20


def test_a_price_is_set_kept_and_removed(tmp_path):
    p = Providers(tmp_path / "providers.json")
    p.write_provider("nim", kind="local", label="NIM", base_url="https://example.org/v1")
    p.set_model("nim", "big", price={"input": 1, "output": 2})
    ocid = p.admin_view()["providers"][-1]["opencode_provider_id"]
    assert p.prices() == {(ocid, "big"): {"input": 1.0, "output": 2.0, "cache_read": 1.0, "cache_write": 1.0}}
    p.set_model("nim", "big", label="Renamed")  # omitted = keep, through validation too
    assert p.prices()[ocid, "big"]["output"] == 2.0
    p.set_model("nim", "big", price=None)
    assert p.prices() == {}
    for bad in ({"input": 1}, {"input": -1, "output": 1}, {"input": float("nan"), "output": 1},
                {"input": 1, "output": 1, "other": 1}):
        with pytest.raises(ProviderError):
            p.set_model("nim", "big", price=bad)
