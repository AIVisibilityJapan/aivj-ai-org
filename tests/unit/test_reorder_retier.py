"""aiv_resource_reorder_v1.py の「出典の段階の変更」「改名先の測定確認」（2026-12-12 承認）の試験。
現行入力（データ/private/…/入力_現行*）が無い環境では skip する。"""
import csv, json, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "scripts" / "aiv_resource_reorder_v1.py"
COLS = "op,municipality_id,asset_id,name,slot,source_tier,source_record_ids,new_resource_type,new_resource_subtype,address_original,address_municipality,official_evidence_url,evidence_kind,audit_ref,president_confirmation_ref".split(",")


def baseline():
    c = sorted((ROOT / "データ/private/05-測定データ/04-観光資源確認").glob("入力_現行*"))
    return c[-1] if c else None


def current_slots(mid="MUNI_262048"):
    """基準（最新の入力_現行*）にある、その自治体の現在の枠（資産ID の入った枠）を順に返す。
    切替で基準が進んでも試験が崩れないよう、枠の資産は基準から読む。"""
    import pandas as pd
    f = sorted(baseline().glob("diagnostic_selector_v*_formal_slots_*.csv"))[-1]
    d = pd.read_csv(f, encoding="utf-8-sig", dtype=str).fillna("")
    d = d[(d.municipality_id.str.replace("MUNI_", "") == mid.replace("MUNI_", "")) & (d.common_asset_id != "")]
    d = d.sort_values("display_slot", key=lambda x: x.astype(int))
    return ([dict(op="SLOT", asset_id=r.common_asset_id, slot=str(int(r.display_slot))) for r in d.itertuples()], list(d.source_tier))


def run(tmp, rows, measured):
    spec = tmp / "spec.csv"; meas = tmp / "m.csv"
    with spec.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, COLS); w.writeheader()
        for r in rows:
            d = {c: "" for c in COLS}; d.update(r, municipality_id="MUNI_262048", audit_ref="t", president_confirmation_ref="t"); w.writerow(d)
    meas.write_text("candidate_text\n" + "\n".join(measured) + "\n", encoding="utf-8")
    out = tmp / "stage"
    p = subprocess.run([sys.executable, "-I", str(TOOL), "--baseline-root", str(baseline()), "--spec-file", str(spec), "--measured-names", str(meas),
                        "--allow-unverified-baseline", "--stage-root", str(out), "--version", "9.9.9", "--now", "2026-12-12T00:00:00+09:00"], capture_output=True)
    return json.loads((out / "validation.json").read_text(encoding="utf-8")), out


@unittest.skipUnless(baseline(), "現行入力が無い")
class T(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base, cls.tiers = current_slots()
        if len(cls.base) < 3:
            raise unittest.SkipTest("宇治市の枠が 3 つ無い")

    def test_no_tier_means_unchanged(self):
        with tempfile.TemporaryDirectory() as t:
            v, _ = run(Path(t), self.base, [])
            self.assertEqual(v["status"], "PASS"); self.assertEqual(v["diff_rows"], 0)

    def test_retier_needs_record_ids(self):
        other = "APPEARANCE_RANK_4_5" if self.tiers[0] == "APPEARANCE_RANK_1_3" else "APPEARANCE_RANK_1_3"  # 現行と違う段階を指定する
        rows = [dict(self.base[0], source_tier=other)] + self.base[1:]
        with tempfile.TemporaryDirectory() as t:
            v, _ = run(Path(t), rows, [])
            self.assertEqual(v["status"], "FAIL")

    def test_retier_applies_and_keeps_order_rule(self):
        rows = [dict(self.base[0], source_tier="APPEARANCE_RANK_1_3", source_record_ids="R2Q000079"),
                dict(self.base[1], source_tier="APPEARANCE_RANK_1_3", source_record_ids="R2Q001545"), self.base[2]]
        with tempfile.TemporaryDirectory() as t:
            v, out = run(Path(t), rows, [])
            self.assertEqual(v["status"], "PASS"); self.assertTrue(v["checks"]["target_tier_order_monotone"])


if __name__ == "__main__":
    unittest.main()
