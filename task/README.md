# task/ —— 本批夜班单/交通补差的预演场景与核验工具

本目录是交接单《东区 7 份夜班单 / 西区 3 笔交通补贴 / 8 并发 p95 ≤ 80ms》的
可复现核验件。应用本体（`app/`）未被替换，所有业务动作都通过应用自身的
ingest / preview / publish / search / deltas / audit 链路完成。

## 文件

| 文件 | 作用 |
|---|---|
| `fixtures/scenario.json` | 场景事实：7 张东区夜班单及其 7 条原引文条款（`NC-E-01..07`）、西区交通旧条款 `TR-W-01` 与新条款 `TR-W-02`、3 笔西区补差 `TRX-W-202612-01..03`、迟到撤回 `NC-E-07`、发布校验 examples |
| `run_scenario.py` | 时间线编排：建库 seed → 导入整批草稿 → 复刻旧“前 5 条”预演（认回 5）→ 旧稿 preview 确认 → 补录迟到撤回 → 旧确认 CAS 409 失效 → 同一稿计算 6/3 两数并新 preview（4/4）→ 带新确认 `require_match` 发布 gen2 → 在线回查/游标/审计，写出 `result.json` |
| `benchmark_preview.py` | 8 并发预演时延基准：真实 HTTP 服务上 8×50 持续请求、20 波 Barrier 齐发、默认 DEMOS 载荷、进程内对照；p95 ≤ 80ms 为通过门槛，写出 `benchmark.json`，不通过退出码 1 |
| `run_all.sh` | 一键：清库重建 → `run_scenario` → `benchmark_preview` → 全量 unittest |
| `result.json` | 全量机器证据（逐条核对结论、两数同稿坐标、旧确认失效响应、发布与在线回查、deltas、audit） |
| `benchmark.json` | 时延统计与门槛判定 |

## 运行

```sh
# 仓库根目录
bash task/run_all.sh

# 或分步（也可直接 python3 task/run_scenario.py --reset，脚本会自行把仓库根加入 sys.path）
python3 -m task.run_scenario --reset
python3 -m task.benchmark_preview
```

场景库默认在 `data/night-batch.sqlite3`（`data/` 被 `.gitignore` 忽略），
可用 `--db` 指定其他路径。

## 关键结论（与 `/workspace/REPORT.md` 一致）

- 可回查东区夜班单 **6** 份（`NO-E-20261209-01..06` ↔ `NC-E-01..06`）；
  `NO-E-20261209-07`/`NC-E-07` 已补录撤回，留明早复核。
- 按新条款 `TR-W-02` 可补差的西区交通笔 **3** 笔（合计 107.25 元）。
- 两数取自补录撤回后的同一稿：`high_water=26`，
  `checksum=2032c81c2a7e6b9ff28e3a665e5013c890ed3085707e7b48eb6aefcafd9e2b58`，
  由 `preview_checksum=47656764…` 绑定，并发布为 `generation=2`。
- 旧稿确认（high_water 25 / `05e04761…`）在撤回后发布被 409
  `Draft changed after preview`（details `high_water: 26`）拒绝。
- 8 并发 HTTP preview p95 约 14ms（本会话三次复跑 14.3–17.1ms，门槛 80ms），以当次 `benchmark.json` 为准。
