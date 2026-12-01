"""Turn bench/results/*/summary.json into markdown tables.

    python bench/report.py local-single-node local-1-shard local-3-shards
"""
import json
import sys
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"
PHASES = ["load", "workloada", "workloadb", "workloadc", "workloadf", "workloadd"]
TITLES = {"load": "Load (insert)", "workloada": "A 50/50 read/update",
          "workloadb": "B 95/5 read/update", "workloadc": "C read only",
          "workloadf": "F read-modify-write", "workloadd": "D read latest + insert"}


def ms(us):
    return "-" if us is None else f"{us / 1000:.1f}"


def main(labels):
    runs = [json.loads((RESULTS / l / "summary.json").read_text()) for l in labels]

    print("### Throughput (ops/s)\n")
    print("| Workload | " + " | ".join(r["label"] for r in runs) + " |")
    print("|---|" + "---:|" * len(runs))
    for ph in PHASES:
        cells = [f"{r['phases'][ph]['throughput_ops_s']:.0f}" if ph in r["phases"] else "-" for r in runs]
        print(f"| {TITLES[ph]} | " + " | ".join(cells) + " |")

    print("\n### Latency (ms): avg / p95 / p99\n")
    print("| Workload | Op | " + " | ".join(r["label"] for r in runs) + " |")
    print("|---|---|" + "---:|" * len(runs))
    for ph in PHASES:
        ops = sorted({op for r in runs for op in r["phases"].get(ph, {}).get("ops", {})})
        for op in ops:
            cells = []
            for r in runs:
                o = r["phases"].get(ph, {}).get("ops", {}).get(op)
                cells.append("-" if not o else f"{ms(o['avg_us'])} / {ms(o['p95_us'])} / {ms(o['p99_us'])}")
            print(f"| {TITLES[ph]} | {op} | " + " | ".join(cells) + " |")

    print("\n### Errors and data placement\n")
    for r in runs:
        errs = sum(o["errors"] for p in r["phases"].values() for o in p["ops"].values())
        print(f"- **{r['label']}**: {errs} failed operations; records per shard after the run: "
              f"{r.get('records_per_shard') or 'n/a (single-node)'}")


if __name__ == "__main__":
    main(sys.argv[1:])
