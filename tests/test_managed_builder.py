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
    wallet = derive_beacon_deposit_wallet_address(signer, PRODUCTION.wallet_derivation)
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


def test_approval_retry_only_submits_missing_required_calls(managed, monkeypatch):
    client = Mock(wallet="account", signer="signer")
    client._ctx.environment = PRODUCTION
    monkeypatch.setattr(setup, "secure", lambda ctx, enroll: client)
    erc20, erc1155 = approvals._required_trading_approvals(PRODUCTION)
    a = erc20[0]
    needed = approvals.erc20_approval_call(token_address=a.token_address, spender=a.spender, amount=a.amount)
    auto = next(a for a in erc1155 if a.operator == PRODUCTION.auto_redeem_operator)
    optional = approvals.erc1155_set_approval_for_all_call(
        token_address=auto.token_address, operator=auto.operator, approved=True)
    monkeypatch.setattr(approvals, "resolve_missing_trading_approval_calls_sync",
                        Mock(side_effect=[[needed, optional], [optional], [needed]]))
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
