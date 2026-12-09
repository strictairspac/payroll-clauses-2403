"""8 人并发下的预演（POST /v1/preview）时延基准，验收门槛 p95 <= 80 ms。

三种测量互相印证：
  A. HTTP 持续并发：8 个工作线程各发 50 次带整批 examples 的 /v1/preview；
  B. HTTP 齐发波次：20 波、每波 8 个线程用 Barrier 同时发出（最接近“8 人同时点预演”）；
  C. 进程内 service.preview：8 线程直接调用，排除 HTTP/连接开销，看纯预演耗时。

输出 task/benchmark.json，并在门槛通过时以退出码 0 结束。
用法：python3 -m task.benchmark_preview [--db data/night-batch.sqlite3]
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:  # 支持 `python3 task/benchmark_preview.py` 直接运行
    sys.path.insert(0, str(ROOT))

from app.access import Actor
from app.http_api import create_server
from app.service import CatalogService
from task.run_scenario import DEFAULT_DB, load_fixture, materialize

OUT_PATH = ROOT / "task" / "benchmark.json"
LIMIT_MS = 80.0
CONCURRENCY = 8
REQUESTS_PER_WORKER = 50
WARMUP = 16
WAVES = 20

EDITOR = Actor("bench-editor", "editor")
VIEWER = Actor("bench-viewer", "viewer")
PUBLISHER = Actor("bench-publisher", "publisher")


def percentile_ms(samples_seconds, q):
    values = sorted(samples_seconds)
    if not values:
        return None
    index = min(len(values) - 1, math.ceil(q * len(values)) - 1)
    return round(values[index] * 1000.0, 3)


def stats_block(samples_seconds):
    ms = [s * 1000.0 for s in samples_seconds]
    return {
        "samples": len(ms),
        "min_ms": round(min(ms), 3),
        "mean_ms": round(statistics.fmean(ms), 3),
        "p50_ms": percentile_ms(samples_seconds, 0.50),
        "p90_ms": percentile_ms(samples_seconds, 0.90),
        "p95_ms": percentile_ms(samples_seconds, 0.95),
        "p99_ms": percentile_ms(samples_seconds, 0.99),
        "max_ms": round(max(ms), 3),
    }


def http_preview_once(port, token, payload):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    conn = HTTPConnection("127.0.0.1", port, timeout=10)
    started = time.perf_counter()
    try:
        conn.request("POST", "/v1/preview", body=body, headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        })
        response = conn.getresponse()
        raw = response.read()
        elapsed = time.perf_counter() - started
        if response.status != 200:
            raise RuntimeError(f"preview HTTP {response.status}: {raw[:200]!r}")
        decoded = json.loads(raw)
        if decoded.get("matched") != decoded.get("total"):
            raise RuntimeError(f"preview cases not all matched: {decoded.get('matched')}/{decoded.get('total')}")
        return elapsed
    finally:
        conn.close()


def run_http_sustained(port, token, payload):
    for _ in range(WARMUP):
        http_preview_once(port, token, payload)
    samples = []
    errors = []

    def worker():
        local = []
        for _ in range(REQUESTS_PER_WORKER):
            try:
                local.append(http_preview_once(port, token, payload))
            except Exception as error:  # noqa: BLE001 - 记录后在主线程判定
                errors.append(repr(error))
        return local

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        for local in pool.map(lambda _: worker(), range(CONCURRENCY)):
            samples.extend(local)
    return stats_block(samples), errors


def run_http_waves(port, token, payload):
    barrier = threading.Barrier(CONCURRENCY)
    samples = []
    lock = threading.Lock()
    errors = []

    def one_wave(_wave):
        barrier.wait()
        try:
            elapsed = http_preview_once(port, token, payload)
            with lock:
                samples.append(elapsed)
        except Exception as error:  # noqa: BLE001
            with lock:
                errors.append(repr(error))

    for wave in range(WAVES):
        threads = [threading.Thread(target=one_wave, args=(wave,)) for _ in range(CONCURRENCY)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    return stats_block(samples), errors


def run_inprocess(service, payload):
    for _ in range(WARMUP):
        service.preview(EDITOR, payload)
    samples = []

    def worker():
        local = []
        for _ in range(REQUESTS_PER_WORKER):
            started = time.perf_counter()
            result = service.preview(EDITOR, payload)
            elapsed = time.perf_counter() - started
            if result["matched"] != result["total"]:
                raise RuntimeError("in-process preview cases not all matched")
            local.append(elapsed)
        return local

    with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        for local in pool.map(lambda _: worker(), range(CONCURRENCY)):
            samples.extend(local)
    return stats_block(samples)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = parser.parse_args(argv)
    if not args.db.exists():
        print(f"数据库不存在: {args.db}；请先运行 python3 -m task.run_scenario --reset", file=sys.stderr)
        return 2

    fixture = load_fixture()
    material = materialize(fixture)
    batch_payload = {"examples": material["examples"]}
    default_payload = {}

    service = CatalogService(args.db)
    token_editor = "bench-editor-token-0123456789abcdefghijklmnop"
    token_viewer = "bench-viewer-token-0123456789abcdefghijklmnopq"
    token_publisher = "bench-publisher-token-0123456789abcdefghijklmn"
    tokens = {token_editor: EDITOR, token_viewer: VIEWER, token_publisher: PUBLISHER}
    server = create_server(("127.0.0.1", 0), service, tokens)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    port = server.server_port

    try:
        http_batch, errors_batch = run_http_sustained(port, token_editor, batch_payload)
        http_waves, errors_waves = run_http_waves(port, token_editor, batch_payload)
        http_default, errors_default = run_http_sustained(port, token_editor, default_payload)
        inproc = run_inprocess(service, batch_payload)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)

    p95 = http_batch["p95_ms"]
    passed = p95 is not None and p95 <= LIMIT_MS and not (errors_batch or errors_waves or errors_default)
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "requirement": "8 人并发时，预演用时的 95 分位值不超过 80 毫秒",
        "gate": {"metric": "http_sustained_batch_preview_p95_ms", "limit_ms": LIMIT_MS,
                 "concurrency": CONCURRENCY, "passed": passed},
        "method": {
            "http_sustained": f"{CONCURRENCY} threads x {REQUESTS_PER_WORKER} requests "
                              f"after {WARMUP} warmup; fresh HTTP connection per request; "
                              "POST /v1/preview with the same 4 batch examples used for release",
            "http_barrier_waves": f"{WAVES} barrier waves x {CONCURRENCY} simultaneous requests",
            "http_default_examples": "same sustained shape with empty body (built-in DEMOS)",
            "inprocess": "ThreadPoolExecutor(8) calling CatalogService.preview directly",
            "percentile": "nearest-rank ceil(q*n)-1 over wall-clock seconds converted to ms",
        },
        "http_sustained_batch": http_batch,
        "http_barrier_waves_batch": http_waves,
        "http_sustained_default_demos": http_default,
        "inprocess_batch": inproc,
        "errors": {"batch": errors_batch[:5], "waves": errors_waves[:5], "default": errors_default[:5]},
    }
    OUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "out": str(OUT_PATH),
        "http_batch_p95_ms": p95,
        "http_wave_p95_ms": http_waves["p95_ms"],
        "http_default_p95_ms": http_default["p95_ms"],
        "inprocess_p95_ms": inproc["p95_ms"],
        "limit_ms": LIMIT_MS,
        "gate_passed": passed,
        "errors": report["errors"],
    }, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
