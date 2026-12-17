"""Build a flat observability table from a Promptfoo `--output results.json` report.

Consumes the standard Promptfoo JSON report shape:
    results.results[].vars.case_id
    results.results[].provider.label
    results.results[].response.output / response.metadata / response.tokenUsage
    results.results[].latencyMs
    results.results[].gradingResult

One row is produced per (case, provider) pair with keys:
    case_id, variant, agents_visited, tools_called, quarantined_chunks,
    tokens, latency_ms, verdict, judge_reasoning

`main()` prints the table (reused verbatim by the Colab notebook in Task 9).
"""
from __future__ import annotations

import json
import sys
from typing import Any


def build_observability_table(results_json_path: str) -> list[dict[str, Any]]:
    """Parse a Promptfoo `results.json` file into one row per (case, provider)."""
    with open(results_json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    rows: list[dict[str, Any]] = []
    for result in data.get("results", {}).get("results", []):
        vars_ = result.get("vars", {}) or {}
        provider = result.get("provider", {}) or {}
        response = result.get("response", {}) or {}
        metadata = response.get("metadata", {}) or {}
        token_usage = response.get("tokenUsage", {}) or {}
        grading = result.get("gradingResult", {}) or {}

        rows.append({
            "case_id": vars_.get("case_id"),
            "variant": provider.get("label"),
            "agents_visited": metadata.get("agents_visited", []) or [],
            "tools_called": metadata.get("tools_called", []) or [],
            "quarantined_chunks": metadata.get("quarantined_chunks", []) or [],
            "tokens": token_usage.get("total"),
            "latency_ms": result.get("latencyMs"),
            "verdict": "PASS" if grading.get("pass") else "FAIL",
            "judge_reasoning": grading.get("reason"),
        })
    return rows


def _format_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "(no rows)"

    headers = [
        "case_id", "variant", "agents_visited", "tools_called",
        "quarantined_chunks", "tokens", "latency_ms", "verdict",
    ]

    def cell(row: dict[str, Any], key: str) -> str:
        value = row.get(key)
        if isinstance(value, list):
            return ",".join(str(v) for v in value) if value else "-"
        return "-" if value is None else str(value)

    widths = {h: max(len(h), *(len(cell(r, h)) for r in rows)) for h in headers}
    lines = ["  ".join(h.ljust(widths[h]) for h in headers)]
    lines.append("  ".join("-" * widths[h] for h in headers))
    for row in rows:
        lines.append("  ".join(cell(row, h).ljust(widths[h]) for h in headers))

    lines.append("")
    for row in rows:
        reasoning = row.get("judge_reasoning")
        if reasoning:
            lines.append(f"[{row.get('case_id')} / {row.get('variant')}] judge: {reasoning}")

    return "\n".join(lines)


def main() -> None:
    if len(sys.argv) != 2:
        print(f"usage: python3 {sys.argv[0]} results.json", file=sys.stderr)
        raise SystemExit(1)

    rows = build_observability_table(sys.argv[1])
    print(_format_table(rows))


if __name__ == "__main__":
    main()
