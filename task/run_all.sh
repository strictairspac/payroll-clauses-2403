#!/usr/bin/env bash
# 一键复现：清空场景库 -> 跑整批预演时间线 -> 8 并发 p95 基准 -> 全量测试。
# 产物：task/result.json、task/benchmark.json；场景库：data/night-batch.sqlite3（gitignored）。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "== [1/3] 整批预演时间线（含迟到撤回补录与旧确认失效） =="
python3 -m task.run_scenario --reset

echo "== [2/3] 8 人并发预演时延基准（门槛 p95 <= 80ms） =="
python3 -m task.benchmark_preview

echo "== [3/3] 全量单元测试 =="
python3 -m unittest discover -s tests -q

echo "ALL DONE. 证据见 task/result.json 与 task/benchmark.json，报告见 REPORT.md"
