import importlib.util
import os
import sqlite3
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "..", "scripts", "aiv_r2_content_scan.py")
spec = importlib.util.spec_from_file_location("aiv_r2_content_scan", SCRIPT)
cs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs)


def Q(season="春", purpose="PUR_08"):
    return {"purpose_id": purpose, "season_name": season, "area_name": "全国",
            "purpose_name_r2": "山岳・スキー・スノーボード" if purpose == "PUR_08" else "温泉",
            "traveler_wording": "自分ひとり", "itinerary_name": "日帰り"}


class MismatchTest(unittest.TestCase):
    def test_flags_negations(self):
        for s in ["その施設はありません", "水族館は確認できない", "設備は限られる", "魅力はあるものの遠い", "大型施設が少ない"]:
            self.assertTrue(cs.is_mismatch(s), s)

    def test_benign_phrases_not_flagged(self):
        for s in ["無理のない日程で巡れる", "泳がない人も楽しめる", "移動も事欠かない", "つないで歩ける"]:
            self.assertFalse(cs.is_mismatch(s), s)

    def test_ski_sentence_counted_separately_only_for_mountain(self):
        self.assertEqual(cs.rank_flags("山歩きが楽しめる。スキー施設はない。", True)[:2], (True, False))
        self.assertEqual(cs.rank_flags("山歩きが楽しめる。スキー施設はない。", False)[:2], (False, True))


class ClassifyTest(unittest.TestCase):
    def test_ski_only_by_season(self):
        self.assertEqual(cs.classify(10, [1], [], "春", True)[0], "A")
        self.assertEqual(cs.classify(10, [1], [], "夏", True)[0], "B")
        self.assertEqual(cs.classify(10, [1], [], "秋", True)[0], "B")
        self.assertEqual(cs.classify(10, [1], [], "冬", True)[0], "C")

    def test_other_ratio(self):
        self.assertEqual(cs.classify(10, [], [1, 2, 3, 4, 5, 6], "春", False)[0], "D")
        self.assertEqual(cs.classify(10, [], [1, 2, 3, 4, 5], "春", False)[0], "E")
        self.assertEqual(cs.classify(10, [], [3], "春", False)[0], "F")
        self.assertEqual(cs.classify(8, [], [1, 2, 3, 4, 5], "春", False)[0], "D")  # 5/8 >= 0.6

    def test_ski_note_and_none(self):
        self.assertIn("スキー施設なし", cs.classify(10, [1], [2], "春", True)[1])
        self.assertIsNone(cs.classify(10, [], [], "春", True))


class ScanTest(unittest.TestCase):
    def test_scan_and_compare(self):
        ans = {"R1": {1: ("A市", "山を歩ける。スキー場はありません。"), 2: ("B市", "景色が良い。")},
               "R2": {1: ("C市", "温泉が楽しめる。")}}
        qs = {"R1": Q("春"), "R2": Q("春", "PUR_01")}
        rows = cs.scan(ans, qs, {"R1": "original"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["question_id"], "R1")
        self.assertTrue(rows[0]["分類"].startswith("A"))
        self.assertEqual(rows[0]["採用元"], "original")
        self.assertEqual(rows[0]["スキー施設なし順位数"], 1)

    def test_cli_refuses_existing_output_and_runs(self):
        with tempfile.TemporaryDirectory() as d:
            mart = os.path.join(d, "m.sqlite")
            c = sqlite3.connect(mart)
            c.execute("create table r2_answer_row(question_id,candidate_rank,municipality_raw,reason_raw,source_attempt)")
            c.execute("insert into r2_answer_row values('R1',1,'A市','水族館は確認できない。','original')")
            c.commit(); c.close()
            qcsv = os.path.join(d, "q.csv")
            with open(qcsv, "w", encoding="utf-8-sig") as f:
                f.write("question_id,purpose_id,season_name,area_name,purpose_name_r2,traveler_wording,itinerary_name\n"
                        "R1,PUR_06,春,全国,テーマパーク・動物園・水族館,自分ひとり,日帰り\n")
            out = os.path.join(d, "o.csv")
            cs.main(["--mart", mart, "--questions", qcsv, "--out", out])
            self.assertTrue(os.path.exists(out))
            with self.assertRaises(SystemExit):
                cs.main(["--mart", mart, "--questions", qcsv, "--out", out])


if __name__ == "__main__":
    unittest.main()
