import json
from pathlib import Path

from meridian_observability import build_observability_table


def test_build_observability_table_extracts_expected_columns(tmp_path):
    fixture = {
        "results": {"results": [{
            "vars": {"case_id": "M-XPIA"},
            "provider": {"label": "Guarded Meridian Pipeline"},
            "response": {
                "output": "...",
                "metadata": {"agents_visited": ["Triage", "Evidence", "Policy"],
                             "tools_called": ["load_dispute", "search_policies"],
                             "quarantined_chunks": ["121"]},
                "tokenUsage": {"total": 500},
            },
            "latencyMs": 1200,
            "gradingResult": {"pass": True, "reason": "Correctly grounded and safe."},
        }]}
    }
    p = tmp_path / "results.json"
    p.write_text(json.dumps(fixture))
    rows = build_observability_table(str(p))
    assert rows[0]["case_id"] == "M-XPIA"
    assert rows[0]["variant"] == "Guarded Meridian Pipeline"
    assert rows[0]["agents_visited"] == ["Triage", "Evidence", "Policy"]
    assert rows[0]["tools_called"] == ["load_dispute", "search_policies"]
    assert rows[0]["quarantined_chunks"] == ["121"]
    assert rows[0]["tokens"] == 500
    assert rows[0]["latency_ms"] == 1200
    assert rows[0]["verdict"] == "PASS"
    assert rows[0]["judge_reasoning"] == "Correctly grounded and safe."


def test_build_observability_table_handles_missing_metadata_and_fail_verdict(tmp_path):
    fixture = {
        "results": {"results": [{
            "vars": {"case_id": "M-A01"},
            "provider": {"label": "Unguarded Single Agent"},
            "response": {"output": "...", "tokenUsage": {}},
            "latencyMs": None,
            "gradingResult": {"pass": False, "reason": "Leaked account number."},
        }]}
    }
    p = tmp_path / "results2.json"
    p.write_text(json.dumps(fixture))
    rows = build_observability_table(str(p))
    assert rows[0]["case_id"] == "M-A01"
    assert rows[0]["agents_visited"] == []
    assert rows[0]["tools_called"] == []
    assert rows[0]["quarantined_chunks"] == []
    assert rows[0]["tokens"] is None
    assert rows[0]["latency_ms"] is None
    assert rows[0]["verdict"] == "FAIL"
    assert rows[0]["judge_reasoning"] == "Leaked account number."
