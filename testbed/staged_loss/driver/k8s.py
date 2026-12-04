"""Minimal in-cluster Kubernetes client (Python standard library only; no kubectl binary in the cluster).

REST (GET/PATCH) with the pod's service-account token and CA, and `exec` over WebSocket (subprotocol
v4.channel.k8s.io: channel 1 = stdout, 2 = stderr, 3 = status). Commands are passed in the URL; no stdin is used.
"""
import base64
import json
import os
import socket
import ssl
import struct
import time
import urllib.parse
import urllib.request

SA = "/var/run/secrets/kubernetes.io/serviceaccount"


class K8s:
    def __init__(self):
        self.host = os.environ.get("KUBERNETES_SERVICE_HOST", "")
        self.port = int(os.environ.get("KUBERNETES_SERVICE_PORT", "443"))
        self.ctx = ssl.create_default_context(cafile=os.path.join(SA, "ca.crt")) if self.host else None

    def _tok(self):
        with open(os.path.join(SA, "token")) as f:
            return f.read().strip()

    def _url(self, path):
        h = f"[{self.host}]" if ":" in self.host else self.host
        return f"https://{h}:{self.port}{path}"

    def req(self, method, path, body=None, ctype="application/json", timeout=60):
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(self._url(path), data=data, method=method,
                                   headers={"Authorization": "Bearer " + self._tok(), "Accept": "application/json",
                                            **({"Content-Type": ctype} if data is not None else {})})
        try:
            with urllib.request.urlopen(r, context=self.ctx, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "{}")
            except Exception:
                return e.code, {"error": str(e)}
        except Exception as e:
            return -1, {"error": repr(e)}

    def get(self, path, retries=2):
        last = None
        for i in range(retries + 1):
            last = self.req("GET", path)
            if last[0] == 200:
                return last
            time.sleep(2 + 2 * i)
        return last

    def pods(self, ns, selector=None):
        q = "?labelSelector=" + urllib.parse.quote(selector) if selector else ""
        return self.get(f"/api/v1/namespaces/{ns}/pods{q}")

    def patch_merge(self, path, body):
        return self.req("PATCH", path, body, "application/merge-patch+json")

    # ------------------------------------------------------------------ exec over WebSocket
    def exec(self, ns, pod, cmd, container=None, timeout=120):
        """Returns (rc, stdout, stderr, info). rc = exit code, or -1 on transport/HTTP failure."""
        q = [("command", c) for c in cmd] + [("stdout", "true"), ("stderr", "true")]
        if container:
            q.append(("container", container))
        path = f"/api/v1/namespaces/{ns}/pods/{pod}/exec?" + urllib.parse.urlencode(q)
        t0 = time.time()
        try:
            raw = socket.create_connection((self.host, self.port), timeout=min(30, timeout))
            s = self.ctx.wrap_socket(raw, server_hostname=self.host)
        except Exception as e:
            return -1, "", "", {"error": "connect " + repr(e)}
        try:
            key = base64.b64encode(os.urandom(16)).decode()
            hdr = (f"GET {path} HTTP/1.1\r\nHost: {self.host}:{self.port}\r\nUpgrade: websocket\r\n"
                   f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                   f"Sec-WebSocket-Protocol: v4.channel.k8s.io\r\nAuthorization: Bearer {self._tok()}\r\n\r\n")
            s.sendall(hdr.encode())
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > 65536:
                    break
            head, _, rest = buf.partition(b"\r\n\r\n")
            status_line = head.split(b"\r\n", 1)[0].decode(errors="replace")
            if " 101 " not in status_line + " ":
                return -1, "", "", {"error": "handshake " + status_line, "body": rest[:500].decode(errors="replace")}
            out, err, st = [], [], None
            self._buf = rest
            deadline = t0 + timeout
            s.settimeout(5)
            frag = b""
            while time.time() < deadline:
                fr = self._frame(s, deadline)
                if fr is None:
                    break
                fin, op, payload = fr
                if op == 0x8:
                    break
                if op == 0x9:
                    self._send(s, 0xA, payload)
                    continue
                if op in (0x1, 0x2, 0x0):
                    frag += payload
                    if not fin:
                        continue
                    payload, frag = frag, b""
                    if not payload:
                        continue
                    ch, data = payload[0], payload[1:]
                    if ch == 1:
                        out.append(data)
                    elif ch == 2:
                        err.append(data)
                    elif ch == 3 and data:
                        st = json.loads(data.decode(errors="replace"))
            else:
                return -1, b"".join(out).decode(errors="replace"), b"".join(err).decode(errors="replace"), \
                    {"error": "timeout", "dt": round(time.time() - t0, 1)}
            rc = -1
            if st is None:
                rc = -1
            elif st.get("status") == "Success":
                rc = 0
            else:
                for c in (st.get("details") or {}).get("causes") or []:
                    if c.get("reason") == "ExitCode":
                        rc = int(c.get("message", "-1"))
            return rc, b"".join(out).decode(errors="replace"), b"".join(err).decode(errors="replace"), \
                {"status": st, "dt": round(time.time() - t0, 1)}
        except Exception as e:
            return -1, "", "", {"error": repr(e), "dt": round(time.time() - t0, 1)}
        finally:
            try:
                self._send(s, 0x8, b"")
                s.close()
            except Exception:
                pass

    def _recv(self, s, n, deadline):
        while len(self._buf) < n:
            if time.time() > deadline:
                raise TimeoutError("ws recv deadline")
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                raise EOFError("ws closed")
            self._buf += chunk
        d, self._buf = self._buf[:n], self._buf[n:]
        return d

    def _frame(self, s, deadline):
        try:
            b0, b1 = self._recv(s, 2, deadline)
        except EOFError:
            return None
        fin, op = b0 & 0x80, b0 & 0x0F
        ln = b1 & 0x7F
        if ln == 126:
            ln = struct.unpack(">H", self._recv(s, 2, deadline))[0]
        elif ln == 127:
            ln = struct.unpack(">Q", self._recv(s, 8, deadline))[0]
        mask = self._recv(s, 4, deadline) if b1 & 0x80 else None
        p = self._recv(s, ln, deadline) if ln else b""
        if mask:
            p = bytes(c ^ mask[i % 4] for i, c in enumerate(p))
        return fin, op, p

    @staticmethod
    def _send(s, op, payload):
        m = os.urandom(4)
        ln = len(payload)
        hdr = bytes([0x80 | op])
        if ln < 126:
            hdr += bytes([0x80 | ln])
        elif ln < 65536:
            hdr += bytes([0x80 | 126]) + struct.pack(">H", ln)
        else:
            hdr += bytes([0x80 | 127]) + struct.pack(">Q", ln)
        s.sendall(hdr + m + bytes(c ^ m[i % 4] for i, c in enumerate(payload)))


def http_json(url, timeout=60, retries=2, method="GET", body=None):
    last = None
    for i in range(retries + 1):
        try:
            data = json.dumps(body).encode() if body is not None else None
            r = urllib.request.Request(url, data=data, method=method,
                                       headers={"Content-Type": "application/json"} if data else {})
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                txt = resp.read().decode()
                try:
                    return resp.status, json.loads(txt)
                except Exception:
                    return resp.status, txt
        except urllib.error.HTTPError as e:
            last = (e.code, e.read().decode(errors="replace")[:2000])
            if e.code < 500:
                return last
        except Exception as e:
            last = (-1, repr(e))
        time.sleep(2 + 2 * i)
    return last


def http_text(url, timeout=60, retries=2):
    for i in range(retries + 1):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.status, resp.read().decode(errors="replace")
        except Exception as e:
            last = (-1, repr(e))
            time.sleep(2 + 2 * i)
    return last
