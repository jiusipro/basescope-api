"""SQLite storage for API keys, credits, and Base USDC payment replay protection."""

import os
import secrets
import sqlite3
import time
from contextlib import contextmanager


def init_db(db_path: str) -> None:
    """Create database directory and tables if they do not exist."""
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS api_keys (
                api_key TEXT PRIMARY KEY,
                tier TEXT NOT NULL,
                credits_total INTEGER NOT NULL,
                credits_remaining INTEGER NOT NULL,
                payer_address TEXT,
                created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS payments (
                tx_hash TEXT PRIMARY KEY,
                tier TEXT NOT NULL,
                amount_raw INTEGER NOT NULL,
                payer_address TEXT NOT NULL,
                block_number INTEGER NOT NULL,
                api_key TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (api_key) REFERENCES api_keys(api_key)
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_conn(db_path: str):
    """Yield a sqlite3 connection with Row factory."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def is_tx_redeemed(db_path: str, tx_hash: str) -> bool:
    """Return True if a transaction hash was already used to issue an API key."""
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM payments WHERE tx_hash = ?", (tx_hash.lower(),)
        ).fetchone()
        return row is not None


def record_payment_and_issue_key(
    db_path: str,
    tx_hash: str,
    tier: str,
    credits: int,
    amount_raw: int,
    payer_address: str,
    block_number: int,
) -> str:
    """Atomically record a verified payment and issue a new API key."""
    api_key = "sk_base_" + secrets.token_hex(16)
    now = int(time.time())
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                INSERT INTO api_keys (api_key, tier, credits_total, credits_remaining, payer_address, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (api_key, tier, credits, credits, payer_address.lower(), now),
            )
            conn.execute(
                """
                INSERT INTO payments (tx_hash, tier, amount_raw, payer_address, block_number, api_key, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (tx_hash.lower(), tier, amount_raw, payer_address.lower(), block_number, api_key, now),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    return api_key


def consume_credit(db_path: str, api_key: str) -> dict | None:
    """Atomically decrement 1 credit for an API key. Returns updated key info or None if invalid/exhausted."""
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT api_key, tier, credits_total, credits_remaining FROM api_keys WHERE api_key = ?",
            (api_key,),
        ).fetchone()
        if row is None or row["credits_remaining"] <= 0:
            conn.rollback()
            return None
        conn.execute(
            "UPDATE api_keys SET credits_remaining = credits_remaining - 1 WHERE api_key = ?",
            (api_key,),
        )
        conn.commit()
        return {
            "api_key": row["api_key"],
            "tier": row["tier"],
            "credits_total": row["credits_total"],
            "credits_remaining": row["credits_remaining"] - 1,
        }


def get_key_info(db_path: str, api_key: str) -> dict | None:
    """Return quota info for an API key without consuming credits."""
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT api_key, tier, credits_total, credits_remaining, created_at FROM api_keys WHERE api_key = ?",
            (api_key,),
        ).fetchone()
        return dict(row) if row else None
