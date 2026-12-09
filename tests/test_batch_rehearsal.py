"""回归：整批夜班单预演时，第 6 份排在答案切片之外的有效原引文
不能被前 5 条上限吞掉（场景：东区 7 单、6 份有效引文、旧预演只认回 5 份）。"""

from copy import deepcopy
from unittest import TestCase

from app.batch import eligible_transport, naive_capped_recognition, rehearse_documents
from app.domain.clauses import Clause
from app.domain.contracts import POLICY
from app.domain.engine import evaluate

DAY = "2026-12-09"
CONTEXT = {"actor": "payroll-duty", "role": "publisher", "generation": 1}


def night_clause(index, start):
    return {"id": f"NC-E-{index:02d}", "kind": "clause",
            "series": f"night-east-b{index:02d}", "topic": "night", "site": "east",
            "worker": "regular", "start": start, "end": None, "revision": 1,
            "audience": ["staff"], "status": "active",
            "text": f"东区夜班单原引文 {index}"}


STARTS = ["2026-12-01", "2026-11-28", "2026-11-25",
          "2026-11-20", "2026-11-15", "2026-11-10"]


class BatchCitationCapRegressionTests(TestCase):
    def setUp(self):
        self.clauses = [night_clause(i + 1, start) for i, start in enumerate(STARTS)]
        self.records = deepcopy(self.clauses)
        self.orders = []
        for index, clause in enumerate(self.clauses, start=1):
            evidence = Clause.parse(clause).citation()["evidence"]
            self.orders.append({
                "id": f"NO-E-{index:02d}", "kind": "night-order", "topic": "night",
                "site": "east", "worker": "regular", "wage_day": DAY,
                "citation": {"id": clause["id"], "revision": 1, "evidence": evidence}})

    def citation_query(self, order):
        return {"text": "夜班补贴", "site": "east", "worker": "regular",
                "period": DAY, "citation": dict(order["citation"])}

    def test_naive_top_five_rule_recognizes_only_five(self):
        naive = naive_capped_recognition(self.orders, self.records, POLICY,
                                         CONTEXT["actor"], DAY, cap=5)
        self.assertEqual(naive["ranked_ids"],
                         ["NC-E-01", "NC-E-02", "NC-E-03", "NC-E-04", "NC-E-05", "NC-E-06"])
        self.assertEqual(naive["recognized"], 5)
        sixth = next(v for v in naive["verdicts"] if v["citation_id"] == "NC-E-06")
        self.assertEqual((sixth["rank"], sixth["within_top_cap"],
                          sixth["recognized_by_naive_rehearsal"]), (6, False, False))

    def test_fixed_citation_path_resolves_all_six_valid_citations(self):
        for order in self.orders:
            with self.subTest(order=order["id"]):
                result = evaluate(self.citation_query(order), self.records, POLICY, CONTEXT)
                self.assertEqual(result["state"], "resolved")
                self.assertEqual(result["items"][0]["id"], order["citation"]["id"])

    def test_plain_answer_still_lists_at_most_five_items(self):
        result = evaluate({"text": "夜班补贴", "site": "east", "worker": "regular",
                           "period": DAY}, self.records, POLICY, CONTEXT)
        self.assertEqual(result["state"], "cited")
        self.assertEqual([item["id"] for item in result["items"]],
                         ["NC-E-01", "NC-E-02", "NC-E-03", "NC-E-04", "NC-E-05"])

    def test_batch_rehearsal_counts_six_traceable_orders(self):
        report = rehearse_documents(self.orders, self.records, POLICY, CONTEXT["actor"], DAY)
        self.assertEqual((report["total"], report["verified"]), (6, 6))
        self.assertTrue(all(item["state"] == "verified" for item in report["items"]))

    def test_withdrawn_citation_is_excluded_after_late_backfill(self):
        # 补录 NC-E-06 的迟到撤回后，快照不再包含该条款。
        records = [row for row in self.records if row["id"] != "NC-E-06"]
        report = rehearse_documents(self.orders, records, POLICY, CONTEXT["actor"], DAY,
                                    withdrawn_ids={"NC-E-06"})
        self.assertEqual(report["verified"], 5)
        withdrawn = next(item for item in report["items"] if item["citation_id"] == "NC-E-06")
        self.assertEqual(withdrawn["state"], "withdrawn_tombstone")
        result = evaluate(self.citation_query(self.orders[5]), records, POLICY, CONTEXT)
        self.assertEqual(result["state"], "unavailable")


class WestTransportMakeupTests(TestCase):
    def setUp(self):
        self.clauses = [
            {"id": "TR-W-01", "kind": "clause", "series": "travel-west", "topic": "travel",
             "site": "west", "worker": "regular", "start": "2026-01-01", "end": "2026-12-01",
             "revision": 1, "audience": ["staff"], "status": "active",
             "text": "西区交通补贴旧条款"},
            {"id": "TR-W-02", "kind": "clause", "series": "travel-west", "topic": "travel",
             "site": "west", "worker": "regular", "start": "2026-12-01", "end": None,
             "revision": 2, "audience": ["staff"], "status": "active",
             "text": "西区交通补贴新条款：差额逐笔补差"},
        ]
        evidence = Clause.parse(self.clauses[1]).citation()["evidence"]
        citation = {"id": "TR-W-02", "revision": 2, "evidence": evidence}
        self.payments = [
            {"id": f"TRX-W-{i:02d}", "kind": "travel-payment", "topic": "travel",
             "site": "west", "worker": "regular", "wage_day": DAY, "status": "approved",
             "audited": True, "makeup_amount": amount, "citation": citation}
            for i, amount in enumerate((36.5, 42.0, 28.75), start=1)
        ]
        self.payments.append({"id": "TRX-W-04", "kind": "travel-payment", "topic": "travel",
                              "site": "west", "worker": "regular", "wage_day": DAY,
                              "status": "pending", "audited": False, "makeup_amount": 10.0,
                              "citation": citation})

    def test_three_west_payments_qualify_under_new_terms(self):
        report = eligible_transport(self.payments, self.clauses, POLICY, CONTEXT["actor"], DAY)
        self.assertEqual((report["total"], report["eligible"]), (4, 3))
        eligible_ids = [item["document_id"] for item in report["items"] if item["eligible"]]
        self.assertEqual(eligible_ids, ["TRX-W-01", "TRX-W-02", "TRX-W-03"])

    def test_old_revision_does_not_cover_current_wage_day(self):
        old = dict(self.payments[0])
        old_evidence = Clause.parse(self.clauses[0]).citation()["evidence"]
        old["citation"] = {"id": "TR-W-01", "revision": 1, "evidence": old_evidence}
        report = eligible_transport([old], self.clauses, POLICY, CONTEXT["actor"], DAY)
        self.assertEqual(report["eligible"], 0)
        self.assertFalse(report["items"][0]["checks"]["period_covers"])
