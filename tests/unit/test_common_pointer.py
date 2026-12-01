"""共通ポインタ（aiv_common_pointer.py）の試験。正式ルートは作らず、小さな偽の現行で行う。"""
import importlib.util, json
from pathlib import Path

SC = Path(__file__).resolve().parents[2] / "scripts" / "aiv_common_pointer.py"
s = importlib.util.spec_from_file_location("cp", SC); cp = importlib.util.module_from_spec(s); s.loader.exec_module(cp)


def make(tmp, text="a"):
    fr = tmp / "FR"; fr.mkdir(exist_ok=True)
    files = {}
    for k in cp.KEYS:
        p = fr / f"{k}.csv"; p.write_text(text + k, encoding="utf-8"); files[k] = p
    return fr, files


def run(fr, files, out, *extra, ver=None):
    ver = ver or {"selector": "1.5.68", "common_asset": "1.1.48", "alias": "1.1.41", "gate": "1.1.26", "source_contract": "1.1.27"}
    return cp.main(["--formal-root", str(fr), "--out-dir", str(out), "--now", "2026-12-01T10:00:00+09:00", *extra], resolver=lambda r: (files, ver))


def test_show_does_not_write(tmp_path, capsys):
    fr, files = make(tmp_path); out = tmp_path / "out"
    assert run(fr, files, out) == 0
    assert not out.exists() and "common_asset_pointer_v1" in capsys.readouterr().out


def test_write_needs_approval_ref(tmp_path):
    fr, files = make(tmp_path); out = tmp_path / "out"
    assert run(fr, files, out, "--write") == 1 and not (out / "共通ポインタ.json").exists()


def test_write_creates_pointer_and_history_without_copies(tmp_path):
    fr, files = make(tmp_path); out = tmp_path / "out"
    assert run(fr, files, out, "--write", "--approval-ref", "X-1") == 0
    d = json.loads((out / "共通ポインタ.json").read_text(encoding="utf-8"))
    assert d["files"]["master"]["path_relative_to_formal_root"] == "master.csv" and len(d["files"]["master"]["sha256"]) == 64
    assert len(list((out / "履歴").glob("*.json"))) == 1
    assert not any(p.suffix == ".csv" for p in out.rglob("*"))          # 写しは置かない


def test_write_is_noop_when_unchanged_and_appends_when_changed(tmp_path):
    fr, files = make(tmp_path); out = tmp_path / "out"
    run(fr, files, out, "--write", "--approval-ref", "X-1")
    assert run(fr, files, out, "--write", "--approval-ref", "X-2") == 0
    assert len(list((out / "履歴").glob("*.json"))) == 1                   # 変更なし → 履歴は増えない
    files["master"].write_text("changed", encoding="utf-8")
    assert run(fr, files, out, "--write", "--approval-ref", "X-3", "--now", "2026-12-02T10:00:00+09:00") == 0
    assert len(list((out / "履歴").glob("*.json"))) == 2                   # 変更あり → 履歴に追記（既存は残る）


def test_check_detects_mismatch(tmp_path):
    fr, files = make(tmp_path); out = tmp_path / "out"
    assert run(fr, files, out, "--check") == 1                             # 無い
    run(fr, files, out, "--write", "--approval-ref", "X-1")
    assert run(fr, files, out, "--check") == 0
    files["gate"].write_text("new", encoding="utf-8")
    assert run(fr, files, out, "--check") == 1
