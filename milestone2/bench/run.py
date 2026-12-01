"""Run YCSB against the KV store and collect the numbers.

Against a running cluster (e.g. the AWS deployment):
    python bench/run.py --url http://<coordinator>:8000 --label aws-3-shards

Spin up a local cluster first (coordinator + N shards on 127.0.0.1):
    python bench/run.py --local-shards 3 --label local-3-shards
    python bench/run.py --local-shards 0 --label local-single-node

Raw YCSB output goes to bench/results/<label>/, a summary to
bench/results/<label>/summary.json. Requires Java 17+ and the binding jar
(cd bench && mvn -q package).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

BENCH = Path(__file__).resolve().parent
APP = BENCH.parent
JAR = BENCH / "target" / "ycsb-kv.jar"
ORDER = ["workloada", "workloadb", "workloadc", "workloadf", "workloadd"]  # D inserts last


def get_json(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def wait_ready(url, shards, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if get_json(f"{url}/health").get("shards") == shards:
                return
        except OSError:
            pass
        time.sleep(0.5)
    sys.exit(f"cluster at {url} not ready with {shards} shards")


def start_local(shards, port=9100):
    """Coordinator on :port, shards on :port+1.. (uvicorn, no access log)."""
    py = sys.executable
    procs, env = [], dict(os.environ)
    log = open(BENCH / "results" / "cluster.log", "w")
    common = ["--host", "127.0.0.1", "--no-access-log", "--log-level", "warning"]
    procs.append(subprocess.Popen([py, "-m", "uvicorn", "coordinator:app", "--port", str(port), *common],
                                  cwd=APP, stdout=log, stderr=log))
    url = f"http://127.0.0.1:{port}"
    for i in range(1, shards + 1):
        e = dict(env, SHARD_ID=f"shard-{i}", SHARD_URL=f"http://127.0.0.1:{port + i}",
                 COORDINATOR_URL=url, HEARTBEAT_SECONDS="10")
        procs.append(subprocess.Popen([py, "-m", "uvicorn", "shard:app", "--port", str(port + i), *common],
                                      cwd=APP, env=e, stdout=log, stderr=log))
    return url, procs


def ycsb(phase, workload, url, threads, out_file, extra):
    jvm = []
    if os.name == "nt":
        # JDK's HttpClient opens an internal pipe via a Unix domain socket in the
        # temp dir; that fails when the user profile path has non-ASCII chars
        # (even via its 8.3 short name), so point it at an ASCII directory.
        tmp = tempfile.gettempdir()
        if not tmp.isascii() or "~" in tmp:
            tmp = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Temp")
        jvm.append(f"-Djdk.net.unixdomain.tmpdir={tmp}")
    cmd = ["java", *jvm, "-cp", str(JAR), "site.ycsb.Client", f"-{phase}",
           "-db", "kv.ShardedKVClient", "-P", str(BENCH / "workloads" / workload),
           "-p", f"kv.url={url}", "-threads", str(threads), *extra]
    t = time.time()
    with open(out_file, "w") as f:
        rc = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT).returncode
    if rc != 0:
        sys.exit(f"YCSB failed ({rc}), see {out_file}")
    return time.time() - t


def parse(out_file):
    """[SECTION], metric, value lines -> {section: {metric: value}}"""
    res = {}
    for line in open(out_file):
        m = re.match(r"^\[([A-Z\-_]+)\], ([^,]+), (.+)$", line.strip())
        if m:
            sec, metric, val = m.groups()
            try:
                val = float(val)
            except ValueError:
                continue
            res.setdefault(sec, {})[metric] = val
    return res


def summarize(parsed):
    s = {"throughput_ops_s": parsed.get("OVERALL", {}).get("Throughput(ops/sec)"), "ops": {}}
    for sec, m in parsed.items():
        if sec in ("OVERALL", "CLEANUP") or sec.endswith("-FAILED") or "Operations" not in m:
            continue
        s["ops"][sec] = {
            "count": int(m["Operations"]),
            "avg_us": m.get("AverageLatency(us)"),
            "p95_us": m.get("95thPercentileLatency(us)"),
            "p99_us": m.get("99thPercentileLatency(us)"),
            "errors": int(sum(v for k, v in m.items() if k.startswith("Return=") and k != "Return=OK")),
        }
    return s


def main():
    p = argparse.ArgumentParser()
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--url")
    g.add_argument("--local-shards", type=int)
    p.add_argument("--label", required=True)
    p.add_argument("--threads", type=int, default=16)
    p.add_argument("--recordcount", type=int)
    p.add_argument("--operationcount", type=int)
    a = p.parse_args()

    if not JAR.exists():
        sys.exit(f"{JAR} missing: run `mvn -q package` in {BENCH}")
    out_dir = BENCH / "results" / a.label
    out_dir.mkdir(parents=True, exist_ok=True)
    extra = []
    if a.recordcount:
        extra += ["-p", f"recordcount={a.recordcount}"]
    if a.operationcount:
        extra += ["-p", f"operationcount={a.operationcount}"]

    procs = []
    try:
        if a.local_shards is not None:
            url, procs = start_local(a.local_shards)
            wait_ready(url, a.local_shards)
        else:
            url = a.url.rstrip("/")
            get_json(f"{url}/health")
        health = get_json(f"{url}/health")
        print(f"[{a.label}] target {url}: {health}")

        summary = {"label": a.label, "url": url, "threads": a.threads,
                   "shards": health.get("shards"), "phases": {}}
        phases = [("load", "workloada")] + [("t", w) for w in ORDER]
        for phase, wl in phases:
            name = "load" if phase == "load" else wl
            out = out_dir / f"{name}.txt"
            secs = ycsb(phase, wl, url, a.threads, out, extra)
            s = summarize(parse(out))
            summary["phases"][name] = s
            errs = sum(o["errors"] for o in s["ops"].values())
            print(f"  {name:<10} {s['throughput_ops_s']:>8.0f} ops/s  ({secs:.0f}s, errors: {errs})")

        try:
            summary["records_per_shard"] = {s["shard_id"]: s["records"] for s in get_json(f"{url}/shards")}
        except OSError:
            pass
        (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
        print(f"  -> {out_dir / 'summary.json'}")
    finally:
        for pr in procs:
            pr.terminate()
        for pr in procs:
            pr.wait(timeout=10)


if __name__ == "__main__":
    main()
