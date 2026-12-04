"""Tiny Prometheus query helper for the laptop (via kubectl port-forward on 127.0.0.1:19090). Read-only.

  python pq.py 'expr'                 instant query, prints series labels and value
  python pq.py -r 'expr' MIN STEP     range query over the last MIN minutes at STEP seconds
  python pq.py -m 'match[]'           series metadata (labels)
"""
import json
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:19090"


def get(path, params):
    url = BASE + path + "?" + urllib.parse.urlencode(params, doseq=True)
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.load(r)


def main():
    a = sys.argv[1:]
    if a[0] == "-r":
        expr, mins, step = a[1], float(a[2]), a[3]
        now = time.time()
        d = get("/api/v1/query_range", {"query": expr, "start": now - mins * 60, "end": now, "step": step})
        for s in d["data"]["result"]:
            vals = " ".join(f"{time.strftime('%H:%M:%S', time.gmtime(float(t)))}={v}" for t, v in s["values"])
            print(json.dumps(s["metric"]), vals)
    elif a[0] == "-m":
        d = get("/api/v1/series", {"match[]": a[1], "start": time.time() - 300})
        for s in d["data"]:
            print(json.dumps(s))
    else:
        d = get("/api/v1/query", {"query": a[0]})
        if d["data"]["resultType"] in ("vector", "matrix"):
            for s in d["data"]["result"]:
                print(json.dumps(s["metric"]), s.get("value", s.get("values")))
        else:
            print(d["data"])


if __name__ == "__main__":
    main()
