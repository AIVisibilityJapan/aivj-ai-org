# -*- coding: utf-8 -*-
"""第 2 回 出現率の回答原文の保全スクリプト（aiv_r2_preserve_raw.py）の試験。合成データのみ。"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("aiv_r2_preserve_raw", ROOT / "scripts" / "aiv_r2_preserve_raw.py")
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)


def jl(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def setup(d, out_ids, err_ids=(), manifest_ok=True, completed="2026-12-10T00:00:00Z"):
    jl(os.path.join(d, "in.jsonl"), [{"custom_id": i} for i in ("A", "B", "C")])
    sha = pr.sha256_file(os.path.join(d, "in.jsonl"))
    json.dump({"jsonl_sha256": sha if manifest_ok else "x"}, open(os.path.join(d, "m.json"), "w"))
    jl(os.path.join(d, "out.jsonl"), [{"custom_id": i, "response": {}} for i in out_ids])
    jl(os.path.join(d, "err.jsonl"), [{"custom_id": i, "error": {}} for i in err_ids])
    json.dump({"id": "batch_1", "completed_at": completed}, open(os.path.join(d, "b.json"), "w"))


def rec(d, extra=()):
    return pr.main(["record", "--tag", "t", "--input", os.path.join(d, "in.jsonl"),
                    "--manifest", os.path.join(d, "m.json"), "--output", os.path.join(d, "out.jsonl"),
                    "--error", os.path.join(d, "err.jsonl"), "--batch", os.path.join(d, "b.json"),
                    "--out-dir", os.path.join(d, "rec")] + list(extra))


class Preserve(unittest.TestCase):
    def test_clean_record_and_verify(self):
        with tempfile.TemporaryDirectory() as d:
            setup(d, ["A", "B"], ["C"])
            self.assertEqual(rec(d), 0)
            j = json.load(open(os.path.join(d, "rec", "r2_preservation_t.json"), encoding="utf-8"))
            self.assertEqual(j["counts"]["missing_custom_ids"], 0)
            self.assertTrue(j["manifest_matches_input_sha"])
            self.assertEqual(j["output_expiry"]["expires_utc"], "2027-01-09T00:00:00Z")
            self.assertIn("推定", j["output_expiry"]["basis"])
            self.assertEqual(pr.main(["verify", "--record", os.path.join(d, "rec", "r2_preservation_t.json"), "--dir", d]), 0)
            # コピー先でも検証できる
            c = os.path.join(d, "copy")
            os.makedirs(c)
            for n in ("in.jsonl", "m.json", "out.jsonl", "err.jsonl", "b.json"):
                shutil.copy(os.path.join(d, n), c)
            self.assertEqual(pr.main(["verify", "--record", os.path.join(d, "rec", "r2_preservation_t.json"), "--dir", c]), 0)

    def test_problems_detected(self):
        with tempfile.TemporaryDirectory() as d:
            setup(d, ["A", "A", "Z"], [], manifest_ok=False)
            self.assertEqual(rec(d), 1)
            j = json.load(open(os.path.join(d, "rec", "r2_preservation_t.json"), encoding="utf-8"))
            c = j["counts"]
            self.assertEqual(c["missing_custom_ids"], 2)      # B, C
            self.assertEqual(c["unexpected_custom_ids"], 1)   # Z
            self.assertEqual(c["duplicate_custom_ids_in_results"], 1)  # A
            self.assertFalse(j["manifest_matches_input_sha"])

    def test_verify_detects_change_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            setup(d, ["A", "B", "C"])
            self.assertEqual(rec(d), 0)
            with self.assertRaises(SystemExit):
                rec(d)  # 上書きしない
            with open(os.path.join(d, "out.jsonl"), "a", encoding="utf-8") as f:
                f.write("\n")  # 空行を足しただけでもバイトが変わる
            self.assertEqual(pr.main(["verify", "--record", os.path.join(d, "rec", "r2_preservation_t.json"), "--dir", d]), 1)

    def test_manual_expiry(self):
        with tempfile.TemporaryDirectory() as d:
            setup(d, ["A", "B", "C"])
            rec(d, ["--output-expires-utc", "2027-02-01T00:00:00Z"])
            j = json.load(open(os.path.join(d, "rec", "r2_preservation_t.json"), encoding="utf-8"))
            self.assertEqual(j["output_expiry"]["expires_utc"], "2027-02-01T00:00:00Z")
            self.assertIn("指定", j["output_expiry"]["basis"])


if __name__ == "__main__":
    unittest.main()
