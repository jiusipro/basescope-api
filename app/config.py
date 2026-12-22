"""Configuration for the BaseScope API & Base USDC checkout service."""

import os

HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "8787"))
DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "basescope.db"))

# Base Mainnet (Chain ID 8453)
BASE_CHAIN_ID = 8453
BASE_CHAIN_ID_HEX = "0x2105"
BASE_RPC_URL = os.environ.get("BASE_RPC_URL", "https://mainnet.base.org")
MIN_CONFIRMATIONS = int(os.environ.get("MIN_CONFIRMATIONS", "1"))

# Official Circle Native USDC on Base Mainnet (6 decimals)
BASE_USDC_CONTRACT = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913".lower()
USDC_DECIMALS = 6

# Merchant MetaMask receiving address
RECIPIENT_ADDRESS = "0xb77749a2795460F668773E06B726c66b860c5390".lower()

# ERC-20 Transfer(address indexed from, address indexed to, uint256 value)
TRANSFER_EVENT_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

# Pricing tiers (amount in raw 6-decimal USDC units)
TIERS = {
    "starter": {
        "name": "Starter Pack",
        "price_usdc": 5,
        "amount_raw": 5 * (10 ** USDC_DECIMALS),
        "credits": 1000,
        "description": "1,000 URL extractions — never expires",
    },
    "pro": {
        "name": "Pro Pack",
        "price_usdc": 19,
        "amount_raw": 19 * (10 ** USDC_DECIMALS),
        "credits": 10000,
        "description": "10,000 URL extractions — never expires",
    },
}
