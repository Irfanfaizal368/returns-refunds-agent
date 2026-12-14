"""Run from the repo root. The default is offline and does not call any provider."""

import argparse
import csv
import json
import os
import time
from pathlib import Path
from statistics import median

from intake import MODEL, analyze


def run(live, dataset, interval):
    key = os.environ["GROQ_API_KEY"] if live else None
    with Path(dataset).open() as file:
        examples = list(csv.DictReader(file))
    results = []
    for row in examples:
        if live and results:
            time.sleep(interval)
        usage = {}
        start = time.perf_counter()
        result = analyze(row["message"], key, usage)
        results.append(
            dict(
                **row,
                **usage,
                actual=result.status,
                source=result.source,
                ms=round((time.perf_counter() - start) * 1000, 3),
            )
        )
    times = sorted(row["ms"] for row in results)
    print(
        json.dumps(
            dict(
                model=MODEL if live else "rules",
                dataset=dataset,
                n=len(results),
                correct=sum(r["expected"] == r["actual"] for r in results),
                fallbacks=sum(r["source"] == "fallback" for r in results),
                unexpected_queue_entries=sum(
                    r["actual"] == "pending_human_approval" != r["expected"]
                    for r in results
                ),
                median_ms=round(median(times), 3),
                p95_ms=times[(95 * len(times) - 1) // 100],
                cases=results,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dataset", default="eval/cases.csv")
    parser.add_argument("--interval", type=float, default=2.5)
    args = parser.parse_args()
    run(args.live, args.dataset, args.interval)
