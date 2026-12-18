# SPDX-License-Identifier: GPL-3.0-or-later OR AGPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 @jesusdml
"""Model discovery for a Provider's own endpoint (docs/TODO.md "Model auto-discovery").

Runs in the WORKER, never the web process: it means an outbound HTTP call to an admin-chosen URL
(never arbitrary - only a Provider's own `base_url`, or Anthropic's fixed API), same trust
boundary as every other maintenance action. Returns raw candidate ids for the admin to review -
never writes anything into app/providers.py itself; set_model() still does that, one pick at a
time, same as a hand-typed model today.

Anthropic's GET /v1/models verified against its own docs (platform.claude.com/docs/en/api/models),
not guessed: Authorization: Bearer <key> (the page's only documented auth for this endpoint - not
x-api-key), optional "anthropic-version" header, response {"data": [...], "has_more": bool, ...}
with each item carrying "id" and "display_name".

A "local"/OpenAI-compatible provider is queried the same OpenAI-compatible way every such endpoint
(including Ollama's own compat layer) exposes: GET {base_url}/models -> {"data": [{"id": ...}, ...]}.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

TIMEOUT_S = 10
MAX_BODY = 2 * 1024 * 1024
ANTHROPIC_VERSION = "2023-06-01"
ANTHROPIC_MODELS_URL = "https://api.anthropic.com/v1/models?limit=1000"


class DiscoveryError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail  # HTTP status + the endpoint's own message, for the job log (never the key)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib repeats the request's headers, the API key among them, to wherever a redirect points."""

    def redirect_request(self, *args, **kwargs):
        return None  # the 3xx comes out as the HTTP error it is


_open = urllib.request.build_opener(_NoRedirect).open


def _get_json(url: str, headers: dict) -> dict:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _open(req, timeout=TIMEOUT_S) as r:
            body = r.read(MAX_BODY + 1)
    except urllib.error.HTTPError as e:
        code = "discover_unauthorized" if e.code in (401, 403) else "discover_http_error"
        try:
            snippet = e.read(500).decode("utf-8", "replace")
        except Exception:
            snippet = ""
        raise DiscoveryError(code, f"HTTP {e.code} {snippet}".strip())
    except (urllib.error.URLError, TimeoutError, OSError):
        raise DiscoveryError("discover_unreachable")
    if len(body) > MAX_BODY:
        raise DiscoveryError("discover_response_too_large")
    try:
        data = json.loads(body)
    except ValueError:
        raise DiscoveryError("discover_bad_response")
    if not isinstance(data, dict):
        raise DiscoveryError("discover_bad_response")
    return data


def _items(data: dict) -> list[dict]:
    items = data.get("data")
    if not isinstance(items, list):
        raise DiscoveryError("discover_bad_response")
    return [m for m in items if isinstance(m, dict) and isinstance(m.get("id"), str)]


def list_local_models(base_url: str, api_key: str | None = None) -> list[dict]:
    """OpenAI-compatible GET {base_url}/models."""
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    data = _get_json(base_url.rstrip("/") + "/models", headers)
    return [{"id": m["id"], "label": m["id"]} for m in _items(data)]


def list_anthropic_models(api_key: str) -> list[dict]:
    # A plain API key goes in x-api-key and the API wants anthropic-version on every call; the
    # docs' own example also sends Authorization: Bearer, so both are sent.
    headers = {"Accept": "application/json", "x-api-key": api_key, "Authorization": f"Bearer {api_key}",
               "anthropic-version": ANTHROPIC_VERSION}
    data = _get_json(ANTHROPIC_MODELS_URL, headers)
    return [{"id": m["id"], "label": m.get("display_name") or m["id"]} for m in _items(data)]
