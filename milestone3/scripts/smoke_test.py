import argparse
import json
import sys
import time
import urllib.error
import urllib.request

TABLE = "ci_smoke"


def call(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        return e.code, (json.loads(raw) if raw else None)


def check(cond, msg):
    if not cond:
        print(f"FAIL: {msg}")
        sys.exit(1)
    print(f"ok    {msg}")


def wait_ready(base, shards, timeout):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            status, health = call(base, "GET", "/health")
            if status == 200 and health.get("shards") == shards:
                _, listing = call(base, "GET", "/shards")
                if all(s["status"] == "up" for s in listing):
                    print(f"ready after {timeout - (deadline - time.time()):.0f}s: {health}")
                    return
            last = health
        except (urllib.error.URLError, OSError) as e:
            last = repr(e)
        time.sleep(10)
    check(False, f"cluster ready with {shards} shards within {timeout}s (last: {last})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("url")
    p.add_argument("--shards", type=int, required=True)
    p.add_argument("--timeout", type=int, default=600)
    a = p.parse_args()
    base = a.url.rstrip("/")

    wait_ready(base, a.shards, a.timeout)

    status, _ = call(base, "POST", "/tables", {
        "table_name": TABLE, "partition_key_name": "id", "sort_key_name": "ts"})
    check(status in (201, 409), f"register table (status {status})")

    keys = [f"smoke-{i}" for i in range(60)]
    for k in keys:
        status, _ = call(base, "POST", f"/tables/{TABLE}/records",
                         {"partition_key": k, "sort_key": "001", "value": {"k": k}})
        if status != 201:
            check(False, f"CREATE {k} (status {status})")
    check(True, f"CREATE {len(keys)} records")

    status, body = call(base, "POST", f"/tables/{TABLE}/records/read",
                        {"partition_key": "smoke-7", "sort_key": "001"})
    check(status == 200 and body["value"] == {"k": "smoke-7"}, "READ returns the written value")

    status, body = call(base, "POST", f"/tables/{TABLE}/records/exists",
                        {"partition_key": "smoke-7", "sort_key": "001"})
    check(status == 200 and body == {"exists": True}, "EXISTS is true")

    status, body = call(base, "POST", f"/tables/{TABLE}/records/query", {"partition_key": "smoke-7"})
    check(status == 200 and len(body["items"]) == 1, "QUERY returns the partition")

    _, listing = call(base, "GET", "/shards")
    used = [s["shard_id"] for s in listing if (s["records"] or 0) > 0]
    check(a.shards == 1 or len(used) > 1, f"writes spread over shards: {used}")

    for k in keys:
        call(base, "DELETE", f"/tables/{TABLE}/records", {"partition_key": k, "sort_key": "001"})
    status, body = call(base, "POST", f"/tables/{TABLE}/records/exists",
                        {"partition_key": "smoke-7", "sort_key": "001"})
    check(status == 200 and body == {"exists": False}, "DELETE removed the records")

    print("SMOKE TEST PASSED")


if __name__ == "__main__":
    main()
