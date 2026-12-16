"""Polymarket Data API v2 reads for `data positions` / `data value`.

The pinned SDK (0.1.0b9) still calls the v1 paths (`/positions`, `/value`), which Polymarket
retired ("Data API v1 has been retired"). The SDK moved to v2 in 0.10.0, but upgrading it
touches enrollment and approvals, so these two reads call v2 directly and map each row back
to the field names the v1 SDK models produced. Callers (the ClawCreek Live page, skills,
dashboards) keep reading `size`, `cur_price`, `cash_pnl`, … unchanged.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal

from . import config

# (v1 output name, v2 field) in the v1 model's field order. `cash_pnl` was v1's
# currentValue − initialValue, which is v2's unrealized_pnl. The last two are v2-only:
# `status` tells OPEN from REDEEMABLE, `total_pnl` adds realized PnL.
_FIELDS = (
    ("condition_id", "condition_id"), ("wallet", "proxy_wallet"), ("token_id", "token_id"),
    ("size", "current_size"), ("avg_price", "avg_price"), ("initial_value", "entry_cost_usdc"),
    ("current_value", "current_value"), ("cash_pnl", "unrealized_pnl"),
    ("percent_pnl", "percent_pnl"), ("total_bought", "total_size"),
    ("realized_pnl", "realized_pnl"), ("percent_realized_pnl", "percent_realized_pnl"),
    ("cur_price", "current_price"), ("redeemable", "redeemable"), ("mergeable", "mergeable"),
    ("title", "title"), ("slug", "slug"), ("icon", "icon"), ("event_id", "event_id"),
    ("event_slug", "event_slug"), ("outcome", "outcome"), ("outcome_index", "outcome_index"),
    ("opposite_outcome", "opposite_outcome"), ("opposite_token_id", "opposite_token_id"),
    ("end_date", "end_date"), ("negative_risk", "negative_risk"),
    ("status", "status"), ("total_pnl", "total_pnl"),
)


def _get(path: str, params: dict) -> dict:
    base = config.resolve_environment().data_url.rstrip("/")
    url = f"{base}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "poly-cli/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as exc:
        raise ValueError(f"Data API {path} failed ({exc.code}): {_error_text(exc)}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ValueError(f"Data API {path} unreachable: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Data API {path} returned invalid JSON") from exc
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError(f"Data API {path} response is missing data")
    return payload


def _error_text(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", "replace")
        doc = json.loads(body)
        if isinstance(doc, dict) and doc.get("error"):
            return str(doc["error"])
        return body[:200]
    except Exception:  # noqa: BLE001 — the status code alone is still a usable error
        return exc.reason or "request failed"


def _text(value):
    """Amounts become strings via Decimal (never float), matching the rest of the CLI."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return str(Decimal(str(value)))
    return value


def to_v1_position(row: dict) -> dict:
    return {v1: row.get(v2) if v1 == "outcome_index" else _text(row.get(v2))
            for v1, v2 in _FIELDS}


def positions(user: str, limit: int) -> list[dict]:
    """Open and unclaimed positions, like v1 `/positions` (fully closed rows are dropped)."""
    payload = _get("/v2/positions", {"user": user, "limit": limit})
    rows = payload["data"]
    if not isinstance(rows, list):
        raise ValueError("Data API /v2/positions response is missing data")
    return [to_v1_position(r) for r in rows if isinstance(r, dict) and r.get("status") != "CLOSED"]


def value(user: str) -> list[dict]:
    """Portfolio value in the v1 shape: `[{user, value}]`."""
    data = _get("/v2/value", {"user": user})["data"]
    if not isinstance(data, dict):
        raise ValueError("Data API /v2/value response is missing data")
    return [{"user": data.get("proxy_wallet") or user, "value": _text(data.get("value"))}]
