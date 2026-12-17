"""Trading approvals: find the ones the chain reports missing and submit them one by one.

Shared by `poly approve` and the managed-wallet pre-order check in trade.run, so an account
approved before Polymarket's protocol v2 picks up the new-market approvals on its next order
instead of having that order rejected.
"""

# Public Polygon RPCs refuse larger JSON-RPC batches (polygon.drpc.org, the SDK's default:
# "Batch of more than 10 requests are not allowed", HTTP 400). The SDK checks every required
# approval in one batch and only splits on 5xx, so the checks are chunked here.
RPC_BATCH_LIMIT = 10


def missing_approvals(client, cfg):
    from polymarket._internal.actions.relayer import approvals

    erc20, erc1155 = approvals._required_trading_approvals(cfg)
    checks = approvals._build_approval_checks(wallet=approvals._normalize_wallet(str(client.wallet)),
                                              erc20=erc20, erc1155=erc1155)
    requests = [(str(c.to), c.data) for c in [*checks[0], *checks[1]]]
    results: list[str] = []
    for i in range(0, len(requests), RPC_BATCH_LIMIT):
        results.extend(client._ctx.rpc.eth_call_batch(requests[i:i + RPC_BATCH_LIMIT]))
    return approvals._parse_trading_approvals_state(erc20=erc20, erc1155=erc1155, results=results).missing


def optional_targets(cfg) -> set[str]:
    # Not needed to TRADE: the auto-redeem operator (the relayer does not whitelist it) and
    # the perps deposit contract. They are never submitted, so they cannot block setup.
    return {str(cfg.auto_redeem_operator).lower(), str(cfg.perps_deposit_contract).lower()}


def submit_missing(client, *, strict: bool) -> list[dict]:
    """Submit the required approvals the chain reports missing; one result row per submission.

    strict=True re-raises the first failure (the managed wallet must not trade half-approved);
    otherwise failures are reported per row and the loop continues."""
    return submit(client, missing_approvals(client, client._ctx.environment_config), strict=strict)


def submit(client, missing, *, strict: bool) -> list[dict]:
    optional = optional_targets(client._ctx.environment_config)
    results: list[dict] = []
    for a in missing.erc20:
        if str(a.spender).lower() in optional:
            continue
        try:
            client.approve_erc20(token_address=a.token_address, spender_address=a.spender,
                                 amount=a.amount).wait()
            results.append({"kind": "erc20", "spender": str(a.spender), "ok": True})
        except Exception as e:  # noqa: BLE001 — report per-approval, never abort the loop
            if strict:
                raise
            results.append({"kind": "erc20", "spender": str(a.spender), "ok": False, "error": str(e)[:200]})
    for a in missing.erc1155:
        if str(a.operator).lower() in optional:
            continue
        try:
            client.approve_erc1155_for_all(token_address=a.token_address,
                                           operator_address=a.operator, approved=True).wait()
            results.append({"kind": "erc1155", "operator": str(a.operator), "ok": True})
        except Exception as e:  # noqa: BLE001
            if strict:
                raise
            results.append({"kind": "erc1155", "operator": str(a.operator), "ok": False, "error": str(e)[:200]})
    return results
