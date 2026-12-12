"""出現率の「上位3位以内(上位7位以内)」併記と、次回配信予定の差し替え（aiv_make_free_report.py）。"""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import aiv_make_free_report as m


def v(k3):
    return dict(code="263664", pref="京都府", name="精華町", block="近畿ブロック", no_block=False, high="全カテゴリ同率", low="全カテゴリ同率", neg=1,
                rate=["0.0%(0.0%)", "0.0%(0.0%)", "9.8%(0.0%)"] if k3 else ["0.0%", "0.0%", "0.0%"],
                grades=["E", "D", "E"], subs=["a", "b", "c"], assets=["x", "y", "―"], comp={}, k3=k3)


class T(unittest.TestCase):
    def test_k3_note_and_rate(self):
        t = m.shape_map(v(True), "2026年12月12日", "2026年12月1日～12月31日", "2027年4月")
        self.assertEqual(t["SCORE_R1_NOTE"], "AI回答への上位3位以内の登場割合\n(　)は上位7位以内の登場割合")
        self.assertEqual(t["SCORE_RATE_3"], "9.8%(0.0%)")
        self.assertEqual(t["NEXT_DATE"], "2027年4月")

    def test_default_unchanged(self):
        t = m.shape_map(v(False), "2026年11月10日")
        self.assertNotIn("SCORE_R1_NOTE", t)  # 第 1 回の既定の注記のまま
        self.assertEqual(t["NEXT_DATE"], "2027年1月")


if __name__ == "__main__":
    unittest.main()
