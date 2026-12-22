#!/usr/bin/env python3
"""P1 性能基准：在合成数据上测量五维评分、异常汇总与 PDF 兜底渲染耗时。

用法（仓库根目录）：
  .venv/bin/python scripts/perf_bench.py
  .venv/bin/python scripts/perf_bench.py --hosts 1500 --rounds 20
"""
import argparse
import os
import random
import statistics
import sys
import time
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "backend"))
# 基准脚本不读写生产密钥；仅满足 config 启动校验。
os.environ.setdefault("PATROL_JWT_SECRET", "benchmark-only-secret-0123456789")

from app.services.anomaly_service import build_anomaly_summary  # noqa: E402
from app.services.health_scorer import HealthScorer  # noqa: E402
from app.services.pdf_fallback import build_simple_pdf  # noqa: E402

CHECK_TYPES = [
    ("ping_loss", "availability"), ("cpu_usage", "performance"),
    ("memory_usage", "performance"), ("disk_usage", "capacity"),
    ("raid_status", "hardware"), ("alert_status", "alert"),
]


def make_results(hosts: int):
    rnd = random.Random(20261222)
    rows = []
    for hid in range(1, hosts + 1):
        for idx, (ctype, _) in enumerate(CHECK_TYPES):
            sev = "warning" if (hid % 50 == 0 and idx == hid % len(CHECK_TYPES)) else "healthy"
            rows.append(SimpleNamespace(
                host_id=hid, host_name=f"host-{hid:05d}", host_ip=f"10.0.{(hid // 250) % 250}.{hid % 250}",
                check_type=ctype, check_name=ctype, item_key=f"key[{idx}]", instance="",
                severity=sev, current_value=str(rnd.random() * 100), raw_value=rnd.random() * 100,
                unit="%", checked_at=None, detail={}, template_id=1, template_name="基准模板",
            ))
    return rows


def bench(fn, rounds: int):
    samples = []
    out = None
    for _ in range(rounds):
        t0 = time.perf_counter()
        out = fn()
        samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    return {
        "p50_ms": round(statistics.median(samples), 2),
        "p95_ms": round(samples[min(len(samples) - 1, int(len(samples) * 0.95))], 2),
        "min_ms": round(samples[0], 2),
        "max_ms": round(samples[-1], 2),
    }, out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", type=int, default=500)
    ap.add_argument("--rounds", type=int, default=10)
    args = ap.parse_args()
    results = make_results(args.hosts)
    scorer = HealthScorer()
    html = "<html><body>" + "<h1>性能基准</h1>" + "".join(
        f"<p>host-{i} 巡检结果正常</p>" for i in range(200)) + "</body></html>"

    score_stats, score = bench(lambda: scorer.calculate(results), args.rounds)
    anomaly_stats, summary = bench(lambda: build_anomaly_summary(results), args.rounds)
    pdf_stats, pdf = bench(lambda: build_simple_pdf(html, header="Perf Benchmark"), max(3, args.rounds // 2))

    print(f"数据规模: {args.hosts} 主机 / {len(results)} 条结果 / {args.rounds} 轮")
    print(f"health_scorer.calculate      {score_stats} score={score.get('overall_score')}")
    print(f"anomaly.build_anomaly_summary {anomaly_stats} anomalies={summary.get('total')}")
    print(f"pdf_fallback.build_simple_pdf {pdf_stats} bytes={len(pdf)}")


if __name__ == "__main__":
    main()
