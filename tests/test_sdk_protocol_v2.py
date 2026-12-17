"""Pin the SDK behaviour the CLI relies on for Polymarket protocol v2 (new) markets.

The SDK this CLI used before (0.1.0b9) signed every order as protocol "2" against the legacy
exchanges, so orders on v2 markets were rejected with "invalid POLY_1271 signature".
"""
from polymarket._internal.actions.orders.context import resolve_order_exchange_address
from polymarket._internal.actions.relayer.approvals import _required_trading_approvals
from polymarket._internal.environment import PRODUCTION_CONFIG as CFG
from polymarket._internal.protocol import is_v2_position_id

# ETH above $1,400 on Dec 19 2026 (created 2026-12-12): a protocol v2 YES position id.
V2_TOKEN = "894767288122366315829332310715542163457059373987711798578391527407208103936"
LEGACY_TOKEN = "21742633143463906290569050155826241533067272736897614950488156847949938836455"


def test_v2_orders_go_to_the_v3_exchange():
    assert is_v2_position_id(V2_TOKEN) and not is_v2_position_id(LEGACY_TOKEN)
    assert resolve_order_exchange_address(CFG, asset_id=V2_TOKEN, neg_risk=False) == CFG.exchange_v3
    assert resolve_order_exchange_address(CFG, asset_id=LEGACY_TOKEN, neg_risk=False) == CFG.standard_exchange


def test_required_approvals_cover_v2_trading():
    erc20, erc1155 = _required_trading_approvals(CFG)
    assert {CFG.exchange_v3, CFG.protocol_v2_router} <= {a.spender for a in erc20}
    assert {CFG.exchange_v3, CFG.protocol_v2_router} <= {a.operator for a in erc1155}
