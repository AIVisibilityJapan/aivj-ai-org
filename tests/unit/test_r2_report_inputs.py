import sys, unittest
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import aiv_r2_report_inputs as m

ORDER = ["温泉", "グルメ"]
R1 = pd.DataFrame({"category_name": ORDER * 2})


def rates(extra=None):
    rows = [
        dict(municipality_id="M1", scope="national", scope_target_name="全国", category_id=None, category_name=None, appearance_count=1, valid_response_count=256, appearance_rate=1 / 256),
        dict(municipality_id="M1", scope="all_scopes", scope_target_name="", category_id="PUR_02", category_name="グルメ", appearance_count=3, valid_response_count=1824, appearance_rate=3 / 1824),
        dict(municipality_id="M1", scope="all_scopes", scope_target_name="", category_id="PUR_01", category_name="温泉", appearance_count=0, valid_response_count=1824, appearance_rate=0.0),
        dict(municipality_id="M1", scope="all_scopes", scope_target_name="", category_id=None, category_name=None, appearance_count=9, valid_response_count=14592, appearance_rate=9 / 14592),
    ]
    return pd.DataFrame(rows + (extra or []))


class T(unittest.TestCase):
    def test_split_and_order(self):
        ov, cat, order = m.convert(rates(), R1)
        self.assertEqual(list(ov.scope), ["national"])  # all_scopes の全体行は出現率 3 つに入れない
        self.assertEqual(list(ov.metric_type), ["overall_scope_rate"])
        self.assertEqual(list(cat.category_name), ORDER)  # 第 1 回と同じ並び
        self.assertEqual(float(cat.iloc[1].appearance_rate), 3 / 1824)  # 数値は変換のみ

    def test_name_mismatch_stops(self):
        r = rates([dict(municipality_id="M1", scope="all_scopes", scope_target_name="", category_id="PUR_09", category_name="新分野", appearance_count=0, valid_response_count=1824, appearance_rate=0.0)])
        with self.assertRaises(SystemExit):
            m.convert(r, R1)


if __name__ == "__main__":
    unittest.main()
