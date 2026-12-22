"""Automated tests for BaseScope Base USDC verifier, replay guard, extractor, and HTTP API."""

import io
import json
import os
import tempfile
import unittest

from app.base_verifier import PaymentVerificationError, verify_base_usdc_payment
from app.config import BASE_USDC_CONTRACT, RECIPIENT_ADDRESS, TRANSFER_EVENT_TOPIC
from app.db import init_db
from app.extractor import ExtractionError, extract_from_html, validate_public_url
from app.server import make_handler


def _pad_addr(addr: str) -> str:
    return "0x" + ("0" * 24) + addr.lower().removeprefix("0x")


def _encode_uint256(val: int) -> str:
    return hex(val)


def _mock_rpc_factory(
    *,
    status: str = "0x1",
    tx_block: int = 1000,
    latest_block: int = 1002,
    contract: str = BASE_USDC_CONTRACT,
    to_addr: str = RECIPIENT_ADDRESS,
    from_addr: str = "0x1111111111111111111111111111111111111111",
    amount_raw: int = 5_000_000,
):
    def rpc_call(method: str, params: list):
        if method == "eth_blockNumber":
            return hex(latest_block)
        if method == "eth_getTransactionReceipt":
            return {
                "status": status,
                "blockNumber": hex(tx_block),
                "logs": [
                    {
                        "address": contract,
                        "topics": [
                            TRANSFER_EVENT_TOPIC,
                            _pad_addr(from_addr),
                            _pad_addr(to_addr),
                        ],
                        "data": _encode_uint256(amount_raw),
                    }
                ],
            }
        raise AssertionError(f"Unexpected RPC method: {method}")

    return rpc_call


class TestBaseVerifier(unittest.TestCase):
    VALID_TX = "0x" + ("a" * 64)

    def test_valid_starter_payment(self):
        res = verify_base_usdc_payment(
            self.VALID_TX, "starter", rpc_call=_mock_rpc_factory(amount_raw=5_000_000)
        )
        self.assertEqual(res["credits"], 1000)
        self.assertEqual(res["amount_raw"], 5_000_000)
        self.assertEqual(res["confirmations"], 3)

    def test_rejects_fake_usdc_contract(self):
        fake_contract = "0x9999999999999999999999999999999999999999"
        with self.assertRaises(PaymentVerificationError):
            verify_base_usdc_payment(
                self.VALID_TX, "starter", rpc_call=_mock_rpc_factory(contract=fake_contract)
            )

    def test_rejects_wrong_recipient(self):
        wrong_to = "0x2222222222222222222222222222222222222222"
        with self.assertRaises(PaymentVerificationError):
            verify_base_usdc_payment(
                self.VALID_TX, "starter", rpc_call=_mock_rpc_factory(to_addr=wrong_to)
            )

    def test_rejects_insufficient_amount(self):
        with self.assertRaises(PaymentVerificationError):
            verify_base_usdc_payment(
                self.VALID_TX, "pro", rpc_call=_mock_rpc_factory(amount_raw=5_000_000)
            )

    def test_rejects_failed_tx(self):
        with self.assertRaises(PaymentVerificationError):
            verify_base_usdc_payment(
                self.VALID_TX, "starter", rpc_call=_mock_rpc_factory(status="0x0")
            )


class TestExtractor(unittest.TestCase):
    def test_html_to_markdown(self):
        html = """
        <html><head><title>Hello Base</title><meta name="description" content="Fast L2"/></head>
        <body><h1>Main</h1><p>Visit <a href="/docs">Docs</a></p><script>alert(1)</script></body></html>
        """
        out = extract_from_html(html, base_url="https://example.com")
        self.assertEqual(out["title"], "Hello Base")
        self.assertEqual(out["description"], "Fast L2")
        self.assertIn("# Main", out["markdown"])
        self.assertIn("[Docs](https://example.com/docs)", out["markdown"])
        self.assertNotIn("alert(1)", out["markdown"])

    def test_blocks_localhost_ssrf(self):
        with self.assertRaises(ExtractionError):
            validate_public_url("http://127.0.0.1:8080/secret")
        with self.assertRaises(ExtractionError):
            validate_public_url("http://localhost/admin")


class TestHTTPIntegration(unittest.TestCase):
    def setUp(self):
        os.environ["BASESCOPE_QUIET"] = "1"
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, "test.db")
        init_db(self.db_path)
        self.handler_cls = make_handler(
            db_path=self.db_path, rpc_call=_mock_rpc_factory(amount_raw=5_000_000)
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def _req(self, path: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        req_headers = {"Content-Type": "application/json", "Content-Length": str(len(raw_body))}
        if headers:
            req_headers.update(headers)

        header_lines = "".join(f"{k}: {v}\r\n" for k, v in req_headers.items())
        raw_http = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\n{header_lines}\r\n".encode("utf-8") + raw_body

        rfile = io.BytesIO(raw_http)
        wfile = io.BytesIO()

        class _InMemoryHandler(self.handler_cls):
            def __init__(self):
                self.rfile = rfile
                self.wfile = wfile
                self.client_address = ("127.0.0.1", 12345)
                self.requestline = ""
                self.request_version = "HTTP/1.1"
                self.close_connection = True
                self.handle_one_request()

        _InMemoryHandler()
        raw_resp = wfile.getvalue().decode("utf-8")
        head, _, resp_body = raw_resp.partition("\r\n\r\n")
        status_code = int(head.splitlines()[0].split()[1])
        return status_code, json.loads(resp_body)

    def test_payment_replay_and_extract_flow(self):
        tx_hash = "0x" + ("b" * 64)
        status, res = self._req("/api/verify-payment", "POST", {"tx_hash": tx_hash, "tier": "starter"})
        self.assertEqual(status, 200)
        api_key = res["api_key"]
        self.assertTrue(api_key.startswith("sk_base_"))
        self.assertEqual(res["credits"], 1000)

        # Replay with same tx_hash must return 409
        status2, _ = self._req("/api/verify-payment", "POST", {"tx_hash": tx_hash, "tier": "starter"})
        self.assertEqual(status2, 409)

        # Extract using issued API key
        status3, ext = self._req(
            "/api/extract",
            "POST",
            {"html": "<h1>Paid OK</h1><p>Works</p>", "url": "https://example.com"},
            headers={"Authorization": f"Bearer {api_key}"},
        )
        self.assertEqual(status3, 200)
        self.assertEqual(ext["credits_remaining"], 999)
        self.assertIn("# Paid OK", ext["data"]["markdown"])


if __name__ == "__main__":
    unittest.main()
