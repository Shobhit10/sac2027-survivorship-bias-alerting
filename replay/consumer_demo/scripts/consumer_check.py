"""Consumer check: Alerta 9.1.0 resolve semantics in isolation (no Prometheus), with hand-built Alertmanager payloads.

Posts an Alertmanager v4 webhook payload (status firing) -> ack -> the same alert with status resolved -> firing again,
and records Alerta's status after each step plus the alert's full history. Output: results/consumer_check.json.
  python consumer_check.py
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ALERTA_URL, RESULTS, utc, write_json  # noqa: E402
from driver import S, Run  # noqa: E402


def payload(status, starts, ends="0001-01-01T00:00:00Z"):
    alert = {"status": status,
             "labels": {"alertname": "ConsumerCheck", "severity": "critical", "app": "sock-shop",
                        "monitor": "rq4-consumer-demo"},
             "annotations": {"summary": "consumer check: synthetic page"},
             "startsAt": starts, "endsAt": ends, "generatorURL": "http://127.0.0.1:19120/graph",
             "fingerprint": "0000000000000001"}
    return {"version": "4", "groupKey": '{}:{alertname="ConsumerCheck"}', "truncatedAlerts": 0, "status": status,
            "receiver": "alerta", "groupLabels": {"alertname": "ConsumerCheck"},
            "commonLabels": alert["labels"], "commonAnnotations": alert["annotations"],
            "externalURL": "http://127.0.0.1:19121", "alerts": [alert]}


def main():
    r = Run("consumer_check")
    r.check_ports()
    r.start_postgres()
    steps = []
    try:
        r.start_alerta()
        starts = utc(time.time())

        def status(label, resp):
            a = S.get(f"{ALERTA_URL}/alerts", timeout=10).json()["alerts"][0]
            steps.append({"step": label, "http": resp.status_code, "status": a["status"], "severity": a["severity"]})
            return a

        a = status("AM firing", S.post(f"{ALERTA_URL}/webhooks/prometheus", json=payload("firing", starts), timeout=10))
        status("operator ack", S.put(f"{ALERTA_URL}/alert/{a['id']}/action", json={"action": "ack", "text": "on-call"},
                                     timeout=10))
        time.sleep(1)
        status("AM resolved", S.post(f"{ALERTA_URL}/webhooks/prometheus",
                                     json=payload("resolved", starts, utc(time.time())), timeout=10))
        time.sleep(1)
        status("AM firing again", S.post(f"{ALERTA_URL}/webhooks/prometheus", json=payload("firing", starts),
                                         timeout=10))
        full = S.get(f"{ALERTA_URL}/alert/{a['id']}", timeout=10).json()["alert"]
        man = S.get(f"{ALERTA_URL}/management/manifest", timeout=10).json()
        out = {"alerta_manifest": man, "postgres": r.pg_version, "steps": steps,
               "history": [{k: h.get(k) for k in ("updateTime", "type", "status", "severity", "text")}
                           for h in full["history"]]}
        write_json(RESULTS / "consumer_check.json", out)
        print(json.dumps(out, indent=1))
    finally:
        r.procs.stop_all()
        r.stop_postgres()


if __name__ == "__main__":
    main()
