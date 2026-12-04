"""Render the long-loss Job + code ConfigMap for one stream (LONGLOSS_PROTOCOL.md §5) from the stream's confirmatory
A4 manifests. python infra/render_ll.py <2|3> <hard_stop_utc> <deadline_utc>  (from v2c_live) -> infra/out_ll/"""
import copy
import datetime
import hashlib
import json
import pathlib
import sys

LIVE = pathlib.Path(__file__).resolve().parent.parent
A4 = LIVE / "infra" / "out_a4"
OUT = LIVE / "infra" / "out_ll"
OUT.mkdir(exist_ok=True)
n, hard_stop, deadline = sys.argv[1], sys.argv[2], sys.argv[3]


def docs(p):
    s, dec, i, out = p.read_text(encoding="utf-8"), json.JSONDecoder(), 0, []
    while i < len(s):
        while i < len(s) and s[i] in " \r\n\t-":
            i += 1
        if i >= len(s):
            break
        o, i = dec.raw_decode(s, i)
        out.extend(o.get("items", [o]))
    return out


def ts(u):
    return datetime.datetime.strptime(u, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()


job = docs(A4 / f"a4-60-driver-job-ss{n}.yaml")[0]
cm_old = [d for d in docs(A4 / f"a4-50-driver-cfg-ss{n}.yaml") if d["kind"] == "ConfigMap"][0]
files = {k: v for k, v in cm_old["data"].items() if k not in ("driver_v2c_a3.py", "plan.json", "assign.json")}
print("carried over from the confirmatory code ConfigMap:", sorted(files), file=sys.stderr)
files.update({"driver_v2c_ll.py": (LIVE / "driver" / "driver_v2c_ll.py").read_text(encoding="utf-8"),
              "plan.json": (LIVE / "driver" / f"plan_ll_ss{n}.json").read_text(encoding="utf-8")})
assert (LIVE / "driver" / "inj_v2c_eph.sh").read_text(encoding="utf-8") == files["inj_v2c_eph.sh"], "injector differs"
cm = {"apiVersion": "v1", "kind": "ConfigMap",
      "metadata": {"name": f"v2c-ll-ss{n}-code", "namespace": "ps-v2c",
                   "labels": {"app.kubernetes.io/part-of": "paper-s-v2c-live", "paper-s/study": "longloss"}},
      "data": files}
j = copy.deepcopy(job)
j["metadata"]["name"] = f"v2c-ll-ss{n}"
j["metadata"]["labels"]["paper-s/study"] = "longloss"
now = datetime.datetime.now(datetime.timezone.utc).timestamp()
j["spec"]["activeDeadlineSeconds"] = int(ts(deadline) - now)
assert 3600 < j["spec"]["activeDeadlineSeconds"] < 8 * 3600
tpl = j["spec"]["template"]
tpl["metadata"]["labels"]["app"] = f"v2c-ll-ss{n}"
spec = tpl["spec"]
pr = spec["initContainers"][0]
assert pr["name"] == "prober"
pr["command"][2] = pr["command"][2].replace("mkdir -p /results/prober", "mkdir -p /results/longloss/prober") \
    .replace(">> /results/prober/probe_", ">> /results/longloss/prober/probe_")
assert pr["command"][2].count("/results/longloss/prober") == 2
d = spec["containers"][0]
d["command"] = ["python3", "-u", "/code/driver_v2c_ll.py", "run"]
env = {e["name"]: e["value"] for e in d["env"]}
env.update(PLAN="/code/plan.json", RESULTS="/results/longloss", SMOKE_GATE="0", MAX_RERUNS="1",
           HARD_STOP_EPOCH=str(int(ts(hard_stop))))
env.pop("ASSIGN", None)
d["env"] = [{"name": k, "value": v} for k, v in env.items()]
for v in spec["volumes"]:
    if v["name"] == "code":
        v["configMap"]["name"] = f"v2c-ll-ss{n}-code"
(OUT / f"ll-cfg-ss{n}.json").write_text(json.dumps(cm, indent=1), newline="\n")
(OUT / f"ll-job-ss{n}.json").write_text(json.dumps(j, indent=1), newline="\n")
man = {f: hashlib.sha256(c.encode()).hexdigest() for f, c in files.items()}
man.update(job_env=env, activeDeadlineSeconds=j["spec"]["activeDeadlineSeconds"], rendered_utc=datetime.datetime.now(
    datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), node=spec["affinity"]["nodeAffinity"])
(OUT / f"MANIFEST_LL_ss{n}.json").write_text(json.dumps(man, indent=1), newline="\n")
print(json.dumps({k: v for k, v in man.items() if k != "node"}, indent=1))
