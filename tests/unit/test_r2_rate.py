# -*- coding: utf-8 -*-
"""第 2 回 出現率の計算（aiv_r2_appearance_rate.py）の試験。合成データのみ。"""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("aiv_r2_appearance_rate", ROOT / "scripts" / "aiv_r2_appearance_rate.py")
ar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ar)

MUNIS = [
    {"municipality_id": "M1", "official_municipality_code": "011002", "municipality_name": "甲市", "prefecture_code": "01",
     "prefecture_name": "北海道", "region_block_id": None, "region_block_name": None},
    {"municipality_id": "M2", "official_municipality_code": "022012", "municipality_name": "乙市", "prefecture_code": "02",
     "prefecture_name": "青森県", "region_block_id": "B01", "region_block_name": "東北地方"},
]
CATS = {"PUR_01": "温泉", "PUR_02": "グルメ"}


def q(qid, layer, aid, name, purpose, tw="自分ひとり", season="春", itin="日帰り"):
    return {"question_id": qid, "area_layer": layer, "area_id": aid, "area_name": name, "purpose_id": purpose,
            "traveler_wording": tw, "season_name": season, "itinerary_name": itin}


QUESTIONS = [q("Q1", "prefecture", "P02", "青森県", "PUR_01"), q("Q2", "prefecture", "P02", "青森県", "PUR_02", season="夏"),
             q("Q3", "national", "A00", "全国", "PUR_01", itin="宿泊"), q("Q4", "prefecture", "P01", "北海道", "PUR_01")]


def m(qid, rank, mid, status="matched"):
    return {"question_id": qid, "rank": str(rank), "municipality_id": mid, "match_status": status}


MATCHES = [m("Q1", 1, "M2"), m("Q1", 8, "M2"),  # 同じ質問・自治体は 1 回だけ数える（最小順位 1）
           m("Q2", 8, "M2"),                      # K=7 では数えない
           m("Q3", 7, "M2"), m("Q3", 2, "M1"),
           m("Q4", 3, "M1"), m("Q4", 4, "", status="unmatched")]


class Rate(unittest.TestCase):
    def setUp(self):
        self.rate, self.dim, self.pairs = ar.compute(MATCHES, QUESTIONS, MUNIS, CATS, 7)

    def get(self, mid, scope, cat=""):
        rows = [r for r in self.rate if r["municipality_id"] == mid and r["scope"] == scope and r["category_id"] == cat]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def test_pairs_are_deduplicated_and_unmatched_skipped(self):
        self.assertEqual(len(self.pairs), 5)

    def test_all_scopes(self):
        r = self.get("M2", "all_scopes")
        self.assertEqual((r["appearance_count"], r["valid_response_count"]), (2, 4))  # Q1・Q3（Q2 は 8 位）
        self.assertEqual(r["appearance_rate"], "0.5000000000")

    def test_category_and_scope_denominators(self):
        r = self.get("M2", "prefecture", "PUR_01")
        self.assertEqual((r["appearance_count"], r["valid_response_count"]), (1, 1))
        self.assertEqual(self.get("M2", "prefecture", "PUR_02")["appearance_count"], 0)  # 出現 0 も行を作る
        self.assertEqual(self.get("M2", "national")["valid_response_count"], 1)

    def test_region_block_rows_only_for_block_municipalities(self):
        self.assertTrue(any(r["scope"] == "region_block" and r["municipality_id"] == "M2" for r in self.rate))
        self.assertFalse(any(r["scope"] == "region_block" and r["municipality_id"] == "M1" for r in self.rate))

    def test_row_counts(self):
        # 自治体ごとに、全体・全国・都道府県（＋地方ブロック）× ジャンル 3（全ジャンル＋2）
        self.assertEqual(len(self.rate), 3 * 3 + 4 * 3)

    def test_dimension_rows(self):
        d = {(r["municipality_id"], r["dimension_type"], r["dimension_value"]): r for r in self.dim}
        r = d[("M2", "season", "春")]
        self.assertEqual((r["appearance_count"], r["valid_response_count"]), (2, 3))  # Q1・Q3 / 春の質問は Q1・Q3・Q4
        self.assertEqual(d[("M2", "itinerary", "宿泊")]["appearance_count"], 1)
        self.assertEqual(d[("M1", "season", "夏")]["appearance_count"], 0)

    def test_rank_cutoff_is_applied(self):
        rate3, _, _ = ar.compute(MATCHES, QUESTIONS, MUNIS, CATS, 3)
        r = [x for x in rate3 if x["municipality_id"] == "M2" and x["scope"] == "all_scopes" and not x["category_id"]][0]
        self.assertEqual(r["appearance_count"], 1)  # Q1 の 1 位だけ（Q3 は 7 位）


if __name__ == "__main__":
    unittest.main()
