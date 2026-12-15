# poly/groups/wallet.py
"""Local wallet/key management backed by config.json."""

import os

import typer
from eth_account import Account

from .. import context as _context
from ..config import CONFIG_PATH, _normalize_key, load_config, save_config
from ..context import CliContext
from ..output import emit

app = typer.Typer(no_args_is_help=True, help="Manage the signer key (config.json).")

# The active wallet is the address Polymarket's website labels "Address — for API
# use only. Do not send funds." It IS your account/maker (it holds funds and
# trades), but you must not transfer to it directly — deposit via the website.
# api_wallet can now only ever be an AUTHORITATIVE address — either the owner's pinned
# wallet_address or Polymarket's own profiles lookup; the SDK's derived guess is refused
# outright in build_secure_client. So the note no longer says "this might be wrong"; it
# warns about the thing that is still true and still loses money.
API_WALLET_NOTE = (
    "api_wallet is your Polymarket account (confirmed via your pinned wallet_address or "
    "Polymarket's own profile lookup). Do NOT send funds to it directly — deposit ONLY "
    "via the Polymarket website's Deposit screen."
)


def _wallet_source(cfg: dict) -> str:
    """Which authoritative source api_wallet came from. The SDK's local derivation is
    never used, so there is no untrusted case to report here."""
    return "config.json" if cfg.get("wallet_address") else "polymarket_profile"


def _fmt(ctx: typer.Context) -> str:
    return ctx.obj.output if isinstance(ctx.obj, CliContext) else "table"


def _store_key(key: str) -> str:
    key = key if key.startswith("0x") else "0x" + key
    save_config({**load_config(path=CONFIG_PATH), "private_key": key}, path=CONFIG_PATH)
    return Account.from_key(key).address


def _api_wallet(ctx: typer.Context) -> str:
    """The SDK-derived API wallet (Polymarket's "API use only" address) that
    holds funds and trades (network call)."""
    if os.getenv("POLYMARKET_MANAGED_WALLET") == "1":
        # Preserve setup and network failures as command errors, never as addresses.
        return str(_context.secure(ctx).wallet)
    try:
        return str(_context.secure(ctx).wallet)
    except Exception as exc:  # never let a network/auth hiccup break `show`
        return f"(unavailable: {type(exc).__name__})"


@app.command()
def create(ctx: typer.Context, force: bool = typer.Option(False, "--force")) -> None:
    """Generate a new random wallet and save it."""
    if load_config(path=CONFIG_PATH).get("private_key") and not force:
        raise SystemExit("A key already exists. Use --force to overwrite.")
    eoa = _store_key(Account.create().key.hex())
    emit(_fmt(ctx), {"signer_eoa": eoa, "config": str(CONFIG_PATH),
                     "note": "run `poly wallet show` to see your api_wallet"})


@app.command("import")
def import_key(ctx: typer.Context, private_key: str = typer.Argument(...)) -> None:
    """Import an existing private key."""
    eoa = _store_key(private_key)
    emit(_fmt(ctx), {"signer_eoa": eoa, "config": str(CONFIG_PATH),
                     "note": "run `poly wallet show` to see your api_wallet"})


@app.command()
def show(ctx: typer.Context) -> None:
    """Show your signer EOA and api_wallet (never prints the key).

    api_wallet is the address Polymarket's website labels "for API use only — do
    not send funds"; it holds your funds and trades. Deposit via the website.
    """
    # Resolve the key the same way every other command does (flag > env > config).
    # Reading only config.json here made `show` answer nulls on platforms that
    # inject POLYMARKET_PRIVATE_KEY and never write a config file — the one command
    # the docs say to verify with was the one command that couldn't see the key.
    cfg = load_config(path=CONFIG_PATH)
    flag_key = _context._ctx(ctx).private_key if isinstance(ctx.obj, CliContext) else None
    env_key = (os.environ.get("POLYMARKET_PRIVATE_KEY") or "").strip() or None
    cfg_key = cfg.get("private_key")
    key = flag_key or env_key or cfg_key
    key_source = "flag" if flag_key else "env" if env_key else "config.json" if cfg_key else None
    eoa = Account.from_key(_normalize_key(key)).address if key else None
    api_wallet = _api_wallet(ctx) if key else None
    fields = {"signer_eoa": eoa, "api_wallet": api_wallet, "key_source": key_source}
    if api_wallet:
        fields = {**fields, "wallet_source": _wallet_source(cfg), "note": API_WALLET_NOTE}
    if api_wallet and os.getenv("POLYMARKET_MANAGED_WALLET") == "1":
        fields["note"] = "Trading account only. Use the gateway funding flow."
    if not key:
        fields = {**fields, "note": (
            "no signer key found — checked --private-key, POLYMARKET_PRIVATE_KEY, "
            "and config.json. Run `poly setup` or `poly wallet import 0x...`."
        )}
    emit(_fmt(ctx), {**fields, "config": str(CONFIG_PATH)})


@app.command()
def address(ctx: typer.Context) -> None:
    """Print your api_wallet address (holds funds and trades; do NOT send funds to it)."""
    note = ("Trading account only. Use the gateway funding flow."
            if os.getenv("POLYMARKET_MANAGED_WALLET") == "1" else API_WALLET_NOTE)
    emit(_fmt(ctx), {"address": str(_context.secure(ctx).wallet), "note": note})


@app.command()
def reset(ctx: typer.Context, force: bool = typer.Option(False, "--force")) -> None:
    """Delete the saved config."""
    if not force:
        raise SystemExit("This deletes your saved key. Re-run with --force to confirm.")
    CONFIG_PATH.unlink(missing_ok=True)
    emit(_fmt(ctx), {"deleted": str(CONFIG_PATH)})
