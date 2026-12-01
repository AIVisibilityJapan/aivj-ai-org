"""aiv_make_free_report.archive_old: 更新時に旧版を確認なしで残す（上書きしない）。"""
import importlib.util
from datetime import datetime
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "aiv_make_free_report", Path(__file__).resolve().parents[2] / "scripts" / "aiv_make_free_report.py")
mod = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(mod)

T = datetime(2026, 12, 1, 17, 30, 5)


def test_archive_moves_old_and_keeps_content(tmp_path):
    f = tmp_path / "PowerPoint" / "千歳市_無償診断レポート.pptx"
    f.parent.mkdir()
    f.write_bytes(b"old")
    dest = mod.archive_old(f, tmp_path / "旧版" / "PowerPoint", T)
    assert not f.exists()
    assert dest.name == "千歳市_無償診断レポート_更新前_20261201-173005.pptx"
    assert dest.read_bytes() == b"old"


def test_archive_never_overwrites_existing_old(tmp_path):
    old_dir = tmp_path / "旧版" / "PDF"
    for body in (b"v1", b"v2"):
        f = tmp_path / "千歳市_無償診断レポート.pdf"
        f.write_bytes(body)
        mod.archive_old(f, old_dir, T)  # 同じ秒に 2 回: 連番で残る
    names = sorted(p.name for p in old_dir.iterdir())
    assert names == ["千歳市_無償診断レポート_更新前_20261201-173005-2.pdf", "千歳市_無償診断レポート_更新前_20261201-173005.pdf"]
    assert (old_dir / names[1]).read_bytes() == b"v1" and (old_dir / names[0]).read_bytes() == b"v2"
