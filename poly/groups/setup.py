# poly/groups/setup.py
"""First-time setup: store a key in config.json; set up trading approvals."""

import os

import typer
from eth_account import Account

from .. import approvals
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


def approve_cmd(ctx: typer.Context) -> None:
    """Set up one-time trading approvals so the deposit wallet can trade.

    Gasless (paid by the relayer), so it needs the relayer flow
    (Builder credentials or POLYMARKET_RELAYER_API_KEY). Approvals are submitted individually instead of
    the all-or-nothing SDK setup_trading_approvals() bundle, and the ones not needed to trade
    (`approvals.optional_targets`) are skipped. Only approvals the chain reports missing are sent, so a
    retry never resubmits completed ones, and accounts approved before Polymarket's protocol v2
    (new-market exchange and router) get just the new ones. Non-interactive. Idempotent.
    """
    managed = os.getenv("POLYMARKET_MANAGED_WALLET") == "1"
    client = secure(ctx, enroll=True) if managed else secure(ctx)
    results = approvals.submit_missing(client, strict=managed)
    trading_ok = all(r["ok"] for r in results)
    fmt = getattr(ctx.obj, "output", "table")
    report = {"trading_approved": trading_ok, "results": results}
    if managed:
        report.update(wallet=str(client.wallet), signer=str(client.signer))
    emit(fmt, report)
    if not trading_ok:
        raise typer.Exit(1)
