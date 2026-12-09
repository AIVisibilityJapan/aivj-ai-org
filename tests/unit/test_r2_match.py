# -*- coding: utf-8 -*-
"""第 2 回 出現率の自治体照合（aiv_r2_match_municipalities.py）の試験。合成のマスターのみ。API は使わない。"""
import csv
import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("aiv_r2_match_municipalities", ROOT / "scripts" / "aiv_r2_match_municipalities.py")
mm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mm)

# (id, name, type, pref_code, pref_name, block, reference_only, special_ward)
MUNIS = [
    ("MUNI_011002", "札幌市", "市", "01", "北海道", None, 0, 0),
    ("MUNI_013919", "池田町", "町", "01", "北海道", None, 0, 0),
    ("MUNI_182222", "池田町", "町", "18", "福井県", "B04", 0, 0),
    ("MUNI_062219", "朝日町", "町", "06", "山形県", "B01", 0, 0),
    ("MUNI_163422", "朝日町", "町", "16", "富山県", "B04", 0, 0),
    ("MUNI_243442", "朝日町", "町", "24", "三重県", "B05", 0, 0),
    ("MUNI_131041", "新宿区", "特別区", "13", "東京都", "B02", 0, 1),
    ("MUNI_262013", "京都市", "市", "26", "京都府", "B06", 0, 0),
    ("MUNI_016969", "泊村", "村", "01", "北海道", None, 1, 0),
    ("MUNI_013978", "泊村", "村", "01", "北海道", None, 0, 0),
    ("MUNI_016951", "色丹村", "村", "01", "北海道", None, 1, 0),
    ("MUNI_203050", "みなかみ町", "町", "10", "群馬県", "B02", 0, 0),
]
PREFS_ALL = sorted({m[4] for m in MUNIS})


def make_master(d):
    p = os.path.join(d, "mart.sqlite")
    con = sqlite3.connect(p)
    con.execute("create table appearance_municipality (municipality_id text, official_municipality_code text, "
                "municipality_name text, municipality_type text, prefecture_code text, prefecture_name text, "
                "region_block_id text, region_block_name text, measurement_target_flag int, reporting_target_flag int, "
                "reference_only_flag int, special_ward_flag int, population_version text)")
    for m in MUNIS:
        con.execute("insert into appearance_municipality values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (m[0], m[0][5:], m[1], m[2], m[3], m[4], m[5], None, 1, 1, m[6], m[7], "t"))
    con.commit()
    con.close()
    return p


def write_questions(d, specs):
    p = os.path.join(d, "q.csv")
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["question_id", "area_id", "area_layer", "area_name", "expected_prefectures"])
        for qid, layer, prefs in specs:
            w.writerow([qid, "A", layer, "x", "|".join(prefs)])
    return p


def write_rows(d, rows):
    p = os.path.join(d, "rows.csv")
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["question_id", "rank", "municipality_raw", "spots_raw", "reason_raw", "flags", "text_line"])
        w.writeheader()
        for i, (q, raw, spots) in enumerate(rows, start=1):
            w.writerow({"question_id": q, "rank": i, "municipality_raw": raw, "spots_raw": spots, "reason_raw": "r",
                        "flags": "", "text_line": i})
    return p


def run_all(d, qspecs, rows, expect_code):
    master = make_master(d)
    q = write_questions(d, qspecs)
    r = write_rows(d, rows)
    out = os.path.join(d, "out")
    code = mm.main(["--rows", r, "--questions", q, "--master", master, "--out-dir", out, "--tag", "t"])
    assert code == expect_code, code
    with open(os.path.join(out, "r2_match_t.csv"), encoding="utf-8-sig", newline="") as f:
        res = list(csv.DictReader(f))
    return res, out, master


class Match(unittest.TestCase):
    def test_statuses(self):
        with tempfile.TemporaryDirectory() as d:
            rows = [("Q1", "新宿区", ""), ("Q1", "東京23区", ""), ("Q1", "京都市東山区", ""), ("Q1", "京都府", ""),
                    ("Q1", "猿ヶ京温泉", ""), ("Q1", "色丹村", ""), ("Q1", "泊村", "")]
            res, out, _ = run_all(d, [("Q1", "prefecture", ["東京都", "京都府", "北海道"])], rows, 0)
            st = [r["match_status"] for r in res]
            self.assertEqual(st, ["matched", "aggregate_reference", "ward_of_designated_city", "prefecture_name",
                                  "unmatched", "reference_only", "matched"])
            self.assertEqual(res[0]["municipality_id"], "MUNI_131041")
            self.assertEqual(res[2]["parent_city_id"], "MUNI_262013")
            self.assertEqual(res[2]["municipality_id"], "")  # 区は割り当てない
            self.assertEqual(res[6]["municipality_id"], "MUNI_013978")  # 参考のみ候補を外して一意
            self.assertIn("reference_only_candidate_dropped", res[6]["flags"])

    def test_same_name_assignment_rules(self):
        with tempfile.TemporaryDirectory() as d:
            # 地方ブロック・全国の質問では、質問に合う候補が 1 つでも割り当てない（D-119）
            res, _, _ = run_all(d, [("Q1", "region_block", ["北海道", "山形県"])], [("Q1", "池田町", "")], 0)
            self.assertEqual(res[0]["match_status"], "ambiguous_name")
            self.assertEqual(res[0]["municipality_id"], "")
            self.assertIn("MUNI_013919", res[0]["candidate_ids"])
            self.assertIn("MUNI_182222", res[0]["candidate_ids"])
        with tempfile.TemporaryDirectory() as d:
            # 都道府県の質問で、質問の県の候補が 1 つだけなら割り当てる（D-141）。フラグを残す
            res, _, _ = run_all(d, [("Q1", "prefecture", ["北海道"])], [("Q1", "池田町", "")], 0)
            self.assertEqual(res[0]["match_status"], "matched")
            self.assertEqual(res[0]["municipality_id"], "MUNI_013919")
            self.assertIn("assigned_by_question_prefecture", res[0]["flags"])
            self.assertIn("same_name_candidates=2", res[0]["flags"])
        with tempfile.TemporaryDirectory() as d:
            # 都道府県の質問でも、質問の県に候補が 2 つ以上あれば割り当てない
            MUNIS.append(("MUNI_019999", "池田町", "町", "01", "北海道", None, 0, 0))
            try:
                res, _, _ = run_all(d, [("Q1", "prefecture", ["北海道"])], [("Q1", "池田町", "")], 0)
            finally:
                MUNIS.pop()
            self.assertEqual(res[0]["match_status"], "ambiguous_name")

    def test_prefecture_hint_resolves(self):
        with tempfile.TemporaryDirectory() as d:
            res, _, _ = run_all(d, [("Q1", "region_block", ["富山県", "石川県", "福井県"])],
                                [("Q1", "富山県朝日町", ""), ("Q1", "朝日町（富山県）", "")], 0)
            self.assertEqual([r["match_status"] for r in res], ["matched", "matched"])
            self.assertEqual({r["municipality_id"] for r in res}, {"MUNI_163422"})
            self.assertIn("duplicate_municipality_id_in_response", res[0]["flags"])

    def test_out_of_scope_stops(self):
        with tempfile.TemporaryDirectory() as d:
            # 県名つきで範囲外 → 停止
            res, out, _ = run_all(d, [("Q1", "prefecture", ["北海道"])], [("Q1", "三重県朝日町", "")], 2)
            self.assertEqual(res[0]["match_status"], "out_of_scope_region")
            self.assertTrue(os.path.exists(os.path.join(out, "r2_out_of_scope_t.csv")))
        with tempfile.TemporaryDirectory() as d:
            # 同名の候補がすべて範囲外 → 停止
            res, _, _ = run_all(d, [("Q1", "prefecture", ["北海道"])], [("Q1", "朝日町", "")], 2)
            self.assertEqual(res[0]["match_status"], "out_of_scope_region")
        with tempfile.TemporaryDirectory() as d:
            # 一意の自治体が範囲外 → 停止（東北ブロックにみなかみ町）
            res, _, _ = run_all(d, [("Q1", "region_block", ["山形県"])], [("Q1", "みなかみ町", "")], 2)
            self.assertEqual(res[0]["match_status"], "out_of_scope_region")
        with tempfile.TemporaryDirectory() as d:
            # 一部が範囲内なら停止しない
            res, _, _ = run_all(d, [("Q1", "region_block", ["山形県", "富山県"])], [("Q1", "朝日町", "")], 0)
            self.assertEqual(res[0]["match_status"], "ambiguous_name")

    def test_text_hint_not_used_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            res, out, master = run_all(d, [("Q1", "region_block", ["北海道", "福井県"])],
                                       [("Q1", "池田町", "福井県のスポット")], 0)
            self.assertEqual(res[0]["match_status"], "ambiguous_name")  # 本文の県名では割り当てない
            self.assertIn("福井県", res[0]["text_prefecture_hints_not_used"])
            with self.assertRaises(SystemExit):
                mm.main(["--rows", os.path.join(d, "rows.csv"), "--questions", os.path.join(d, "q.csv"),
                         "--master", master, "--out-dir", out, "--tag", "t"])

    def test_unknown_question(self):
        with tempfile.TemporaryDirectory() as d:
            res, _, _ = run_all(d, [("Q1", "prefecture", ["北海道"])], [("Q9", "札幌市", "")], 0)
            self.assertEqual(res[0]["match_status"], "question_not_in_list")


if __name__ == "__main__":
    unittest.main()
