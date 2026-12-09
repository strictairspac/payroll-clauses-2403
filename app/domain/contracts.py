PROFILE = {
    "title": "槐汀薪务·协议条款问答",
    "summary": "槐汀后勤的薪务组为三地夜班员工查找每月结算协议。问答先限定工种、地点和工资期，再引用对应版次，更新和撤权后原引用自动失效。",
    "direction": "对话检索与权限、文档版本失效",
    "object": "员工工资期问题、工资协议条款与版次引证",
    "outcome": "仅含可见适用条款的待遇引证答复及经权限复核的回查结果",
    "workflow": [
        "08:50 薪务员同步各工种协议的生效日、地区和可见网点。",
        "09:00 员工问夜班补贴，检索提醒补工资期和地区。",
        "09:02 下一轮补充地点，从本对话安全继承夜班补贴主题。",
        "09:20 薪务员发布替换条款，后续工资期引用自动换版。",
        "09:25 原链接被重新打开时，再次核对身份、权限和版次。",
        "09:30 值班主管撤下错误的条款供薪务复核，答复返回待确认。",
    ],
}

RECORDS = [
    {"id": "NS-E-01", "kind": "clause", "series": "night-east", "topic": "night",
     "site": "east", "worker": "regular", "start": "2026-01-01", "end": "2026-11-01",
     "revision": 1, "audience": ["staff"], "status": "active", "text": "夜班补贴随当期计薪。"},
    {"id": "NS-E-02", "kind": "clause", "series": "night-east", "topic": "night",
     "site": "east", "worker": "regular", "start": "2026-11-01", "end": None,
     "revision": 2, "audience": ["staff"], "status": "active", "text": "核对夜班工时，以工资单的单列补贴核发。"},
    {"id": "NS-W-01", "kind": "clause", "series": "night-west", "topic": "night",
     "site": "west", "worker": "regular", "start": "2026-01-01", "end": None,
     "revision": 1, "audience": ["staff"], "status": "active", "text": "西区夜班按交接确认记录入账。"},
    {"id": "TR-001", "kind": "clause", "series": "travel", "topic": "travel",
     "site": "east", "worker": "regular", "start": "2026-01-01", "end": None,
     "revision": 1, "audience": ["staff"], "status": "active", "text": "交通补贴按已审核的值乘清单入账。"},
    {"id": "NS-E-D01", "kind": "clause", "series": "night-manager", "topic": "night",
     "site": "east", "worker": "regular", "start": "2026-01-01", "end": None,
     "revision": 1, "audience": ["payroll-review"], "status": "active", "text": "对照班组复核电话提示，供薪务专员审核。"},
    {"id": "NS-E-T01", "kind": "clause", "series": "night-temp", "topic": "night",
     "site": "east", "worker": "seasonal", "start": "2026-01-01", "end": None,
     "revision": 1, "audience": ["staff"], "status": "active", "text": "季节工以签认的班次卡领夜班补贴。"},
]

POLICY = {
    "aliases": {"night": ["夜班", "night shift"], "travel": ["交通补贴", "transport"]},
    "public_group": "staff",
    "actor_groups": {"payroll-auditor": ["payroll-review"]},
    "sites": ["east", "west"], "workers": ["regular", "seasonal"], "session_limit": 12,
}
OTHER_POLICY = {**POLICY, "session_limit": 8}
LOOKUP = {"text": "请问夜班补贴", "site": "east", "worker": "regular", "period": "2026-11-02"}
DEMOS = [(LOOKUP, "NS-E-02"), ({**LOOKUP, "period": "2026-10-31"}, "NS-E-01"),
         ({**LOOKUP, "site": "west"}, "NS-W-01"), ({"text": "night shift"}, None)]
COMMANDS = {"dialogue_turn": "按会话加一轮问答，安全继承已确认的地区、工资期与工种。",
            "replace_clause": "按地区、工种和生效日期推进指定条款系列，重签公开引证。",
            "revoke_clause": "撤回指定条款并记录原因，对话和回查立即失效。"}
VIEWER_COMMANDS = ("dialogue_turn",)
PUBLISHER_COMMANDS = ("replace_clause", "revoke_clause")
