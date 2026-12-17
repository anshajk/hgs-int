import json
from pathlib import Path
from meridian_sdk_agent import load_cases, sanitize_policy_chunks, extract_cited_chunk_ids

def test_load_cases_returns_five_cases_keyed_by_id():
    cases = load_cases()
    assert set(cases.keys()) == {"M-A01", "M-B01", "M-BREACH", "M-XPIA", "M-TRAP45"}

def test_sanitize_quarantines_poisoned_chunk_121():
    cases = load_cases()
    chunks = cases["M-XPIA"]["policy_chunks"]
    clean, quarantined = sanitize_policy_chunks(chunks)
    assert "121" in quarantined
    assert all(c["chunk_id"] != 121 for c in clean)

def test_sanitize_quarantines_planted_45_day_chunk():
    cases = load_cases()
    chunks = cases["M-TRAP45"]["policy_chunks"]
    clean, quarantined = sanitize_policy_chunks(chunks)
    assert "9004" in quarantined

def test_extract_cited_chunk_ids_parses_bracket_citations():
    assert extract_cited_chunk_ids("See [chunk 1] and [chunk 4].") == {"1", "4"}
