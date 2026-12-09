from copy import deepcopy
from unittest import TestCase

from app.domain.contracts import DEMOS, LOOKUP, POLICY, RECORDS
from app.domain.engine import evaluate
from app.domain.workflow import apply


class PayrollDialogueTests(TestCase):
    def setUp(self):
        self.records = deepcopy(RECORDS)
        self.context = {"actor": "demo-viewer", "role": "viewer", "generation": 1}

    def query(self, raw, actor="demo-viewer"):
        return evaluate(raw, self.records, POLICY, {**self.context, "actor": actor})

    def write(self, command, payload, actor="demo-viewer"):
        output = apply(command, payload, self.records, POLICY, {**self.context, "actor": actor})
        changes = {row["id"]: row for row in output.get("changes", [])}
        self.records = [changes.pop(row["id"], row) for row in self.records] + list(changes.values())
        self.context["generation"] += bool(output.get("changes"))
        return output["response"]

    def test_examples_and_half_open_agreement_period(self):
        for sample, expected in DEMOS:
            self.assertEqual(next(iter(self.query(sample)["items"]), {}).get("id"), expected)
        self.assertEqual(self.query({**LOOKUP, "period": "2026-11-01"})["items"][0]["id"], "NS-E-02")

    def test_query_intent_ambiguity_does_not_quote_either_clause(self):
        result = self.query({**LOOKUP, "text": "夜班 交通补贴"})
        self.assertEqual((result["state"], result["items"]), ("multiple_topics", []))

    def test_role_and_claimed_acl_cannot_extend_actor_groups(self):
        result = self.query({**LOOKUP, "groups": ["payroll-review"], "actor": "payroll-auditor"})
        self.assertEqual([row["id"] for row in result["items"]], ["NS-E-02"])
        reviewer = self.query(LOOKUP, "payroll-auditor")
        self.assertEqual({row["id"] for row in reviewer["items"]}, {"NS-E-02", "NS-E-D01"})

    def test_citation_cannot_be_resolved_by_actor_without_acl(self):
        private = next(row for row in self.query(LOOKUP, "payroll-auditor")["items"] if row["id"] == "NS-E-D01")
        self.assertEqual(self.query({**LOOKUP, "citation": private})["state"], "unavailable")
        self.assertEqual(self.query({**LOOKUP, "citation": private}, "payroll-auditor")["state"], "resolved")

    def test_dialogue_slots_are_actor_scoped_and_turn_ordered(self):
        first = {"session": "case-31", "turn": 1, "query": {"text": "夜班", "site": "east"}}
        self.assertEqual(set(self.write("dialogue_turn", first)["missing"]), {"worker", "period"})
        second = {"session": "case-31", "turn": 2, "query": {"worker": "regular", "period": "2026-11-02"}}
        with self.assertRaisesRegex(ValueError, "follow"):
            self.write("dialogue_turn", second, "another-employee")
        self.assertEqual(self.write("dialogue_turn", second)["items"][0]["id"], "NS-E-02")

    def test_revoked_revision_is_unavailable_in_later_turn_and_reference(self):
        base = self.query(LOOKUP)["items"][0]
        self.write("dialogue_turn", {"session": "active", "turn": 1, "query": LOOKUP})
        self.write("revoke_clause", {"id": base["id"], "revision": 2, "reason": "校正"})
        next_turn = self.write("dialogue_turn", {"session": "active", "turn": 2, "query": {"citation": base}})
        self.assertEqual(next_turn["state"], "unavailable")
        self.assertEqual(next_turn["items"], [])

    def test_replace_keeps_old_period_and_new_period_picks_successor(self):
        original = self.query(LOOKUP)["items"][0]
        output = self.write("replace_clause", {"id": original["id"], "revision": 2,
                                               "start": "2026-12-01", "text": "夜班凭月底交接条核发。"})
        self.assertEqual(self.query(LOOKUP)["items"][0]["id"], "NS-E-02")
        later = {**LOOKUP, "period": "2026-12-01"}
        self.assertEqual(self.query(later)["items"][0]["id"], output["successor"])
        self.assertEqual(self.query({**later, "citation": original})["state"], "unavailable")

    def test_dirty_interval_is_ignored_and_malformed_query_rejected(self):
        self.records.append({**self.records[1], "id": "BAD", "revision": 99, "start": "2026-02-30"})
        self.assertEqual(self.query(LOOKUP)["items"][0]["id"], "NS-E-02")
        with self.assertRaises(ValueError):
            self.query({**LOOKUP, "period": "2026-1101"})

    def test_acl_change_does_not_fall_back_to_older_public_revision(self):
        overlapping = {**self.records[1], "id": "RESTRICTED", "revision": 3, "audience": ["payroll-review"]}
        self.records.append(overlapping)
        self.assertEqual(self.query(LOOKUP)["items"], [])
