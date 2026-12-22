"""HTTP server for BaseScope URL-to-Markdown API & Base Mainnet USDC checkout."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from typing import Callable

from .base_verifier import PaymentVerificationError, default_rpc_call, verify_base_usdc_payment
from .config import (
    BASE_CHAIN_ID,
    BASE_CHAIN_ID_HEX,
    BASE_USDC_CONTRACT,
    DB_PATH,
    HOST,
    PORT,
    RECIPIENT_ADDRESS,
    TIERS,
)
from .db import (
    consume_credit,
    get_key_info,
    init_db,
    is_tx_redeemed,
    record_payment_and_issue_key,
)
from .extractor import ExtractionError, extract_from_html, fetch_and_extract

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")


def make_handler(
    db_path: str = DB_PATH,
    rpc_call: Callable[[str, list], object] = default_rpc_call,
):
    """Build a request handler class bound to the given database path and RPC function."""

    class BaseScopeHandler(BaseHTTPRequestHandler):
        server_version = "BaseScope/1.0"

        def log_message(self, format: str, *args) -> None:
            # Keep stdout clean during tests unless needed
            if os.environ.get("BASESCOPE_QUIET") != "1":
                super().log_message(format, *args)

        def _send_json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, status: int, html_bytes: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 2_000_000:
                raise ValueError("Invalid request body size.")
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def _extract_api_key(self) -> str:
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                return auth[7:].strip()
            return self.headers.get("X-API-Key", "").strip()

        def do_OPTIONS(self) -> None:
            self._send_json(204, {})

        def do_GET(self) -> None:
            path = self.path.split("?")[0]
            if path == "/" or path == "/index.html":
                index_path = os.path.join(STATIC_DIR, "index.html")
                with open(index_path, "rb") as f:
                    self._send_html(200, f.read())
                return

            if path == "/api/health":
                self._send_json(200, {"status": "ok", "chain": "base", "chain_id": BASE_CHAIN_ID})
                return

            if path == "/api/pricing":
                self._send_json(
                    200,
                    {
                        "network": "Base Mainnet",
                        "chain_id": BASE_CHAIN_ID,
                        "chain_id_hex": BASE_CHAIN_ID_HEX,
                        "usdc_contract": BASE_USDC_CONTRACT,
                        "recipient": RECIPIENT_ADDRESS,
                        "tiers": TIERS,
                    },
                )
                return

            if path == "/api/usage":
                api_key = self._extract_api_key()
                if not api_key:
                    self._send_json(401, {"error": "Missing API key."})
                    return
                info = get_key_info(db_path, api_key)
                if not info:
                    self._send_json(401, {"error": "Invalid API key."})
                    return
                self._send_json(200, info)
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            path = self.path.split("?")[0]
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json(400, {"error": f"Invalid JSON body: {exc}"})
                return

            if path == "/api/verify-payment":
                tx_hash = (body.get("tx_hash") or "").strip()
                tier = (body.get("tier") or "").strip()

                if is_tx_redeemed(db_path, tx_hash):
                    self._send_json(409, {"error": "Transaction hash already redeemed."})
                    return

                try:
                    result = verify_base_usdc_payment(tx_hash, tier, rpc_call=rpc_call)
                except PaymentVerificationError as exc:
                    self._send_json(400, {"error": str(exc)})
                    return
                except Exception as exc:
                    self._send_json(502, {"error": f"Base RPC verification failed: {exc}"})
                    return

                api_key = record_payment_and_issue_key(
                    db_path=db_path,
                    tx_hash=result["tx_hash"],
                    tier=result["tier"],
                    credits=result["credits"],
                    amount_raw=result["amount_raw"],
                    payer_address=result["payer_address"],
                    block_number=result["block_number"],
                )
                self._send_json(
                    200,
                    {
                        "api_key": api_key,
                        "tier": result["tier"],
                        "credits": result["credits"],
                        "amount_usdc": result["amount_raw"] / 1e6,
                        "tx_hash": result["tx_hash"],
                        "confirmations": result["confirmations"],
                    },
                )
                return

            if path == "/api/extract":
                api_key = self._extract_api_key()
                if not api_key:
                    self._send_json(401, {"error": "Missing API key (Bearer token or X-API-Key)."})
                    return

                url = (body.get("url") or "").strip()
                raw_html = body.get("html")
                if not url and not raw_html:
                    self._send_json(400, {"error": "Provide 'url' or 'html'."})
                    return

                key_state = consume_credit(db_path, api_key)
                if not key_state:
                    self._send_json(402, {"error": "Invalid API key or insufficient credits."})
                    return

                try:
                    if raw_html is not None:
                        data = extract_from_html(str(raw_html), base_url=url)
                    else:
                        data = fetch_and_extract(url)
                except ExtractionError as exc:
                    self._send_json(422, {"error": str(exc), "credits_remaining": key_state["credits_remaining"]})
                    return

                self._send_json(
                    200,
                    {
                        "data": data,
                        "credits_remaining": key_state["credits_remaining"],
                    },
                )
                return

            self._send_json(404, {"error": "Not found"})

    return BaseScopeHandler


def run_server(host: str = HOST, port: int = PORT, db_path: str = DB_PATH) -> None:
    """Initialize SQLite DB and start the HTTP server."""
    init_db(db_path)
    server = ThreadingHTTPServer((host, port), make_handler(db_path=db_path))
    print(f"BaseScope API running at http://{host}:{port}")
    print(f"Merchant Base USDC Address: {RECIPIENT_ADDRESS}")
    server.serve_forever()


if __name__ == "__main__":
    run_server()
