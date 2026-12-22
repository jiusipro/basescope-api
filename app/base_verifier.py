"""Base Mainnet Native USDC payment verification via JSON-RPC."""

import json
import re
import urllib.request
from typing import Callable

from .config import (
    BASE_RPC_URL,
    BASE_USDC_CONTRACT,
    MIN_CONFIRMATIONS,
    RECIPIENT_ADDRESS,
    TIERS,
    TRANSFER_EVENT_TOPIC,
)

TX_HASH_RE = re.compile(r"^0x[0-9a-fA-F]{64}$")


class PaymentVerificationError(Exception):
    """Raised when an on-chain payment does not meet verification requirements."""


def default_rpc_call(method: str, params: list, rpc_url: str = BASE_RPC_URL):
    """Execute a JSON-RPC 2.0 call against Base Mainnet."""
    payload = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "BaseScope-Verifier/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data and data["error"]:
        raise PaymentVerificationError(f"RPC error: {data['error']}")
    return data.get("result")


def _topic_to_address(topic: str) -> str:
    """Extract a 20-byte lowercase 0x address from a 32-byte indexed event topic."""
    cleaned = topic.lower().removeprefix("0x")
    if len(cleaned) != 64:
        return ""
    return "0x" + cleaned[-40:]


def verify_base_usdc_payment(
    tx_hash: str,
    tier_key: str,
    rpc_call: Callable[[str, list], object] = default_rpc_call,
    min_confirmations: int = MIN_CONFIRMATIONS,
) -> dict:
    """Verify a Base Mainnet Native USDC transfer to RECIPIENT_ADDRESS for the given tier."""
    if not TX_HASH_RE.match(tx_hash or ""):
        raise PaymentVerificationError("Invalid transaction hash format (expected 0x + 64 hex chars).")

    if tier_key not in TIERS:
        raise PaymentVerificationError(f"Unknown tier: {tier_key}")

    tier = TIERS[tier_key]
    required_amount = tier["amount_raw"]

    receipt = rpc_call("eth_getTransactionReceipt", [tx_hash])
    if not receipt:
        raise PaymentVerificationError("Transaction not found or still pending on Base.")

    if receipt.get("status") != "0x1":
        raise PaymentVerificationError("Transaction failed on-chain (status != 0x1).")

    block_hex = receipt.get("blockNumber")
    if not block_hex:
        raise PaymentVerificationError("Transaction receipt missing blockNumber.")
    tx_block = int(block_hex, 16)

    latest_block_hex = rpc_call("eth_blockNumber", [])
    if not latest_block_hex:
        raise PaymentVerificationError("Could not fetch latest Base block number.")
    latest_block = int(latest_block_hex, 16)

    confirmations = max(0, latest_block - tx_block + 1)
    if confirmations < min_confirmations:
        raise PaymentVerificationError(
            f"Waiting for confirmations: {confirmations}/{min_confirmations}."
        )

    matched_amount = 0
    payer_address = None

    for log in receipt.get("logs", []):
        if (log.get("address") or "").lower() != BASE_USDC_CONTRACT:
            continue
        topics = log.get("topics") or []
        if len(topics) < 3 or topics[0].lower() != TRANSFER_EVENT_TOPIC:
            continue

        from_addr = _topic_to_address(topics[1])
        to_addr = _topic_to_address(topics[2])
        if to_addr != RECIPIENT_ADDRESS:
            continue

        value_hex = log.get("data") or "0x0"
        amount = int(value_hex, 16)
        if amount > 0:
            matched_amount += amount
            if payer_address is None:
                payer_address = from_addr

    if matched_amount == 0:
        raise PaymentVerificationError(
            "No Native Base USDC transfer to the merchant address found in this transaction."
        )

    if matched_amount < required_amount:
        raise PaymentVerificationError(
            f"Insufficient USDC amount: received {matched_amount / 1e6:.6f} USDC, "
            f"required {required_amount / 1e6:.2f} USDC."
        )

    return {
        "tx_hash": tx_hash.lower(),
        "tier": tier_key,
        "credits": tier["credits"],
        "amount_raw": matched_amount,
        "payer_address": payer_address or "0x0000000000000000000000000000000000000000",
        "block_number": tx_block,
        "confirmations": confirmations,
    }
