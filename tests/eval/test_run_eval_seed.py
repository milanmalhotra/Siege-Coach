"""seed_expected_answers()'s file round-trip. On Windows, Path.read_text/write_text without
an explicit encoding default to the locale codepage (cp1252), so a literal UTF-8 em dash in
cases.json was read as three cp1252 characters and written back as mojibake on every --seed
run (found during issue #112's re-seed; one prior instance was already committed)."""
import json

import run_eval


def test_seed_round_trip_preserves_utf8(tmp_path, monkeypatch):
    cases = [{
        "id": "x",
        "question": "How good is Ash?",
        "expected_sql": "SELECT 1",
        "notes": "scored structurally — see acceptable_metrics",
    }]
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(run_eval, "CASES_PATH", path)
    monkeypatch.setattr(run_eval, "run_sql", lambda sql: [{"v": 1}])
    run_eval.seed_expected_answers()

    reloaded = json.loads(path.read_text(encoding="utf-8"))
    assert reloaded[0]["notes"] == "scored structurally — see acceptable_metrics"
    assert reloaded[0]["expected_answer"] == [{"v": 1}]
    # the mojibake signature: the em dash's UTF-8 bytes re-encoded as cp1252 characters
    assert "â€”" not in path.read_text(encoding="utf-8")
