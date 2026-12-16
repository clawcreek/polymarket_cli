import io
import json
import urllib.error
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from poly.cli import app
from poly import context, data_api
from poly.groups import data as data_mod

runner = CliRunner()

WALLET = "0x095f52458db043120f8DBC5cA9704BE48Ccae8Cf"

# A /v2/positions row as the Data API returns it (snake_case, numbers as JSON numbers).
V2_ROW = {
    "proxy_wallet": WALLET, "token_id": "123", "condition_id": "0x" + "ab" * 32,
    "current_size": 30, "avg_price": 0.55, "entry_cost_usdc": 16.5, "entry_fees_usdc": 0.1,
    "total_cost_usdc": 16.6, "current_price": 0.67, "current_value": 20.1, "total_size": 30,
    "realized_pnl": 0, "unrealized_pnl": 3.6, "total_pnl": 3.6, "percent_pnl": 21.81,
    "percent_realized_pnl": 0, "status": "OPEN", "redeemable": False, "mergeable": False,
    "negative_risk": False, "archived": False, "verified": True, "title": "Will Brazil win?",
    "outcome": "Yes", "outcome_index": 0, "opposite_outcome": "No", "opposite_token_id": "456",
}


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _serve(monkeypatch, payload, seen=None):
    def fake_urlopen(req, timeout):
        if seen is not None:
            seen.append(req.full_url)
        return FakeResp(json.dumps(payload).encode())
    monkeypatch.setattr(data_api.urllib.request, "urlopen", fake_urlopen)


def test_positions_reads_v2_and_keeps_v1_field_names(monkeypatch):
    seen = []
    closed = dict(V2_ROW, status="CLOSED", current_size=0, title="Sold out")
    _serve(monkeypatch, {"data": [V2_ROW, closed],
                         "pagination": {"has_more": False, "next_cursor": None}}, seen)
    result = runner.invoke(app, ["-o", "json", "data", "positions", WALLET, "--limit", "50"])
    assert result.exit_code == 0, result.output
    assert "/v2/positions?" in seen[0] and "limit=50" in seen[0] and f"user={WALLET}" in seen[0]
    rows = json.loads(result.output)
    assert [r["title"] for r in rows] == ["Will Brazil win?"]   # CLOSED rows dropped, like v1
    row = rows[0]
    assert row["size"] == "30" and row["cur_price"] == "0.67" and row["avg_price"] == "0.55"
    assert row["current_value"] == "20.1" and row["cash_pnl"] == "3.6"
    assert row["percent_pnl"] == "21.81" and row["redeemable"] is False
    assert row["wallet"] == WALLET and row["token_id"] == "123" and row["status"] == "OPEN"
    assert row["initial_value"] == "16.5" and row["outcome_index"] == 0


def test_positions_honours_data_url_override(monkeypatch):
    seen = []
    monkeypatch.setenv("POLYMARKET_DATA_URL", "http://127.0.0.1:8000/api/v1/market-live/data/")
    _serve(monkeypatch, {"data": [], "pagination": {"has_more": False, "next_cursor": None}}, seen)
    result = runner.invoke(app, ["-o", "json", "data", "positions", WALLET])
    assert result.exit_code == 0
    assert seen[0].startswith("http://127.0.0.1:8000/api/v1/market-live/data/v2/positions?")


def test_value_reads_v2_and_returns_v1_list(monkeypatch):
    seen = []
    _serve(monkeypatch, {"data": {"proxy_wallet": WALLET, "value": 100.5}}, seen)
    result = runner.invoke(app, ["-o", "json", "data", "value", WALLET])
    assert result.exit_code == 0, result.output
    assert "/v2/value?" in seen[0]
    assert json.loads(result.output) == [{"user": WALLET, "value": "100.5"}]


def test_upstream_error_becomes_a_cli_error(monkeypatch):
    def fake_urlopen(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 410, "Gone", {},
                                     io.BytesIO(b'{"error": "nope"}'))
    monkeypatch.setattr(data_api.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ValueError, match=r"/v2/positions failed \(410\): nope"):
        data_api.positions(WALLET, 20)


def test_missing_envelope_is_rejected(monkeypatch):
    _serve(monkeypatch, [V2_ROW])   # a bare v1-style list
    with pytest.raises(ValueError, match="missing data"):
        data_api.positions(WALLET, 20)


def test_resolve_user_defaults_to_api_wallet(monkeypatch):
    """_resolve_user falls back to the SDK-derived api_wallet, not the EOA."""
    fake_secure = SimpleNamespace(wallet="0xDEPOSITWALLET")
    monkeypatch.setattr(context, "secure", lambda ctx: fake_secure)
    ctx = SimpleNamespace(obj=SimpleNamespace(private_key=None))
    assert data_mod._resolve_user(ctx, address=None) == "0xDEPOSITWALLET"


def test_resolve_user_prefers_explicit_address(monkeypatch):
    """An explicit address wins and never builds a secure client."""
    def _boom(ctx):
        raise AssertionError("secure() must not be called when an address is given")
    monkeypatch.setattr(context, "secure", _boom)
    ctx = SimpleNamespace(obj=SimpleNamespace(private_key=None))
    assert data_mod._resolve_user(ctx, address="0xABC") == "0xABC"
