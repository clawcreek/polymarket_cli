# poly/groups/setup.py
"""First-time setup: store a key in config.json; set up trading approvals."""

import os

import typer
from eth_account import Account

from ..config import CONFIG_PATH, load_config, save_config
from ..context import secure
from ..output import emit


def setup_cmd(ctx: typer.Context, private_key: str = typer.Option(None, "--private-key")) -> None:
    """Configure your signer key (use --private-key, or paste when prompted)."""
    key = private_key or typer.prompt("Signer private key (0x...)", hide_input=True)
    key = key if key.startswith("0x") else "0x" + key
    # Build a new dict — never mutate the existing config in place.
    # Stale keys like "signature_type" are preserved as-is (ignored by the SDK).
    save_config({**load_config(path=CONFIG_PATH), "private_key": key}, path=CONFIG_PATH)
    fmt = getattr(ctx.obj, "output", "table")
    emit(fmt, {"address": Account.from_key(key).address, "config": str(CONFIG_PATH)})


# Public Polygon RPCs refuse larger JSON-RPC batches (polygon.drpc.org, the SDK's default:
# "Batch of more than 10 requests are not allowed", HTTP 400). The SDK checks every required
# approval in one batch and only splits on 5xx, so the checks are chunked here.
_RPC_BATCH_LIMIT = 10


def _missing_approvals(client, cfg):
    from polymarket._internal.actions.relayer import approvals

    erc20, erc1155 = approvals._required_trading_approvals(cfg)
    checks = approvals._build_approval_checks(wallet=approvals._normalize_wallet(str(client.wallet)),
                                              erc20=erc20, erc1155=erc1155)
    requests = [(str(c.to), c.data) for c in [*checks[0], *checks[1]]]
    results: list[str] = []
    for i in range(0, len(requests), _RPC_BATCH_LIMIT):
        results.extend(client._ctx.rpc.eth_call_batch(requests[i:i + _RPC_BATCH_LIMIT]))
    return approvals._parse_trading_approvals_state(erc20=erc20, erc1155=erc1155, results=results).missing


def _optional_targets(cfg) -> set[str]:
    # Not needed to TRADE: the auto-redeem operator (the relayer does not whitelist it) and
    # the perps deposit contract. They are never submitted, so they cannot block setup.
    return {str(cfg.auto_redeem_operator).lower(), str(cfg.perps_deposit_contract).lower()}


def approve_cmd(ctx: typer.Context) -> None:
    """Set up one-time trading approvals so the deposit wallet can trade.

    Gasless (paid by the relayer), so it needs the relayer flow
    (Builder credentials or POLYMARKET_RELAYER_API_KEY). Approvals are submitted individually instead of
    the all-or-nothing SDK setup_trading_approvals() bundle, and the ones not needed to trade
    (`_optional_targets`) are skipped. Only approvals the chain reports missing are sent, so a
    retry never resubmits completed ones, and accounts approved before Polymarket's protocol v2
    (new-market exchange and router) get just the new ones. Non-interactive. Idempotent.
    """
    managed = os.getenv("POLYMARKET_MANAGED_WALLET") == "1"
    client = secure(ctx, enroll=True) if managed else secure(ctx)
    cfg = client._ctx.environment_config
    optional = _optional_targets(cfg)
    missing = _missing_approvals(client, cfg)
    erc20 = [a for a in missing.erc20 if str(a.spender).lower() not in optional]
    erc1155 = [a for a in missing.erc1155 if str(a.operator).lower() not in optional]
    results: list[dict] = []
    for a in erc20:
        try:
            client.approve_erc20(token_address=a.token_address, spender_address=a.spender,
                                 amount=a.amount).wait()
            results.append({"kind": "erc20", "spender": str(a.spender), "ok": True})
        except Exception as e:  # noqa: BLE001 — report per-approval, never abort the loop
            if managed:
                raise
            results.append({"kind": "erc20", "spender": str(a.spender), "ok": False, "error": str(e)[:200]})
    for a in erc1155:
        try:
            client.approve_erc1155_for_all(token_address=a.token_address,
                                           operator_address=a.operator, approved=True).wait()
            results.append({"kind": "erc1155", "operator": str(a.operator), "ok": True})
        except Exception as e:  # noqa: BLE001
            if managed:
                raise
            results.append({"kind": "erc1155", "operator": str(a.operator), "ok": False, "error": str(e)[:200]})

    trading_ok = all(r["ok"] for r in results)
    fmt = getattr(ctx.obj, "output", "table")
    report = {"trading_approved": trading_ok, "results": results}
    if managed:
        report.update(wallet=str(client.wallet), signer=str(client.signer))
    emit(fmt, report)
    if not trading_ok:
        raise typer.Exit(1)
