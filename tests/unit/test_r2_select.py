# -*- coding: utf-8 -*-
"""第 2 回 出現率の品質判定（aiv_r2_judge_quality.py）と最終データの選択（aiv_r2_select_final.py）の試験。合成データのみ。"""
import csv
import importlib.util
import os
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


jq = load("aiv_r2_judge_quality")
sf = load("aiv_r2_select_final")


def row(rank, muni, spots="スポットA", reason="理由です"):
    return {"rank": str(rank), "municipality_raw": muni, "spots_raw": spots, "reason_raw": reason}


def ten(spots=None):
    return [row(i, f"自治体{i}（X県）", (spots or {}).get(i, f"スポット{i}")) for i in range(1, 11)]


class ContentFlags(unittest.TestCase):
    def test_clean_ten_rows(self):
        self.assertEqual(jq.content_flags(ten()), set())

    def test_less_than_ten(self):
        self.assertEqual(jq.content_flags(ten()[:9]), {"10件未満"})

    def test_note_in_reason(self):
        rows = ten()
        rows[3]["reason_raw"] = "※ 現在休止中です"
        self.assertIn("注記・訂正", jq.content_flags(rows))

    def test_other_municipality_spot(self):
        rows = ten({2: "城跡（他町市）"})
        rows[1]["municipality_raw"] = "自治体2（X県）"
        self.assertIn("他自治体のスポットと明記", jq.content_flags(rows))

    def test_facility_duplicate_flagged_but_wide_area_allowed(self):
        self.assertIn("施設型スポットの重複", jq.content_flags(ten({1: "市立博物館", 2: "市立博物館"})))
        self.assertEqual(jq.content_flags(ten({1: "高原の道", 2: "高原の道"})), set())
        self.assertEqual(jq.content_flags(ten({1: "四国カルスト", 2: "四国カルスト"})), set())


class QualityReasons(unittest.TestCase):
    def test_reasons(self):
        rows = [{"question_id": "Q1", "flags": "empty_reason"}, {"question_id": "Q2", "flags": ""}]
        resp = [{"question_id": "Q1", "flags": "", "status": "completed"},
                {"question_id": "Q2", "flags": "rank_gap", "status": "completed"},
                {"question_id": "Q3", "flags": "", "status": "incomplete"},
                {"question_id": "Q4", "flags": "", "status": "completed"}]
        match = [{"question_id": "Q4", "match_status": "out_of_scope_region"},
                 {"question_id": "Q5", "match_status": "unmatched"},
                 {"question_id": "Q6", "match_status": "ambiguous_name"}]
        r = jq.quality_reasons(rows, resp, match)
        self.assertEqual(r["Q1"], {"empty_reason"})
        self.assertEqual(r["Q2"], {"rank_gap"})
        self.assertEqual(r["Q3"], {"incomplete"})
        self.assertEqual(r["Q4"], {"範囲外"})
        self.assertEqual(r["Q5"], {"照合不能"})
        self.assertNotIn("Q6", r)  # 曖昧（ambiguous_name）は従来基準の不合格にしない


class Decide(unittest.TestCase):
    def test_adoption_rules(self):
        by = {"A": ten(), "B": ten()[:8], "C": ten(), "D": ten()}
        by["D"][0]["reason_raw"] = "※訂正"
        bad = {"C"}
        cur = {"A": 9, "B": 8, "C": 5, "D": 5}
        # 緩い規則（件数が減らなければ採用）
        adopt, worse, rem = sf.decide(["A", "B", "C", "D"], by, bad, cur, require_increase=False)
        self.assertEqual(adopt, {"A", "B"})
        self.assertEqual(worse, 0)
        self.assertEqual(rem, ["C", "D"])
        # 厳しい規則（件数が増えるときだけ採用）
        adopt, worse, rem = sf.decide(["A", "B", "C", "D"], by, bad, cur, require_increase=True)
        self.assertEqual(adopt, {"A"})
        self.assertEqual(worse, 1)  # B は 8 件のまま（増えない）
        self.assertEqual(rem, ["B", "C", "D"])

    def test_fewer_rows_not_adopted(self):
        adopt, worse, rem = sf.decide(["A"], {"A": ten()[:8]}, set(), {"A": 9})
        self.assertEqual((adopt, worse, rem), (set(), 1, ["A"]))


class EndToEnd(unittest.TestCase):
    def test_cli_writes_new_files_and_does_not_overwrite(self):
        d = tempfile.mkdtemp()
        try:
            def w(name, cols, rows):
                with open(os.path.join(d, name), "w", encoding="utf-8-sig", newline="") as f:
                    wr = csv.DictWriter(f, fieldnames=cols)
                    wr.writeheader()
                    wr.writerows(rows)
            w("sel.csv", ["question_id", "source_attempt", "status"],
              [{"question_id": "Q1", "source_attempt": "original", "status": "pass"},
               {"question_id": "Q2", "source_attempt": "original", "status": "pass"}])
            old = []
            for q, n in (("Q1", 8), ("Q2", 10)):
                for i in range(1, n + 1):
                    old.append({"question_id": q, "source_attempt": "original", "rank": i, "municipality_raw": f"m{i}",
                                "match_status": "matched", "municipality_id": f"M{i}", "official_code": "1",
                                "prefecture_name": "X", "in_scope": 1, "candidate_count": 1})
            cols = list(old[0].keys())
            w("old.csv", cols, old)
            new_rows, new_match = [], []
            for i in range(1, 11):
                new_rows.append({"question_id": "Q1", "rank": i, "municipality_raw": f"n{i}（X県）", "spots_raw": f"s{i}",
                                 "reason_raw": "r", "flags": ""})
                new_match.append(dict(old[0], question_id="Q1", source_attempt="", rank=i, municipality_raw=f"n{i}",
                                      municipality_id=f"N{i}"))
            w("rows.csv", ["question_id", "rank", "municipality_raw", "spots_raw", "reason_raw", "flags"], new_rows)
            w("resp.csv", ["question_id", "flags", "status"], [{"question_id": "Q1", "flags": "", "status": "completed"}])
            w("match.csv", cols, new_match)
            with open(os.path.join(d, "t.txt"), "w") as f:
                f.write("Q1\n")
            args = ["--prev-selection", f"{d}/sel.csv", "--prev-matches", f"{d}/old.csv", "--rows", f"{d}/rows.csv",
                    "--responses", f"{d}/resp.csv", "--match", f"{d}/match.csv", "--targets", f"{d}/t.txt",
                    "--tag", "retryX", "--out-dir", f"{d}/out"]
            sf.main(args)
            with open(f"{d}/out/r2_final_selection_after_retryX.csv", encoding="utf-8-sig") as fh:
                sel = list(csv.DictReader(fh))
            self.assertEqual({s["question_id"]: s["source_attempt"] for s in sel}, {"Q1": "retryX", "Q2": "original"})
            with open(f"{d}/out/r2_final_matches_after_retryX.csv", encoding="utf-8-sig") as fh:
                m = list(csv.DictReader(fh))
            self.assertEqual(len([r for r in m if r["question_id"] == "Q1"]), 10)
            self.assertEqual({r["source_attempt"] for r in m if r["question_id"] == "Q1"}, {"retryX"})
            with self.assertRaises(SystemExit):
                sf.main(args)  # 既存のファイルは上書きしない
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
