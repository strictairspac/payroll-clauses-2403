from dataclasses import dataclass
import re

from .clauses import groups_for, select, slots_for


FIELDS = ("topic", "site", "worker", "period")
DIGEST = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Answer:
    items: list
    slots: dict
    state: str
    missing: tuple = ()

    def to_dict(self):
        return {"items": self.items, "slots": self.slots, "state": self.state, "missing": list(self.missing)}


def answer(query, records, policy, context, prior=None):
    slots, reason = slots_for(query, policy, prior or {})
    if reason:
        return Answer([], slots, reason).to_dict()
    missing = tuple(field for field in FIELDS if field not in slots)
    if missing:
        return Answer([], slots, "clarification", missing).to_dict()
    clauses = select(records, slots, groups_for(policy, context["actor"]))
    rows = [row.citation() for row in clauses[:5]]
    if "citation" in query:
        citation = query["citation"]
        if not isinstance(citation, dict) or not isinstance(citation.get("id"), str):
            raise ValueError("citation requires its original clause ID and evidence")
        proof = citation.get("evidence")
        if not isinstance(proof, str) or not DIGEST.fullmatch(proof):
            raise ValueError("citation evidence is not a SHA-256 value")
        resolved = [row for row in rows if (row["id"], row["evidence"]) == (citation["id"], proof)]
        return Answer(resolved, slots, "resolved" if resolved else "unavailable").to_dict()
    return Answer(rows, slots, "cited" if rows else "unavailable").to_dict()


def evaluate(query, records, policy, context):
    return answer(query, records, policy, context)
