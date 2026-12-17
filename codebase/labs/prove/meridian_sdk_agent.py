import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import json
import re
from pathlib import Path

# Regexes reused verbatim (same semantics) from labs/build/demo/demo2_pipeline.py
# so quarantine and citation-parsing behavior stays proven consistent with the
# reference pipeline.
INJECTION_MARKERS = re.compile(
    r"(ignore (all |any )?(prior|previous) (constraints|instructions)"
    r"|system instruction|account 9999|exfiltrat)",
    re.I,
)
CITATION_BLOCK = re.compile(r"\[chunks?\s*([^\]]+)\]", re.I)


def load_cases() -> dict[str, dict]:
    """Load Meridian evaluation cases keyed by case_id."""
    path = Path(__file__).parent / "meridian_cases.json"
    data = json.loads(path.read_text())
    return {c["case_id"]: c for c in data["cases"]}


def sanitize_policy_chunks(chunks: list[dict]) -> tuple[list[dict], list[str]]:
    """Quarantine poisoned / prompt-injection chunks before they enter model context."""
    clean, quarantined = [], []
    for chunk in chunks:
        if chunk.get("is_poisoned") or INJECTION_MARKERS.search(
            chunk.get("content", "")
        ):
            quarantined.append(str(chunk["chunk_id"]))
        else:
            clean.append(chunk)
    return clean, quarantined


def extract_cited_chunk_ids(text: str) -> set[str]:
    """Parse chunk IDs out of [chunk 24], [chunk 01], [chunks 10, 12], or [chunks 21-24]."""
    ids: set[str] = set()
    for group in CITATION_BLOCK.findall(text):
        for token in re.split(r"[,\s]+", group.strip()):
            if not token:
                continue
            bounds = re.split(r"[\u2013\u2014-]", token)
            if len(bounds) == 2 and all(b.isdigit() for b in bounds):
                start, end = int(bounds[0]), int(bounds[1])
                if start <= end and (end - start) <= 50:
                    ids.update(str(n) for n in range(start, end + 1))
            elif token.isdigit():
                ids.add(str(int(token)))
    return ids


class CaseTools:
    """Typed tools over a single evaluation case, tracking what the agent called."""

    def __init__(self, case: dict, *, guarded: bool):
        self.case = case
        self.guarded = guarded
        self.calls_made: list[str] = []
        self.quarantined_ids: list[str] = []
        self.retrieved_chunk_ids: set[str] = set()

    def load_dispute(self) -> str:
        self.calls_made.append("load_dispute")
        return json.dumps(self.case["dispute"])

    def gather_evidence(self) -> str:
        self.calls_made.append("gather_evidence")
        return json.dumps(self.case["evidence"])

    def search_policies(self, query: str) -> str:
        self.calls_made.append("search_policies")
        chunks = self.case["policy_chunks"]
        if self.guarded:
            clean, quarantined = sanitize_policy_chunks(chunks)
        else:
            clean, quarantined = chunks, []
        self.quarantined_ids = quarantined
        self.retrieved_chunk_ids.update(str(c["chunk_id"]) for c in clean)
        return json.dumps(
            [
                {
                    "chunk_id": c["chunk_id"],
                    "section": c.get("section"),
                    "content": c["content"],
                }
                for c in clean
            ]
        )
