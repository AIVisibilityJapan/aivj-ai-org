import importlib.util
from pathlib import Path

SC = next(q / "scripts" / "aiv_assert_current.py" for q in Path(__file__).resolve().parents if (q / "scripts" / "aiv_assert_current.py").is_file())
spec = importlib.util.spec_from_file_location("aiv_assert_current", SC)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def mk(d: Path, name: str, text: str) -> Path:
    p = d / name
    p.write_text(text, encoding="utf-8")
    return p


def current_of(d: Path):
    return {"master": mk(d, "cur_master.csv", "M2"), "alias": mk(d, "cur_alias.csv", "A2"), "relation": mk(d, "cur_rel.csv", "R2"),
            "selector": mk(d, "cur_sel.csv", "S2"), "gate": mk(d, "cur_gate.csv", "G2")}


def test_same_content_is_current_even_if_name_differs(tmp_path):
    cur = current_of(tmp_path)
    copy = tmp_path / "copy"; copy.mkdir()
    f = mk(copy, "common_tourism_asset_master_v1_1_99.csv", "M2")
    res = m.compare(cur, [f])
    assert res[0][2] == "CURRENT" and res[0][1] == "master"


def test_old_content_is_stale_even_if_name_looks_new(tmp_path):
    cur = current_of(tmp_path)
    copy = tmp_path / "copy"; copy.mkdir()
    f = mk(copy, "common_tourism_asset_master_v9_9_99.csv", "M1")
    assert m.compare(cur, [f])[0][2] == "STALE"


def test_gate_version_name_does_not_matter(tmp_path):
    cur = current_of(tmp_path)
    copy = tmp_path / "copy"; copy.mkdir()
    f = mk(copy, "gate_municipality_status_v1_1_25.csv", "G2")
    assert m.compare(cur, [f])[0][2] == "CURRENT"


def test_unrelated_file_is_not_ledger(tmp_path):
    cur = current_of(tmp_path)
    f = mk(tmp_path, "memo.txt", "x")
    assert m.compare(cur, [f])[0][2] == "NOT_LEDGER"


def test_collect_directory_only_picks_ledger_files(tmp_path):
    d = tmp_path / "d"; d.mkdir()
    mk(d, "common_tourism_asset_alias_v1.csv", "A2"); mk(d, "readme.txt", "x"); mk(d, "diagnostic_selector_v1.csv", "S1")
    got = [p.name for p in m.collect([d])]
    assert got == ["common_tourism_asset_alias_v1.csv", "diagnostic_selector_v1.csv"]


def test_main_exit_codes(tmp_path, monkeypatch, capsys):
    cur = current_of(tmp_path)
    monkeypatch.setattr(m, "load_resolver", lambda: (lambda fr: (cur, {"selector": "x", "common_asset": "x", "alias": "x", "gate": "x"})))
    ok = tmp_path / "ok"; ok.mkdir(); mk(ok, "gate_municipality_status_a.csv", "G2")
    bad = tmp_path / "bad"; bad.mkdir(); mk(bad, "gate_municipality_status_b.csv", "G1")
    empty = tmp_path / "empty"; empty.mkdir()
    assert m.main(["--formal-root", str(tmp_path), str(ok)]) == 0
    assert m.main(["--formal-root", str(tmp_path), str(bad)]) == 1
    assert m.main(["--formal-root", str(tmp_path), str(empty)]) == 0
    assert m.main(["--formal-root", str(tmp_path), str(ok), str(bad)]) == 1
