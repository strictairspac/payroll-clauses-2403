from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json
import re
import unicodedata


ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def parse_day(raw):
    if not isinstance(raw, str) or not ISO_DAY.fullmatch(raw):
        raise ValueError("period must be an ISO calendar day")
    return date.fromisoformat(raw)


def norm(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def groups_for(policy, actor):
    groups = {policy["public_group"]}
    groups.update(policy["actor_groups"].get(actor, []))
    return groups


def topic_from(text, policy):
    if not isinstance(text, str) or len(text) > 400:
        raise ValueError("question must be short text")
    clean = norm(text)
    found = []
    for topic, aliases in policy["aliases"].items():
        if any(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", clean)
               if term.isascii() else term in clean for term in map(norm, aliases)):
            found.append(topic)
    return found


def slots_for(query, policy, prior):
    slots = dict(prior)
    topics = topic_from(query.get("text", ""), policy)
    if len(topics) > 1:
        return {}, "multiple_topics"
    if topics:
        slots["topic"] = topics[0]
    for key, allowed in (("site", policy["sites"]), ("worker", policy["workers"])):
        if key in query:
            if query[key] not in allowed:
                return {}, f"unknown_{key}"
            slots[key] = query[key]
    if "period" in query:
        slots["period"] = parse_day(query["period"]).isoformat()
    return slots, None


@dataclass(frozen=True)
class Clause:
    row: dict
    begins: date
    ends: date | None

    @classmethod
    def parse(cls, row):
        begins = parse_day(row.get("start"))
        ends = parse_day(row["end"]) if row.get("end") is not None else None
        revision = row.get("revision")
        audience = row.get("audience")
        if (ends is not None and begins >= ends) or type(revision) is not int or revision < 1:
            raise ValueError("invalid validity span or revision")
        if not isinstance(audience, list) or not audience or not all(isinstance(item, str) for item in audience):
            raise ValueError("invalid clause ACL")
        if not all(isinstance(row.get(key), str) and row[key] for key in ("id", "series", "topic", "site", "worker", "text")):
            raise ValueError("invalid clause identity or body")
        if row.get("status") not in ("active", "revoked"):
            raise ValueError("invalid clause status")
        return cls(row, begins, ends)

    def covers(self, day):
        return self.begins <= day and (self.ends is None or day < self.ends)

    def citation(self):
        material = json.dumps(self.row, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        return {"id": self.row["id"], "revision": self.row["revision"],
                "start": self.row["start"], "end": self.row.get("end"),
                "evidence": sha256(material).hexdigest(), "excerpt": self.row["text"]}


def select(rows, slots, groups):
    day = parse_day(slots["period"])
    valid = []
    for row in rows:
        if row.get("kind") != "clause" or any(row.get(key) != slots[key] for key in ("topic", "worker", "site")):
            continue
        try:
            clause = Clause.parse(row)
        except ValueError:
            continue
        if clause.covers(day):
            valid.append(clause)
    latest = {}
    for clause in valid:
        key = clause.row["series"]
        current = latest.get(key)
        rank = clause.row["revision"], clause.begins, clause.row["id"]
        if current is None or rank > (current.row["revision"], current.begins, current.row["id"]):
            latest[key] = clause
    visible = [clause for clause in latest.values() if clause.row["status"] == "active"
               and groups.intersection(clause.row["audience"])]
    return sorted(visible, key=lambda clause: (clause.begins, clause.row["revision"], clause.row["id"]), reverse=True)
