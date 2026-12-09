# -*- coding: utf-8 -*-
"""aiv_r2_run_realtime.py の試験。ローカルの模擬サーバーのみ使う。実際の API・API キーは使わない。"""
import importlib.util
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("aiv_r2_run_realtime", ROOT / "scripts" / "aiv_r2_run_realtime.py")
rr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rr)

MODE = {"fail_on": None}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        if self.headers.get("Authorization") != "Bearer test-key":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":"invalid_api_key"}')
            return
        if MODE["fail_on"] and MODE["fail_on"] in body["input"]:
            self.send_response(400)
            self.end_headers()
            self.wfile.write(b'{"error":{"code":"insufficient_quota","message":"Billing hard limit has been reached"}}')
            return
        out = {"status": "completed", "model": body["model"], "output": [{"type": "message", "content": [
            {"type": "output_text", "text": "1位｜x市（y県）｜s｜r"}]}], "usage": {"input_tokens": 10, "output_tokens": 20}}
        data = json.dumps(out).encode("utf-8")
        self.send_response(200)
        self.send_header("x-request-id", "req_test")
        self.end_headers()
        self.wfile.write(data)


def serve():
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s, "http://127.0.0.1:%d" % s.server_address[1]


def write_input(d, n):
    p = os.path.join(d, "in.jsonl")
    with open(p, "w", encoding="utf-8") as f:
        for i in range(n):
            f.write(json.dumps({"custom_id": "Q%d" % i, "method": "POST", "url": "/v1/responses",
                                "body": {"model": "gpt-6-luna", "input": "質問%d" % i,
                                         "reasoning": {"effort": "none"}, "max_output_tokens": 4000}}, ensure_ascii=False) + "\n")
    return p


class T(unittest.TestCase):
    def test_dry_run_no_api_and_no_key_needed(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_input(d, 3)
            os.environ.pop("OPENAI_API_KEY", None)
            rc = rr.main(["--input", p, "--output", os.path.join(d, "out.jsonl")])
            self.assertEqual(rc, 0)
            self.assertFalse(os.path.exists(os.path.join(d, "out.jsonl")))

    def test_run_and_format_and_no_overwrite_and_resume(self):
        s, url = serve()
        try:
            os.environ["OPENAI_API_KEY"] = "test-key"
            with tempfile.TemporaryDirectory() as d:
                p = write_input(d, 5)
                o = os.path.join(d, "out.jsonl")
                rc = rr.main(["--input", p, "--output", o, "--yes", "--base-url", url, "--concurrency", "3"])
                self.assertEqual(rc, 0)
                lines = [json.loads(x) for x in open(o, encoding="utf-8")]
                self.assertEqual(sorted(x["custom_id"] for x in lines), ["Q%d" % i for i in range(5)])
                self.assertEqual(lines[0]["response"]["status_code"], 200)
                self.assertEqual(lines[0]["response"]["body"]["usage"]["output_tokens"], 20)
                with self.assertRaises(SystemExit):  # 上書きしない
                    rr.main(["--input", p, "--output", o, "--yes", "--base-url", url])
                rc = rr.main(["--input", p, "--output", o, "--yes", "--resume", "--base-url", url])
                self.assertEqual(len([1 for _ in open(o, encoding="utf-8")]), 5)  # 重複して追記しない
        finally:
            s.shutdown()

    def test_fatal_billing_stops_all(self):
        s, url = serve()
        try:
            os.environ["OPENAI_API_KEY"] = "test-key"
            MODE["fail_on"] = "質問2"
            with tempfile.TemporaryDirectory() as d:
                p = write_input(d, 6)
                o = os.path.join(d, "out.jsonl")
                rc = rr.main(["--input", p, "--output", o, "--yes", "--base-url", url, "--concurrency", "1"])
                self.assertEqual(rc, 2)
                done = [json.loads(x)["custom_id"] for x in open(o, encoding="utf-8")]
                self.assertEqual(done, ["Q0", "Q1"])  # 致命的エラーで以降は実行しない
                errs = [json.loads(x) for x in open(o + ".errors.jsonl", encoding="utf-8")]
                self.assertTrue(errs[0]["fatal"])
        finally:
            MODE["fail_on"] = None
            s.shutdown()

    def test_bad_key_is_fatal(self):
        s, url = serve()
        try:
            os.environ["OPENAI_API_KEY"] = "wrong"
            with tempfile.TemporaryDirectory() as d:
                p = write_input(d, 3)
                o = os.path.join(d, "out.jsonl")
                rc = rr.main(["--input", p, "--output", o, "--yes", "--base-url", url, "--concurrency", "1"])
                self.assertEqual(rc, 2)
                self.assertEqual(os.path.getsize(o), 0)
        finally:
            s.shutdown()

    def test_scrub_hides_key(self):
        s = rr.scrub("Invalid header value b'Bearer sk-proj-ABCDEFGH12345678\\n'", "sk-proj-ABCDEFGH12345678")
        self.assertNotIn("ABCDEFGH", s)
        self.assertIn("***", s)
        self.assertNotIn("sk-proj-XYZ12345678", rr.scrub("x sk-proj-XYZ12345678 y"))

    def test_key_with_newline_is_stripped_and_bad_key_rejected(self):
        s, url = serve()
        try:
            with tempfile.TemporaryDirectory() as d:
                p = write_input(d, 2)
                os.environ["OPENAI_API_KEY"] = "test-key\n"
                rc = rr.main(["--input", p, "--output", os.path.join(d, "o1.jsonl"), "--yes", "--base-url", url])
                self.assertEqual(rc, 0)
                os.environ["OPENAI_API_KEY"] = "ここに API キー"
                with self.assertRaises(SystemExit):
                    rr.main(["--input", p, "--output", os.path.join(d, "o2.jsonl"), "--yes", "--base-url", url])
                self.assertFalse(os.path.exists(os.path.join(d, "o2.jsonl")))
        finally:
            s.shutdown()


if __name__ == "__main__":
    unittest.main()
