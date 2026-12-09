"""Solo-BingwuYear-11 场景：东区 7 份夜班单整批预演 + 西区 3 笔交通补差。

时间线（与值班交接单一致）：
  1. 全新 SQLite 库并 seed 基础协议目录（generation 1）。
  2. 导入今晚整批草稿：7 张东区夜班单及其 7 条原引文条款、
     西区交通旧/新条款 TR-W-01/02、3 笔西区交通补差。
  3. 用修复前的“前 5 条上限”规则复现“6 份有效引文只认回 5 份”。
  4. 对旧稿取 preview 确认（旧 preview_checksum / high_water / checksum）。
  5. 补录迟到的 NC-E-07 撤回记录（withdrawn=true，sequence=2）。
  6. 用旧稿确认发起 publish，必须被 CAS 拒绝（409 Draft changed after preview）。
  7. 在补录后的同一稿上一次性取快照，计算夜班单数与交通补差笔数，
     并重新 preview，断言两个数与 preview/发布坐标同稿。
  8. 用新稿确认 + require_match 正式发布整批协议（generation 2）。
  9. 回查在线发布结果、游标变更页与审计事件，写出 task/result.json。

用法（在仓库根目录）：
  python3 -m task.run_scenario --reset
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 支持 `python3 task/run_scenario.py` 直接运行
    sys.path.insert(0, str(ROOT))

from app.access import Actor
from app.batch import eligible_transport, naive_capped_recognition, rehearse_documents
from app.domain.clauses import Clause
from app.domain.engine import evaluate
from app.errors import Conflict
from app.policies import get as get_policy
from app import deltas as deltas_mod
from app import inventory, journal, releases
from app.service import CatalogService

FIXTURE = ROOT / "task" / "fixtures" / "scenario.json"
RESULT_PATH = ROOT / "task" / "result.json"
DEFAULT_DB = ROOT / "data" / "night-batch.sqlite3"

PUBLISHER = Actor("payroll-duty", "publisher")
VIEWER = Actor("payroll-recheck", "viewer")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_fixture():
    with FIXTURE.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def evidence_for(clause_row):
    return Clause.parse(clause_row).citation()["evidence"]


def materialize(fixture):
    """把夹具中的 {id,revision} 引文引用补成带 evidence 的完整引用，
    并生成 preview/publish 共用的 examples（同一列表、同一顺序）。"""
    clauses = [dict(row) for row in fixture["clauses"]]
    evidence = {row["id"]: evidence_for(row) for row in clauses}

    orders = []
    for order in fixture["night_orders"]:
        row = dict(order)
        cite = dict(row["citation"])
        cite["evidence"] = evidence[cite["id"]]
        row["citation"] = cite
        orders.append(row)

    payments = []
    for payment in fixture["transport_payments"]:
        row = dict(payment)
        cite = dict(row["citation"])
        cite["evidence"] = evidence[cite["id"]]
        row["citation"] = cite
        payments.append(row)

    order_by_id = {row["id"]: row for row in orders}
    examples = []
    for spec in fixture["examples"]:
        if "query" in spec:
            examples.append([dict(spec["query"]), spec["expected"]])
        else:
            order = order_by_id[spec["citation_order"]]
            query = {"text": "夜班补贴", "site": "east", "worker": "regular",
                     "period": fixture["wage_day"], "citation": dict(order["citation"])}
            examples.append([query, spec["expected"]])

    return {"clauses": clauses, "orders": orders, "payments": payments,
            "examples": examples, "evidence": evidence}


def initial_events(material):
    events = []
    for row in [*material["clauses"], *material["orders"], *material["payments"]]:
        events.append({"id": row["id"], "sequence": 1, "record": dict(row)})
    return events


def snapshot_view(service):
    with service.store.transaction() as db:
        head = inventory.rows_at_head(db)
        high_water = inventory.change_number(db)
        checksum = inventory.snapshot_digest(head)
        withdrawn_ids = [row[0] for row in db.execute(
            "SELECT id FROM documents WHERE withdrawn=1 ORDER BY id")]
        policy_revision = releases.active(db)["revision"]
    return {"rows": [body for _, _, body in head], "ids": [key for key, _, _ in head],
            "high_water": high_water, "checksum": checksum,
            "withdrawn_ids": withdrawn_ids, "policy_revision": policy_revision}


def run(db_path: Path, reset: bool):
    started = now_iso()
    if reset:
        for suffix in ("", "-wal", "-shm"):
            target = Path(str(db_path) + suffix)
            if target.exists():
                target.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    fixture = load_fixture()
    material = materialize(fixture)
    day = fixture["wage_day"]
    result = {
        "batch_id": fixture["batch_id"],
        "title": fixture["title"],
        "started_at": started,
        "finished_at": None,
        "db_path": str(db_path.relative_to(ROOT)) if db_path.is_relative_to(ROOT) else str(db_path),
        "wage_day": day,
        "actor": {"name": PUBLISHER.name, "role": PUBLISHER.role},
        "answer": {"night_orders_traceable": None, "transport_makeup_count": None,
                   "recommendation": "publish"},
        "timeline": {},
    }
    timeline = result["timeline"]

    service = CatalogService(db_path)
    seed = service.seed()
    timeline["seed"] = {"created": seed["created"], "generation": seed["generation"],
                        "revision": seed["revision"], "checksum": seed["checksum"],
                        "high_water": seed["high_water"]}
    gen1 = seed["generation"]

    # 2) 导入今晚整批草稿（7 单 + 7 引文条款 + 西区新旧条款 + 3 笔交通）。
    ingest_result = service.edit(
        PUBLISHER, "ingest", {"events": initial_events(material)},
        key="batch-BATCH-EW-20261209-initial-v1")
    timeline["initial_ingest"] = ingest_result

    snap_v1 = snapshot_view(service)
    timeline["draft_before_withdrawal"] = {
        "high_water": snap_v1["high_water"], "checksum": snap_v1["checksum"],
        "document_count_head": len(snap_v1["rows"]),
        "withdrawn_ids": snap_v1["withdrawn_ids"]}

    # 3) 复现修复前规则：前 5 条上限导致第 6 份有效引文认不回。
    # 用只读事务取现行策略（seed 发布 revision 1 = POLICY）。
    with service.store.transaction() as db:
        policy_doc = get_policy(db, snap_v1["policy_revision"])
    naive = naive_capped_recognition(material["orders"], snap_v1["rows"], policy_doc,
                                     PUBLISHER.name, day, cap=fixture["naive_cap"])
    timeline["naive_capped_rehearsal"] = naive
    timeline["root_cause"] = {
        "symptom": "东区 7 单中 6 份原引文仍有效，旧预演规则只认回 5 份",
        "location": "app/domain/engine.py answer() 原引文回查曾只在 clauses[:5] 答案切片内匹配",
        "mechanism": "6 条同槽位有效引文按 (begin,revision,id) 排序后，NC-E-06 位列第 6，"
                     "超出前 5 条切片，其 citation 校验返回 unavailable",
        "fix": "app/domain/engine.py：普通答案仍只返回前 5 条；citation 回查改为遍历全部 "
               "select() 命中且可见的 citations",
        "regression_test": "tests/test_batch_rehearsal.py::BatchCitationCapRegressionTests",
    }

    # 4) 旧稿 preview 确认（补录撤回之前的稿）。
    old_preview = service.preview(PUBLISHER, {"examples": material["examples"]})
    timeline["old_preview_confirmation"] = {
        "generation": old_preview["generation"], "revision": old_preview["revision"],
        "high_water": old_preview["high_water"], "checksum": old_preview["checksum"],
        "preview_checksum": old_preview["preview_checksum"],
        "report_matched": old_preview["matched"], "report_total": old_preview["total"]}

    # 5) 期间补录迟到的撤回记录（NC-E-07 tombstone，sequence 2）。
    withdrawal = fixture["late_withdrawal"]
    withdrawal_row = next(row for row in material["clauses"] if row["id"] == withdrawal["id"])
    withdrawal_event = {"id": withdrawal["id"], "sequence": withdrawal["sequence"],
                        "withdrawn": True, "record": dict(withdrawal_row)}
    withdrawal_result = service.edit(
        PUBLISHER, "ingest", {"events": [withdrawal_event]},
        key=f"late-withdrawal-{withdrawal['id']}-seq{withdrawal['sequence']}")
    timeline["late_withdrawal_backfill"] = {
        "event": withdrawal, "ingest_result": withdrawal_result}

    # 6) 拿旧稿确认去发布：必须被 CAS 拒绝，证明旧稿发布确认已失效。
    stale_payload = {
        "revision": old_preview["revision"],
        "expected_generation": old_preview["generation"],
        "expected_high_water": old_preview["high_water"],
        "expected_checksum": old_preview["checksum"],
        "expected_preview_checksum": old_preview["preview_checksum"],
        "examples": material["examples"], "require_match": True,
    }
    stale_record = {"payload_coordinates": {
        "expected_generation": stale_payload["expected_generation"],
        "expected_high_water": stale_payload["expected_high_water"],
        "expected_checksum": stale_payload["expected_checksum"],
        "expected_preview_checksum": stale_payload["expected_preview_checksum"]}}
    try:
        service.edit(PUBLISHER, "publish", stale_payload, key="stale-confirmation-before-rerehearsal")
        stale_record["rejected"] = False
        stale_record["error"] = "旧确认竟然发布成功，CAS 失效未生效"
    except Conflict as error:
        stale_record["rejected"] = True
        stale_record["http_status"] = error.status
        stale_record["body"] = error.body()
    timeline["old_confirmation_invalidated"] = stale_record

    # 7) 同一稿上取一次快照，两个计数都来自这里。
    final_snap = snapshot_view(service)
    with service.store.transaction() as db:
        policy_doc = get_policy(db, final_snap["policy_revision"])
        active_release = releases.active(db)

    night = rehearse_documents(material["orders"], final_snap["rows"], policy_doc,
                                PUBLISHER.name, day, final_snap["withdrawn_ids"])
    transport = eligible_transport(material["payments"], final_snap["rows"], policy_doc,
                                   PUBLISHER.name, day, final_snap["withdrawn_ids"])

    # 经修复后的在线 answer() 路径逐单回查，作为独立交叉验证。
    ctx = {"actor": PUBLISHER.name, "role": PUBLISHER.role,
           "generation": active_release["generation"]}
    official = []
    for order in material["orders"]:
        query = {"text": "夜班补贴", "site": "east", "worker": "regular", "period": day,
                 "citation": dict(order["citation"])}
        outcome = evaluate(query, final_snap["rows"], policy_doc, ctx)
        official.append({"order_id": order["id"], "citation_id": order["citation"]["id"],
                         "state": outcome["state"],
                         "item_id": outcome["items"][0]["id"] if outcome["items"] else None})
    official_resolved = sum(item["state"] == "resolved" for item in official)

    new_preview = service.preview(PUBLISHER, {"examples": material["examples"]})
    same_draft = (
        new_preview["high_water"] == final_snap["high_water"]
        and new_preview["checksum"] == final_snap["checksum"]
    )
    timeline["final_draft"] = {
        "high_water": final_snap["high_water"], "checksum": final_snap["checksum"],
        "head_document_count": len(final_snap["rows"]),
        "withdrawn_ids": final_snap["withdrawn_ids"]}
    timeline["night_rehearsal"] = night
    timeline["transport_rehearsal"] = transport
    timeline["official_answer_path"] = {
        "resolved_orders": official_resolved, "verdicts": official,
        "nc_e_06_resolved": next(i for i in official if i["citation_id"] == "NC-E-06")["state"] == "resolved",
        "nc_e_07_unavailable": next(i for i in official if i["citation_id"] == "NC-E-07")["state"] == "unavailable"}
    timeline["final_preview_confirmation"] = {
        "generation": new_preview["generation"], "revision": new_preview["revision"],
        "high_water": new_preview["high_water"], "checksum": new_preview["checksum"],
        "preview_checksum": new_preview["preview_checksum"],
        "matched": new_preview["matched"], "total": new_preview["total"],
        "cases": new_preview["cases"]}
    timeline["same_draft_binding"] = {
        "night_count_source_checksum": final_snap["checksum"],
        "transport_count_source_checksum": final_snap["checksum"],
        "preview_checksum_coordinates": {"high_water": new_preview["high_water"],
                                         "checksum": new_preview["checksum"]},
        "coordinates_match": same_draft,
        "note": "夜班单数与交通笔数在同一次快照（同一 high_water/checksum）上计算，"
                "并由同稿 preview_checksum 签名绑定"}

    if not same_draft:
        raise RuntimeError("两个计数与最终 preview 未落在同一稿，停止发布")
    if night["verified"] != 6 or transport["eligible"] != 3 or official_resolved != 6:
        raise RuntimeError(
            f"计数与预期不符: night={night['verified']} transport={transport['eligible']} "
            f"official={official_resolved}")
    if new_preview["matched"] != new_preview["total"]:
        raise RuntimeError("最终 preview 样例未全部通过，不能 require_match 发布")

    # 8) 用新稿确认发布整批协议。
    publish_payload = {
        "revision": new_preview["revision"],
        "expected_generation": new_preview["generation"],
        "expected_high_water": new_preview["high_water"],
        "expected_checksum": new_preview["checksum"],
        "expected_preview_checksum": new_preview["preview_checksum"],
        "examples": material["examples"], "require_match": True,
    }
    publish_result = service.edit(
        PUBLISHER, "publish", publish_payload, key="publish-final-batch-20261209")
    timeline["publish"] = publish_result

    # 9) 发布后在线回查（走已发布 generation 的物化快照）。
    east_query = {"text": "夜班补贴", "site": "east", "worker": "regular", "period": day}
    west_query = {"text": "交通补贴", "site": "west", "worker": "regular", "period": day}
    east_live = service.search(VIEWER, east_query)
    west_live = service.search(VIEWER, west_query)
    no07_query = {"text": "夜班补贴", "site": "east", "worker": "regular", "period": day,
                  "citation": material["orders"][6]["citation"]}
    no07_live = service.search(VIEWER, no07_query)
    no06_query = {"text": "夜班补贴", "site": "east", "worker": "regular", "period": day,
                  "citation": material["orders"][5]["citation"]}
    no06_live = service.search(VIEWER, no06_query)
    with service.store.transaction() as db:
        final_release = releases.get_release(db, publish_result["generation"])
    timeline["post_publish_live"] = {
        "east_top_id": east_live["items"][0]["id"] if east_live["items"] else None,
        "east_generation": east_live["generation"], "east_snapshot": east_live["snapshot"],
        "west_top_id": west_live["items"][0]["id"] if west_live["items"] else None,
        "west_generation": west_live["generation"], "west_snapshot": west_live["snapshot"],
        "no06_citation_state": no06_live["state"], "no06_item_id": no06_live["items"][0]["id"] if no06_live["items"] else None,
        "no07_citation_state": no07_live["state"], "no07_items": no07_live["items"],
        "release_checksum_matches_draft": final_release["checksum"] == final_snap["checksum"],
        "release_high_water": final_release["high_water"]}
    with service.store.transaction() as db:
        pages = deltas_mod.changes_page(db, 0, None, 100)
        audit_events = journal.recent(db, 0, limit=100)
    timeline["deltas_page"] = pages
    timeline["audit_events"] = audit_events

    result["answer"]["night_orders_traceable"] = night["verified"]
    result["answer"]["transport_makeup_count"] = transport["eligible"]
    result["answer"]["recommendation"] = "publish"
    result["finished_at"] = now_iso()

    RESULT_PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=False),
                           encoding="utf-8")
    print(json.dumps({
        "result_path": str(RESULT_PATH),
        "night_orders_traceable": night["verified"],
        "transport_makeup_count": transport["eligible"],
        "naive_recognized_before_fix_rule": naive["recognized"],
        "old_confirmation_rejected": stale_record["rejected"],
        "same_draft": same_draft,
        "published_generation": publish_result["generation"],
        "p95_gate": "see task/benchmark.json",
    }, ensure_ascii=False, indent=2))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="运行东区夜班单/西区交通补差整批预演场景")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--reset", action="store_true", help="运行前删除既有 SQLite 文件")
    args = parser.parse_args(argv)
    return run(args.db, args.reset)


if __name__ == "__main__":
    sys.exit(main())
