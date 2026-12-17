from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from eth_account import Account
from polymarket import BuilderApiKey, SecureClient
from polymarket._internal.actions.relayer import approvals
from polymarket._internal.wallet import derive_beacon_deposit_wallet_address
from polymarket.errors import UserInputError
from polymarket.environments import PRODUCTION
from polymarket.models.trading import MissingTradingApprovals, TradingApprovalsState

from poly import approvals as approvals_mod, config, trade
from poly.groups import setup


@pytest.fixture
def managed(monkeypatch):
    monkeypatch.setenv("POLYMARKET_MANAGED_WALLET", "1")
    for name in ("API_KEY", "SECRET", "PASSPHRASE"):
        monkeypatch.setenv("POLYMARKET_BUILDER_" + name, "test-" + name)
    monkeypatch.setenv("POLYMARKET_RELAYER_API_KEY", "stale-owner-key")
    return config.Settings(private_key=Account.create().key.hex())


def test_enrollment_only_for_absent_profile(managed, monkeypatch):
    public = Mock()
    public.get_public_profile.return_value = None
    monkeypatch.setattr(config, "build_public_client", lambda: nullcontext(public))
    create = Mock()
    monkeypatch.setattr(SecureClient, "create", create)
    with pytest.raises(ValueError, match="poly-setup"):
        config.build_secure_client(managed)
    public.get_public_profile.side_effect = RuntimeError("profile offline")
    with pytest.raises(RuntimeError, match="offline"):
        config.build_secure_client(managed, enroll=True)
    create.assert_not_called()
    public.get_public_profile.side_effect = None
    config.build_secure_client(managed, enroll=True)
    assert create.call_args.kwargs["wallet"] is None
    assert isinstance(create.call_args.kwargs["api_key"], BuilderApiKey)


def test_managed_wallet_preserves_existing_account_and_rejects_wrong_signer(managed, monkeypatch):
    signer = Account.from_key(managed.private_key).address
    wallet = derive_beacon_deposit_wallet_address(signer, config.environment_config(PRODUCTION).wallet_derivation)
    public = Mock()
    public.get_public_profile.return_value = SimpleNamespace(wallet=wallet)
    monkeypatch.setattr(config, "build_public_client", lambda: nullcontext(public))
    assert config.managed_wallet(managed, enroll=True) == wallet
    public.get_public_profile.side_effect = AssertionError("unexpected lookup")
    assert config.managed_wallet(config.Settings(managed.private_key, wallet)) == wallet
    for bad in (signer, Account.create().address):
        with pytest.raises((ValueError, UserInputError)):
            config.managed_wallet(config.Settings(managed.private_key, bad), enroll=True)


def test_incomplete_builder_never_falls_back_to_old_key(managed, monkeypatch):
    monkeypatch.delenv("POLYMARKET_BUILDER_SECRET")
    with pytest.raises(ValueError, match="Incomplete"):
        config.resolve_relayer_api_key(managed.private_key)


def _state(erc20=(), erc1155=()):
    return TradingApprovalsState(missing=MissingTradingApprovals(erc20=tuple(erc20), erc1155=tuple(erc1155)),
                                 is_fully_approved=not erc20 and not erc1155)


def test_approval_retry_only_submits_missing_required_calls(managed, monkeypatch):
    cfg = config.environment_config(PRODUCTION)
    client = Mock(wallet="account", signer="signer")
    client._ctx.environment_config = cfg
    monkeypatch.setattr(setup, "secure", lambda ctx, enroll: client)
    erc20, erc1155 = approvals._required_trading_approvals(cfg)
    a = next(x for x in erc20 if x.spender == cfg.exchange_v3)          # a protocol-v2 approval
    perps = next(x for x in erc20 if x.spender == cfg.perps_deposit_contract)
    auto = next(x for x in erc1155 if x.operator == cfg.auto_redeem_operator)
    monkeypatch.setattr(approvals_mod, "missing_approvals", Mock(side_effect=[
        _state([a, perps], [auto]).missing, _state([perps], [auto]).missing, _state([a]).missing]))
    ctx = SimpleNamespace(obj=SimpleNamespace(output="json"))
    setup.approve_cmd(ctx)
    setup.approve_cmd(ctx)
    client.approve_erc20.assert_called_once_with(token_address=a.token_address, spender_address=a.spender,
                                                amount=a.amount)
    client.approve_erc1155_for_all.assert_not_called()
    client.approve_erc20.side_effect = ValueError("relayer is paused")
    with pytest.raises(ValueError, match="paused"):
        setup.approve_cmd(ctx)


def test_approval_checks_respect_public_rpc_batch_limit():
    cfg = config.environment_config(PRODUCTION)
    erc20, erc1155 = approvals._required_trading_approvals(cfg)
    total = len(erc20) + len(erc1155)
    assert total > approvals_mod.RPC_BATCH_LIMIT          # the SDK's single batch would be refused
    sizes = []
    seen = []

    def eth_call_batch(requests):
        sizes.append(len(requests))
        out = []
        for _ in requests:
            i = len(seen)
            seen.append(i)
            if i < len(erc20):   # allowance: only the first ERC-20 is missing
                out.append("0x" + ("0" if i == 0 else "f") * 64)
            else:                # isApprovedForAll: all granted
                out.append("0x" + "0" * 63 + "1")
        return out

    signer = Account.create().address
    wallet = derive_beacon_deposit_wallet_address(signer, cfg.wallet_derivation)
    client = SimpleNamespace(wallet=wallet, _ctx=SimpleNamespace(rpc=SimpleNamespace(eth_call_batch=eth_call_batch)))
    missing = approvals_mod.missing_approvals(client, cfg)
    assert max(sizes) <= approvals_mod.RPC_BATCH_LIMIT and sum(sizes) == total
    assert [m.spender for m in missing.erc20] == [erc20[0].spender] and not missing.erc1155


def _run_order(monkeypatch, client, missing_sequence):
    monkeypatch.setattr(approvals_mod, "missing_approvals", Mock(side_effect=missing_sequence))
    monkeypatch.setattr(trade, "live_price", lambda pub, token, side: None)
    monkeypatch.setattr(trade, "_preview_dict", lambda *a: {})
    monkeypatch.setattr(trade, "_build_signed", lambda client, plan: "signed")
    posted = Mock(return_value="accepted")
    monkeypatch.setattr(trade.orders, "post_signed_order", posted)
    monkeypatch.setattr(trade.orders, "describe_response", lambda r: r)
    monkeypatch.setattr(trade.orders, "is_accepted", lambda r: True)
    ctx = SimpleNamespace(obj=SimpleNamespace(output="json"))
    rc = trade.run(ctx, pub=None, secure_factory=lambda: client, target=None,
                   plan=SimpleNamespace(token_id="t", side="BUY"),
                   dry_run=False, yes=True)
    return rc, posted


def test_managed_order_first_adds_missing_v2_approvals(managed, monkeypatch):
    cfg = config.environment_config(PRODUCTION)
    _, erc1155 = approvals._required_trading_approvals(cfg)
    module = next(x for x in erc1155 if x.operator == cfg.binary_module)
    client = Mock(wallet="account")
    client._ctx.environment_config = cfg
    rc, posted = _run_order(monkeypatch, client, [_state([], [module]).missing])
    assert rc == 0 and posted.call_count == 1
    client.approve_erc1155_for_all.assert_called_once_with(
        token_address=module.token_address, operator_address=module.operator, approved=True)


def test_managed_order_is_not_posted_when_approvals_fail(managed, monkeypatch):
    cfg = config.environment_config(PRODUCTION)
    _, erc1155 = approvals._required_trading_approvals(cfg)
    module = next(x for x in erc1155 if x.operator == cfg.binary_module)
    client = Mock(wallet="account")
    client._ctx.environment_config = cfg
    client.approve_erc1155_for_all.side_effect = ValueError("relayer is paused")
    with pytest.raises(ValueError, match="paused"):
        _run_order(monkeypatch, client, [_state([], [module]).missing])


def test_managed_wallet_show_never_returns_an_error_as_address(managed, monkeypatch):
    from poly.groups import wallet

    monkeypatch.setattr(wallet._context, "secure", Mock(side_effect=ValueError("account not initialized")))
    with pytest.raises(ValueError, match="not initialized"):
        wallet._api_wallet(None)
