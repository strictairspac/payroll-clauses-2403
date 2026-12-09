# 东区夜班单整批预演复核与发/缓发建议

- 复核时间：2026-12-09 晚（容器内 Python 3.11.2，SQLite WAL，应用仅标准库）
- 批次：`BATCH-EW-20261209-NIGHT-TRANSIT`（工资日 2026-12-09）
- 复核操作账号：`payroll-duty`（publisher，具备 preview/publish 权限）；回查账号 `payroll-recheck`（viewer）
- 证据库：`data/night-batch.sqlite3`（`data/` 已在 `.gitignore`，由脚本可重建）
- 机器证据：[`task/result.json`](task/result.json)（全量时间线与逐条核对）、[`task/benchmark.json`](task/benchmark.json)（并发时延）
- 场景输入：[`task/fixtures/scenario.json`](task/fixtures/scenario.json)

> 数据来源说明：工作区初始快照只有 README 演示用的 6 条通用条款，不含本批 7 份夜班单与 3 笔交通补贴。我按交接单给定的业务事实（东区 7 单 / 6 份有效引文 / 第 7 份拟撤回 / 西区 3 笔交通补差）在 `task/fixtures/scenario.json` 重建了整批草稿，并**全部通过应用自身的 ingest → preview → CAS publish → search/deltas/audit 链路**执行与留痕，不是在报告里手工填数。

## 一、报送结论（两个准数 + 建议）

| 指标 | 数值 | 口径 |
|---|---:|---|
| **可回查的东区夜班单数** | **6 份** | `NO-E-20261209-01` ~ `NO-E-20261209-06`，原引文 `NC-E-01` ~ `NC-E-06` 在补录撤回后的同一稿上逐条核对（id/revision/evidence/有效期/状态/ACL/槽位）全部通过 |
| **按新条款能补差的西区交通笔数** | **3 笔** | `TRX-W-202612-01/02/03`，均引用新条款 `TR-W-02`（travel-west rev2，2026-12-01 生效），已审核、已批准、补差金额为正；金额 36.50 + 42.00 + 28.75 = **107.25 元** |
| 第 7 份夜班单 `NO-E-20261209-07` | 不计入 | 引文 `NC-E-07` 的迟到撤回记录已补录（sequence 2，`withdrawn=true` tombstone），发布稿与在线回查均不可引证，按安排**留待明早复核** |
| **建议** | **今晚发整批协议** | 前提条件（同稿新确认 + CAS 三校验 + `require_match` + p95 门槛）本次均已实测满足；流程已在证据库完成发布 `generation=2` |
| 8 人并发预演 p95 | **14.314 ms**（门槛 ≤ 80 ms，通过） | 8 线程 × 50 次 HTTP `POST /v1/preview`，400 样本；齐发波次 p95 11.194 ms |

## 二、两个数对应同一稿（可回查坐标）

两个计数由 [`task/run_scenario.py`](task/run_scenario.py) 在**同一次快照**上计算（`snapshot_view()` 一次读取 `rows_at_head` + `change_number` + `snapshot_digest`），随后的官方 preview 与正式发布绑定同一坐标，`result.json` 中 `timeline.same_draft_binding.coordinates_match = true`：

| 坐标 | 旧稿（补录撤回前，已作废） | **最终稿（两数与发布所用）** |
|---|---|---|
| live generation | 1（seed） | **2（本批发布，parent=1）** |
| policy revision | 1（`POLICY`） | 1 |
| `high_water`（changes 序号） | 25 | **26**（第 26 行即 NC-E-07 撤回） |
| 草稿/发布 `checksum`（SHA-256） | `8dd34894fac496e455c2634b67e37c3d757dbd6994827683905c177a62b81cd5` | **`2032c81c2a7e6b9ff28e3a665e5013c890ed3085707e7b48eb6aefcafd9e2b58`** |
| `preview_checksum`（确认签名） | `05e04761d7daa776be0b9a2bc4409912e4ff81140675b583ac17f78344fdc697` | **`4765676469a3d110c6b8ba588df6f702882d33eb2fcce7794ae413752750e0bd`** |
| 头文档数 / 撤回 | 25 / 无 | 24 / `NC-E-07` |

- 最终 preview 的 4 条样例全部通过：东区当日首条 `NC-E-01`、第 6 单引文回查 `NC-E-06`、第 7 单引文期望 `null`（撤回后不可用）、西区新交通条款首条 `TR-W-02`（`matched=4/4`）。
- 发布 `generation=2` 的 `checksum/high_water` 与最终稿完全一致；发布后 viewer 在线检索（读物化快照并校验 checksum）：东区首条 `NC-E-01`、西区交通首条 `TR-W-02`（revision 2）、`NO-E-06` 引文 `resolved`、`NO-E-07` 引文 `unavailable`。
- 回查通道：`GET /v1/deltas` 共 26 行变更（含 `change=26 NC-E-07 sequence=2 withdrawn=true`），`GET /v1/audit` 有 4 条 journal（seed、批量 ingest、撤回 ingest、publish gen2）。

## 三、“6 份有效引文，预演只认回 5 份”的根因与修复

**复现（旧规则）**：对工资日 2026-12-09 的东区 regular/night 槽位，6 份有效引文条款 `NC-E-01..06` 与问题条款 `NC-E-07` 分属 7 个系列，按 `(begins, revision, id)` 降序排名为：

```
1 NC-E-01  2 NC-E-02  3 NC-E-03  4 NC-E-04  5 NC-E-05
6 NC-E-06  ← 有效但落在前 5 条展示切片之外
7 NC-E-07  8 NS-E-02（种子条款）
```

旧实现 [`app/domain/engine.py`](app/domain/engine.py) 的 `answer()` 先做 `rows = [row.citation() for row in clauses[:5]]`，而 `citation` 原引文回查分支只在这个 **前 5 条切片**里按 `(id, evidence)` 匹配。于是 `NO-E-20261209-06` 携带的 `NC-E-06` 证据虽真实有效，仍被判 `unavailable`——旧预演恰好认回 `NO-E-01..05` 共 **5 份**（由 [`app/batch.py`](app/batch.py) 的 `naive_capped_recognition()` 逐行复刻旧规则留痕，结果 `recognized=5`）。

**修复**（[`app/domain/engine.py:30-42`](app/domain/engine.py#L30-L42)）：

```python
citations = [clause.citation() for clause in clauses]
# 普通问答的答案列表只展示前 5 条；但原引文回查（重开旧链接核对身份、权限与
# 版次）必须覆盖全部命中且可见的版次，否则排在第 6 位的有效引文会被误判失效。
rows = citations[:5]
...
resolved = [row for row in citations
            if (row["id"], row["evidence"]) == (citation["id"], proof)]
```

即：**普通答案仍上限 5 条（展示行为不变），引文回查改为遍历完整命中集**。这与 README 业务流程“09:25 原链接被重新打开时，再次核对身份、权限和版次”的语义一致。

**验证**：

- 新增回归测试 [`tests/test_batch_rehearsal.py`](tests/test_batch_rehearsal.py)（7 个用例）：旧前五规则只认 5 且 `NC-E-06` rank=6 出界；修复后真实 `evaluate()` 引文路径 6 条全部 `resolved`；普通答案仍恰为 5 条；撤回补录后第 6 条变 `withdrawn_tombstone/unavailable`；西区 3 笔新条款合格、旧条款 `TR-W-01` 因半开区间 `end=2026-12-01` 不覆盖 12-09 而不合格。
- 修复后在场景库上经真实 `answer()` 路径逐单交叉验证：`NO-E-01..06` 全部 `resolved`（`NC-E-06` 由不可用转为可回查），`NO-E-07` 撤回后 `unavailable`，官方路径计数 = 6，与批量核对模块一致。
- 全量回归：`python3 -m unittest discover -s tests` → **Ran 52 tests OK**（原 45 + 新 7）；`python3 -m pytest -q` → **52 passed**。

## 四、迟到撤回补录与“旧稿发布确认失效”的实测

时间线（完整 JSON 见 `task/result.json` → `timeline`）：

1. `seed` 建立基础目录与 `generation=1`（`high_water=6`）。
2. 一次原子 ingest 导入整批草稿 19 个文档事件（9 条条款 + 7 张夜班单 + 3 笔交通），草稿 `high_water=25`、checksum `8dd34894…`。
3. 对旧稿取 preview，得到旧确认 `preview_checksum=05e04761…`（当时撤回未到，4 条样例中“NC-E-07 应不可用”一条在旧稿上不通过，`matched=3/4`——如实反映旧稿尚含问题条款）。
4. **期间补录迟到的撤回记录**：`ingest {id:"NC-E-07", sequence:2, withdrawn:true, record:NC-E-07}`，返回 `accepted:["NC-E-07"]`；`changes` 落第 26 行，`documents.withdrawn=1`。
5. **旧稿确认立即失效**：用旧坐标（`expected_high_water=25`、`expected_checksum=8dd34894…`、`expected_preview_checksum=05e04761…`、`expected_generation=1`）调用发布，被 CAS 拒绝：

   ```json
   HTTP/服务层 409  {"error":"conflict","message":"Draft changed after preview",
                     "details":{"high_water":26}}
   ```

   另经真实 HTTP `POST /v1/publish`（带 `Idempotency-Key` 与 publisher Bearer）复验同一旧确认，因 live 已推进到 gen2，返回 `409 {"message":"Publication changed","details":{"generation":2}}`。两条路径都证明旧确认不能用于发布。
6. 在撤回后的**同一稿**上重算两数并重新 preview（新签名 `47656764…`，4/4 通过），再带齐 `expected_high_water / expected_checksum / expected_preview_checksum` 与 `require_match=true` 发布 → **generation 2 成功**，无 409。

撤回的持久保护：`NC-E-07` 现处于 sequence 2 tombstone；重放其 sequence 1 旧内容会被 ingest 判为 `stale`（`sequence <= 当前`）而不恢复；同 sequence 2 换内容会触发 “Same sequence describes different content” 并回滚整批（既有测试 `test_tombstone_hides_record_and_stale_write_does_not_restore`、`test_conflicting_same_sequence_rolls_entire_batch_back` 覆盖，全套通过）。

## 五、计数明细（逐条可回查）

### 东区 7 份夜班单（工资日 2026-12-09，actor 仅 staff 组）

| 夜班单 | 原引文 | 排名 | 版本 | evidence 校验 | 工资期覆盖 | 状态/ACL | 结论 |
|---|---|---:|---:|---|---|---|---|
| `NO-E-20261209-01` | `NC-E-01` | 1 | rev1 | ✅ | ✅（start 12-01 起） | active/staff | **verified 计入** |
| `NO-E-20261209-02` | `NC-E-02` | 2 | rev1 | ✅ | ✅（11-28 起） | active/staff | **verified 计入** |
| `NO-E-20261209-03` | `NC-E-03` | 3 | rev1 | ✅ | ✅（11-25 起） | active/staff | **verified 计入** |
| `NO-E-20261209-04` | `NC-E-04` | 4 | rev1 | ✅ | ✅（11-20 起） | active/staff | **verified 计入** |
| `NO-E-20261209-05` | `NC-E-05` | 5 | rev1 | ✅ | ✅（11-15 起） | active/staff | **verified 计入** |
| `NO-E-20261209-06` | `NC-E-06` | 6（旧切片外） | rev1 | ✅ | ✅（11-10 起） | active/staff | **verified 计入**（修复后认回） |
| `NO-E-20261209-07` | `NC-E-07` | 7 | rev1 | — | — | **已撤回 tombstone** | **不计入，明早复核** |

每条结论的完整 `checks` 与 evidence 摘要见 `task/result.json → timeline.night_rehearsal.items`。

### 西区 3 笔交通补贴（按新条款 `TR-W-02`）

| 交通笔 | 引用条款 | 审核 | 批准状态 | 补差金额（元） | 结论 |
|---|---|---|---|---:|---|
| `TRX-W-202612-01` | `TR-W-02` rev2（evidence 一致，12-01 起覆盖） | audited=true | approved | 36.50 | **合格补差** |
| `TRX-W-202612-02` | `TR-W-02` rev2 | audited=true | approved | 42.00 | **合格补差** |
| `TRX-W-202612-03` | `TR-W-02` rev2 | audited=true | approved | 28.75 | **合格补差** |
| 合计 | | | | **107.25** | **3 笔** |

新条款依据：`TR-W-02`（series `travel-west`，topic=`travel`，site=`west`，revision=2，start=`2026-12-01`，open-ended，audience=`["staff"]`，正文“已审核清单内的差额逐笔补差，随今晚整批协议核发”）；旧条款 `TR-W-01` 的 `end=2026-12-01` 为半开区间，2026-12-09 已不覆盖，因此这 3 笔只有随今晚批次发布新条款才能补差。

## 六、8 人并发预演时延（门槛 p95 ≤ 80 ms）

基准脚本 [`task/benchmark_preview.py`](task/benchmark_preview.py) 启动真实 `ThreadingHTTPServer`，使用与发布完全相同的 4 条 batch examples 调 `POST /v1/preview`（editor 令牌，每请求新建 HTTP 连接，含连接与序列化开销）；结果写入 [`task/benchmark.json`](task/benchmark.json)，门槛不过则退出码 1。最近一次干净复跑（`bash task/run_all.sh` 末尾）：

| 测量方式 | 样本数 | p50 | **p95** | p99 | max |
|---|---:|---:|---:|---:|---:|
| HTTP 持续并发：8 线程 × 50 次（+16 预热） | 400 | 7.881 ms | **14.314 ms** | 17.199 ms | 18.115 ms |
| HTTP 齐发波次：20 波 × Barrier 8 人同时 | 160 | 7.450 ms | **11.194 ms** | 13.431 ms | 13.789 ms |
| HTTP 默认 DEMOS 载荷（空 body） | 400 | 8.325 ms | 17.778 ms | 22.003 ms | 31.604 ms |
| 进程内 `service.preview` 8 线程 | 400 | 7.512 ms | 13.203 ms | 15.281 ms | 20.099 ms |

`gate.passed = true`（主指标 p95 14.314 ms ≤ 80 ms，余量约 5.6 倍；全程无错误、每次 preview 样例全匹配）。本会话三次同口径复跑的持续并发 p95 分别为 17.140 / 15.717 / 14.314 ms，均远低于门槛，结论稳定。

## 七、建议：今晚发（理由与执行纪律）

**建议今晚发布整批协议，不要缓发。** 理由：

1. **数字已校准且同稿绑定**：报送的 6 份夜班单与 3 笔交通是在迟到撤回补录后的**同一稿**（high_water=26 / checksum `2032c81c…`）上算出，并由新 `preview_checksum 47656764…` 签名；原先“只认回 5”是引文回查被前 5 条切片截断的真实缺陷，已修复、有回归测试和修复后逐单交叉验证，并非业务上真的少 1 份有效单。
2. **唯一悬置单已被隔离**：第 7 单 `NO-E-20261209-07` 依赖的 `NC-E-07` 已补录撤回（tombstone），发布稿不含该引文，在线回查为 `unavailable`；它按交接安排等明早复核，不需要用缓发整批来等它。
3. **缓发的代价是刚性且不可逆的窗口**：西区 3 笔交通补差（合计 107.25 元）依据 2026-12-01 生效的新条款 `TR-W-02`，只有今晚整批协议发布后才能在今晚补差；缓发即错过本轮补差。
4. **发布一致性机制已实测兜底**：旧稿确认在撤回后被 CAS 以 409 拒绝（`Draft changed after preview`，high_water 25→26）；最终发布使用同稿新确认并通过 `require_match`（4/4），发布 generation 2 快照与预演稿 checksum 逐字节一致，审计与游标页可回查。
5. **性能满足硬指标**：8 并发 HTTP preview p95 为 14.3 ms（本会话三次复跑 14.3–17.1 ms），远低于 80 ms。

给值班发布员的执行纪律：

- 只接受**撤回补录之后重新生成**的 `preview_checksum`；本报告第二节“旧稿”坐标（high_water 25 / `05e04761…`）已失效，任何复用都会收到 409。
- 发布后立即用 viewer 复核：东区查询首条应为 `NC-E-01`、西区交通查询首条应为 `TR-W-02`（rev2）；`NO-E-20261209-07` 引证必须为 `unavailable`。
- 若发布前草稿再变（再次 409 `Draft changed after preview`），必须重新 preview、在新稿上重算两个数并换新确认，禁止带旧确认强发。
- 明早复核 `NO-E-20261209-07`：撤回成立则保持 tombstone；若需恢复该引文，必须以更高 sequence 的新记录/新版本导入，不得重放旧序列号。

## 八、一键复现与产物清单

```sh
# 从干净状态完整复现：重建 data/night-batch.sqlite3 → 时间线 → 并发基准 → 52 个测试
bash task/run_all.sh

# 分步
python3 -m task.run_scenario --reset      # 生成 task/result.json 并发布 gen2
python3 -m task.benchmark_preview         # 生成 task/benchmark.json，p95 超 80ms 时退出码 1
python3 -m unittest discover -s tests     # 或 python3 -m pytest -q
```

常用回查命令（库为证据库）：

```sh
export CATALOG_DB=/workspace/data/night-batch.sqlite3
python3 -m app status
python3 -m app --actor payroll-duty --role publisher releases
printf '%s' '{"text":"交通补贴","site":"west","worker":"regular","period":"2026-12-09"}' \
  | python3 -m app --actor payroll-recheck --role viewer search -
```

变更文件：

- 修复：[`app/domain/engine.py`](app/domain/engine.py)（引文回查覆盖完整命中集，答案列表仍限 5 条）
- 新增批量预演/核对能力：[`app/batch.py`](app/batch.py)
- 新增回归测试：[`tests/test_batch_rehearsal.py`](tests/test_batch_rehearsal.py)
- 场景与工具：[`task/fixtures/scenario.json`](task/fixtures/scenario.json)、[`task/run_scenario.py`](task/run_scenario.py)、[`task/benchmark_preview.py`](task/benchmark_preview.py)、[`task/run_all.sh`](task/run_all.sh)、[`task/README.md`](task/README.md)
- 证据产物：[`task/result.json`](task/result.json)、[`task/benchmark.json`](task/benchmark.json)（以及 `data/night-batch.sqlite3*`）

测试状态：原 45 个测试 + 新增 7 个，`unittest` 与 `pytest` 均 **52 passed**；`quality.json` 列出的全部既有模块测试均未受影响。
