"""整批夜班单与西区交通补差的批量预演（可回查核对）。

批量预演与在线问答共用 ``app.domain.clauses`` 的有效期（半开区间）、
槽位匹配和 ACL 规则，但逐单核对原始引文时遍历完整命中集，不受在线答案
前 5 条展示上限的影响。每一条结论都带回引文 id、revision、evidence 和
逐项校验结果，便于按 generation / snapshot 回查。
"""

from app.domain.clauses import Clause, groups_for, parse_day


def _context_groups(policy, actor_name):
    return groups_for(policy, actor_name)


def verify_citation(document, records, policy, actor_name, day, withdrawn_ids=None):
    """核对一张业务单（夜班单/交通笔）携带的原引文。

    ``document`` 需含 ``citation: {id, revision, evidence?}`` 以及
    ``topic/site/worker`` 槽位。返回结构化、可序列化的核对结论。
    """
    withdrawn_ids = set(withdrawn_ids or ())
    citation = document.get("citation") or {}
    order_id = document.get("id")
    citation_id = citation.get("id")
    result = {
        "document_id": order_id,
        "kind": document.get("kind"),
        "citation_id": citation_id,
        "citation_revision": citation.get("revision"),
        "day": day,
        "ok": False,
        "state": "unverified",
        "checks": {},
        "evidence": None,
        "excerpt": None,
        "reason": None,
    }
    if not isinstance(citation_id, str) or not citation_id:
        result["reason"] = "业务单缺少原引文 id"
        return result
    if citation_id in withdrawn_ids:
        result["state"] = "withdrawn_tombstone"
        result["reason"] = "引文记录已补录撤回（tombstone），等待明早复核，不计入有效单"
        return result
    record = next((row for row in records
                   if row.get("kind") == "clause" and row.get("id") == citation_id), None)
    if record is None:
        result["state"] = "target_absent"
        result["reason"] = "当前草稿快照中找不到该引文条款（未导入或已被撤回隐藏）"
        return result
    try:
        clause = Clause.parse(record)
    except ValueError as error:
        result["state"] = "invalid_clause"
        result["reason"] = f"引文条款无法解析: {error}"
        return result
    proof = clause.citation()
    result["evidence"] = proof["evidence"]
    result["excerpt"] = clause.row.get("text")
    groups = _context_groups(policy, actor_name)
    checks = {
        "revision_match": clause.row.get("revision") == citation.get("revision")
        and type(citation.get("revision")) is int,
        "evidence_match": citation.get("evidence") == proof["evidence"],
        "period_covers": clause.covers(parse_day(day)),
        "status_active": clause.row.get("status") == "active",
        "acl_visible": bool(groups.intersection(clause.row.get("audience", []))),
        "slots_match": all(clause.row.get(key) == document.get(key)
                           for key in ("topic", "site", "worker")),
    }
    result["checks"] = checks
    if all(checks.values()):
        result["ok"] = True
        result["state"] = "verified"
        result["reason"] = "原引文在同一稿内版本、证据、工资期、状态与权限全部一致"
    else:
        failed = [name for name, passed in checks.items() if not passed]
        result["state"] = "not_verified"
        result["reason"] = "引文核对未通过: " + ",".join(failed)
    return result


def rehearse_documents(documents, records, policy, actor_name, day, withdrawn_ids=None):
    """对一批业务单逐张核对，返回逐条结论与计数。"""
    items = [verify_citation(doc, records, policy, actor_name, day, withdrawn_ids)
             for doc in documents]
    return {
        "total": len(items),
        "verified": sum(item["state"] == "verified" for item in items),
        "withdrawn": sum(item["state"] == "withdrawn_tombstone" for item in items),
        "unverified": sum(item["state"] not in ("verified", "withdrawn_tombstone")
                          for item in items),
        "items": items,
    }


def eligible_transport(payments, records, policy, actor_name, day, withdrawn_ids=None):
    """按新条款核对西区交通补贴笔数。

    除原引文核对外，还要求业务笔本身已审核、已批准且补差金额为正，
    并且槽位限定 west/travel/regular，避免把其他地区或未审核笔计入。
    """
    verdicts = rehearse_documents(payments, records, policy, actor_name, day, withdrawn_ids)
    eligible_items = []
    for payment, verdict in zip(payments, verdicts["items"]):
        amount = payment.get("makeup_amount", payment.get("amount"))
        business_checks = {
            "site_west": payment.get("site") == "west",
            "topic_travel": payment.get("topic") == "travel",
            "audited": payment.get("audited") is True,
            "approved": payment.get("status") == "approved",
            "positive_makeup": isinstance(amount, (int, float)) and not isinstance(amount, bool)
            and amount > 0,
        }
        verdict["business_checks"] = business_checks
        verdict["makeup_amount"] = amount
        verdict["eligible"] = verdict["state"] == "verified" and all(business_checks.values())
        if verdict["eligible"]:
            eligible_items.append(verdict)
    return {
        "total": len(payments),
        "eligible": len(eligible_items),
        "items": verdicts["items"],
    }


def naive_capped_recognition(orders, records, policy, actor_name, day, cap=5):
    """复现修复前的预演识别规则：引文回查只在答案前 ``cap`` 条内进行。

    用于留痕“6 份有效引文却只认回 5 份”的根因，不用于最终计数。
    """
    from app.domain.clauses import select

    slots = {"topic": "night", "site": "east", "worker": "regular", "period": day}
    clauses = select(records, slots, _context_groups(policy, actor_name))
    ranked = [clause.citation() for clause in clauses]
    universe = ranked[:cap]
    verdicts = []
    for order in orders:
        citation = order.get("citation") or {}
        hit_index = next((index for index, row in enumerate(ranked)
                          if row["id"] == citation.get("id")
                          and row["evidence"] == citation.get("evidence")), None)
        recognized = next((row for row in universe
                           if row["id"] == citation.get("id")
                           and row["evidence"] == citation.get("evidence")), None) is not None
        verdicts.append({
            "document_id": order.get("id"),
            "citation_id": citation.get("id"),
            "rank": (hit_index + 1) if hit_index is not None else None,
            "within_top_cap": hit_index is not None and hit_index < cap,
            "recognized_by_naive_rehearsal": recognized,
        })
    return {"cap": cap, "ranked_ids": [row["id"] for row in ranked],
            "recognized": sum(item["recognized_by_naive_rehearsal"] for item in verdicts),
            "verdicts": verdicts}
