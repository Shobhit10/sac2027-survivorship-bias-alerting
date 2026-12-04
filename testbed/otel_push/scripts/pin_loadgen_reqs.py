"""Build a hash-pinned requirements file for the load generator from PyPI's JSON API (official distribution).
Low rate: one request every 2 s; honours 429 Retry-After. Writes manifests/loadgen-requirements.txt."""
import json
import os
import time
import urllib.error
import urllib.request

PKGS = """certifi 2026.7.22
charset-normalizer 3.5.2
googleapis-common-protos 1.75.5
idna 3.20
opentelemetry-api 1.45.1
opentelemetry-exporter-http-transport 0.66b1
opentelemetry-exporter-otlp-common 0.66b1
opentelemetry-exporter-otlp-proto-common 1.45.1
opentelemetry-exporter-otlp-proto-http 1.45.1
opentelemetry-instrumentation 0.66b1
opentelemetry-instrumentation-requests 0.66b1
opentelemetry-proto 1.45.1
opentelemetry-sdk 1.45.1
opentelemetry-semantic-conventions 0.66b1
opentelemetry-util-http 0.66b1
packaging 26.3
protobuf 7.36.2
requests 2.34.2
typing_extensions 4.16.0
urllib3 2.8.0
wrapt 2.5.1"""

out = []
for line in PKGS.splitlines():
    name, ver = line.split()
    url = f"https://pypi.org/pypi/{name}/{ver}/json"
    for attempt in range(5):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                d = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(int(e.headers.get("Retry-After", "10")))
                continue
            raise
    hashes = sorted({u["digests"]["sha256"] for u in d["urls"]})
    out.append(f"{name}=={ver} " + " ".join(f"--hash=sha256:{h}" for h in hashes))
    print(name, ver, len(hashes))
    time.sleep(2)
path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "manifests", "loadgen-requirements.txt")
with open(path, "w", newline="\n") as f:
    f.write("# hash-pinned (PyPI JSON API sha256 of every published file of the exact version)\n" + "\n".join(out) + "\n")
print("written", path)
