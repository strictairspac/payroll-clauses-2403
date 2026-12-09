from hashlib import sha256
import json
import re

from .clauses import Clause, parse_day
from .engine import answer


SESSION = re.compile(r"[a-zA-Z0-9_-]{1,40}")


def dialogue(payload, records, policy, context):
    session = payload.get("session")
    turn = payload.get("turn")
    query = payload.get("query")
    if not isinstance(session, str) or not SESSION.fullmatch(session) or not isinstance(query, dict):
        raise ValueError("a session ID and query object are required")
    if type(turn) is not int or not 1 <= turn <= policy["session_limit"]:
        raise ValueError("invalid session turn")
    identity = json.dumps([context["actor"], session], ensure_ascii=False).encode()
    session_id = "conversation-" + sha256(identity).hexdigest()[:40]
    prior = next((row for row in records if row["id"] == session_id and row.get("kind") == "session"), None)
    if turn != (prior["turn"] + 1 if prior else 1):
        raise ValueError("turn must follow the latest saved dialogue turn")
    previous_slots = prior["slots"] if prior else {}
    result = answer(query, records, policy, context, previous_slots)
    return {"changes": [{"id": session_id, "kind": "session", "turn": turn,
                         "actor": context["actor"], "slots": result["slots"],
                         "as_of_generation": context["generation"]}],
            "response": {**result, "turn": turn, "answer_generation": context["generation"]}}


def target_clause(payload, records):
    record = next((row for row in records if row.get("kind") == "clause" and row.get("id") == payload.get("id")), None)
    if record is None:
        raise ValueError("clause unavailable")
    if payload.get("revision") != record["revision"] or type(payload.get("revision")) is not int:
        raise ValueError("expected revision differs from the clause")
    return Clause.parse(record)


def replace(payload, records):
    clause = target_clause(payload, records)
    row = clause.row
    if row["status"] != "active" or clause.ends is not None:
        raise ValueError("only active open-ended clauses may be replaced")
    start = parse_day(payload.get("start"))
    if start <= clause.begins:
        raise ValueError("successor must start after the current clause")
    if any(record.get("series") == row["series"] and type(record.get("revision")) is int
           and record["revision"] > row["revision"] for record in records):
        raise ValueError("late replacement would overlap another revision")
    excerpt = payload.get("text")
    if not isinstance(excerpt, str) or not excerpt.strip() or len(excerpt) > 1400:
        raise ValueError("a replacement excerpt is required")
    edition = row["revision"] + 1
    new_id = "clause-" + sha256(f"{row['series']}:{edition}".encode()).hexdigest()[:30]
    if any(record["id"] == new_id for record in records):
        raise ValueError("successor identifier already exists")
    new = {**row, "id": new_id, "revision": edition, "start": start.isoformat(), "text": excerpt.strip()}
    old = {**row, "end": start.isoformat()}
    return {"changes": [old, new], "response": {"prior": row["id"], "successor": new_id,
                                                 "effective": start.isoformat(), "revision": edition}}


def apply(command, payload, records, policy, context):
    if command == "dialogue_turn":
        return dialogue(payload, records, policy, context)
    if command == "replace_clause":
        return replace(payload, records)
    if command == "revoke_clause":
        target = target_clause(payload, records).row
        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason.strip() or len(reason) > 240:
            raise ValueError("a revocation reason is required")
        change = {**target, "status": "revoked", "withdrawal_reason": reason.strip()}
        return {"changes": [] if target["status"] == "revoked" else [change],
                "response": {"id": target["id"], "status": "revoked"}}
    raise ValueError("unknown payroll guidance operation")
