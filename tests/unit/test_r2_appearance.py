# -*- coding: utf-8 -*-
"""第 2 回 出現率の Batch 入力作成・結果検査スクリプトの試験（合成データのみ。API は使わない）。"""
import csv
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mk = load("aiv_r2_make_batch_input")
ps = load("aiv_r2_parse_results")

GOOD = "\n".join("%d位｜自治体%d｜スポット%d｜理由%d" % (i, i, i, i) for i in range(1, 11))


def result_line(cid, text, status="completed", incomplete=None, model="gpt-6-luna-2026-01-01",
                inp=600, out=900, reasoning=0, status_code=200, error=None):
    body = {"status": status, "model": model,
            "output": [{"type": "reasoning", "summary": []},
                       {"type": "message", "content": [{"type": "output_text", "text": text}]}],
            "usage": {"input_tokens": inp, "output_tokens": out,
                      "output_tokens_details": {"reasoning_tokens": reasoning}}}
    if incomplete:
        body["incomplete_details"] = {"reason": incomplete}
    return json.dumps({"id": "batch_req_" + cid, "custom_id": cid,
                       "response": {"status_code": status_code, "request_id": "r", "body": body},
                       "error": error}, ensure_ascii=False)


class MakeBatchInput(unittest.TestCase):
    def _csv(self, d, rows):
        p = os.path.join(d, "q.csv")
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["question_id", "question_text", "prompt_version"])
            w.writeheader()
            w.writerows(rows)
        return p

    def test_build_and_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            q = self._csv(d, [{"question_id": "R2Q1", "question_text": "質問A", "prompt_version": "v"},
                              {"question_id": "R2Q2", "question_text": "質問B", "prompt_version": "v"}])
            j, m = os.path.join(d, "o.jsonl"), os.path.join(d, "o.json")
            mk.main(["--questions", q, "--model", "gpt-6-luna", "--effort", "none", "--out-jsonl", j, "--out-manifest", m])
            lines = [json.loads(x) for x in open(j, encoding="utf-8")]
            self.assertEqual(len(lines), 2)
            b = lines[0]["body"]
            self.assertEqual(set(b), {"model", "input", "reasoning", "max_output_tokens"})
            self.assertEqual(b["reasoning"], {"effort": "none"})
            self.assertEqual(lines[0]["url"], "/v1/responses")
            man = json.load(open(m, encoding="utf-8"))
            self.assertFalse(man["api_called"])
            self.assertEqual(man["questions"], 2)

    def test_no_overwrite_and_dup_and_effort(self):
        with tempfile.TemporaryDirectory() as d:
            q = self._csv(d, [{"question_id": "A", "question_text": "x", "prompt_version": "v"},
                              {"question_id": "A", "question_text": "y", "prompt_version": "v"}])
            with self.assertRaises(SystemExit):
                mk.main(["--questions", q, "--model", "gpt-6-luna", "--effort", "none",
                         "--out-jsonl", os.path.join(d, "a"), "--out-manifest", os.path.join(d, "b")])
            q2 = self._csv(d, [{"question_id": "A", "question_text": "x", "prompt_version": "v"}])
            with self.assertRaises(SystemExit):  # effort 省略は不可
                mk.main(["--questions", q2, "--model", "gpt-6-luna", "--out-jsonl", "a", "--out-manifest", "b"])
            with self.assertRaises(SystemExit):  # medium は不可
                mk.main(["--questions", q2, "--model", "gpt-6-luna", "--effort", "medium",
                         "--out-jsonl", "a", "--out-manifest", "b"])
            j = os.path.join(d, "ok.jsonl")
            open(j, "w").close()
            with self.assertRaises(SystemExit):  # 既存は上書きしない
                mk.main(["--questions", q2, "--model", "gpt-6-luna", "--effort", "none",
                         "--out-jsonl", j, "--out-manifest", os.path.join(d, "m.json")])


class ParseResults(unittest.TestCase):
    def test_parse_good(self):
        rows = ps.parse_rows("前置き\n" + GOOD + "\n末尾の注意")
        self.assertEqual(len(rows), 10)
        self.assertEqual(ps.check_rows(rows), [])
        self.assertTrue(all(not r[3] for r in rows))

    def test_row_flags(self):
        text = "\n".join([
            "1位｜京都市｜清水寺、金閣寺｜歴史を楽しめる",
            "2位｜大田区｜戸越銀座商店街（所在地は品川区）｜——",
            "2位｜品川区｜戸越銀座｜理由あり",
            "3位|京都市|嵐山|半角の縦棒",
            "4位｜不完全な行",
            "11位｜自治体｜スポット｜理由",
            "5位｜長｜" + "あ" * 150 + "｜" + "い" * 100,
        ])
        rows = ps.parse_rows(text)
        resp_flags = ps.check_rows(rows)
        by = {(r[1], r[2][0]): r[3] for r in rows}
        self.assertIn("empty_reason", by[(2, "大田区")])
        self.assertIn("duplicate_rank", by[(2, "大田区")])
        self.assertIn("duplicate_rank", by[(2, "品川区")])
        self.assertIn("halfwidth_pipe", by[(3, "京都市")])
        self.assertIn("duplicate_municipality_text", by[(1, "京都市")])
        self.assertIn("malformed_row", by[(4, "不完全な行")])
        self.assertIn("rank_out_of_range", by[(11, "自治体")])
        self.assertIn("over_200_chars", by[(5, "長")])

    def test_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            res = os.path.join(d, "res.jsonl")
            with open(res, "w", encoding="utf-8") as f:
                f.write(result_line("R2Q1", GOOD) + "\n")
                f.write(result_line("R2Q2", "1位｜A市｜a｜b", status="incomplete", incomplete="max_output_tokens") + "\n")
                f.write(result_line("R2Q3", "回答できません") + "\n")
                f.write(json.dumps({"custom_id": "R2Q4", "response": None,
                                    "error": {"code": "batch_expired"}}) + "\n")
                f.write(json.dumps({"custom_id": "R2Q5", "response": {"status_code": 200, "body": {"x": 1}}}) + "\n")
            q = os.path.join(d, "q.csv")
            with open(q, "w", encoding="utf-8-sig", newline="") as f:
                f.write("question_id,question_text\nR2Q1,a\nR2Q2,b\nR2Q3,c\nR2Q4,d\nR2Q5,e\nR2Q6,f\n")
            out = os.path.join(d, "out")
            ps.main(["--results", res, "--questions", q, "--out-dir", out, "--tag", "t"])
            s = json.load(open(os.path.join(out, "r2_summary_t.json"), encoding="utf-8"))
            self.assertEqual(s["responses"], 5)
            self.assertEqual(s["missing_question_ids"], ["R2Q6"])
            fc = s["flag_counts"]
            self.assertEqual(fc["response:truncated"], 1)
            self.assertEqual(fc["response:response_not_completed"], 1)
            self.assertEqual(fc["response:no_rows"], 1)
            self.assertEqual(fc["response:api_error"], 1)
            self.assertEqual(fc["response:shape_unrecognized"], 1)
            self.assertEqual(s["tokens"]["input"], 600 * 3)
            self.assertIsNotNone(s["actual_cost_estimate"])
            with self.assertRaises(SystemExit):  # 上書きしない
                ps.main(["--results", res, "--out-dir", out, "--tag", "t"])
            # 結果ファイルは変更されない
            self.assertEqual(open(res, encoding="utf-8").read().count("\n"), 5)


if __name__ == "__main__":
    unittest.main()
