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

from poly import config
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
    monkeypatch.setattr(approvals, "get_trading_approvals_state_sync", Mock(side_effect=[
        _state([a, perps], [auto]), _state([perps], [auto]), _state([a])]))
    ctx = SimpleNamespace(obj=SimpleNamespace(output="json"))
    setup.approve_cmd(ctx)
    setup.approve_cmd(ctx)
    client.approve_erc20.assert_called_once_with(token_address=a.token_address, spender_address=a.spender,
                                                amount=a.amount)
    client.approve_erc1155_for_all.assert_not_called()
    client.approve_erc20.side_effect = ValueError("relayer is paused")
    with pytest.raises(ValueError, match="paused"):
        setup.approve_cmd(ctx)


def test_managed_wallet_show_never_returns_an_error_as_address(managed, monkeypatch):
    from poly.groups import wallet

    monkeypatch.setattr(wallet._context, "secure", Mock(side_effect=ValueError("account not initialized")))
    with pytest.raises(ValueError, match="not initialized"):
        wallet._api_wallet(None)
