"""checkout-api: the demo workload for the AIOps Essentials course.

A deliberately small HTTP service. Every request to /checkout burns a fixed
amount of CPU time, so CPU usage grows in a straight line with the request
rate. That makes it a predictable target for HPA, Cluster Autoscaler, and the
capacity model built later in the course.

Endpoints:
  /checkout   the "business" endpoint, costs WORK_MS of CPU per request
  /healthz    readiness and liveness probe
  /metrics    Prometheus metrics (http_requests_total, request duration)
"""

import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

PORT = int(os.getenv("PORT", "8080"))
WORK_MS = float(os.getenv("WORK_MS", "3"))  # CPU milliseconds per /checkout request

REQUESTS = Counter(
    "http_requests_total", "HTTP requests handled", ["method", "path", "code"]
)
DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration",
    ["path"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)


def burn_cpu(ms: float) -> None:
    """Spin until this thread has used `ms` of CPU time.

    Thread CPU time (not wall time) keeps the cost per request constant even
    when the node is busy, so CPU per request stays the same under load.
    """
    end = time.thread_time() + ms / 1000.0
    x = 0
    while time.thread_time() < end:
        for i in range(200):
            x = (x * 31 + i) % 1000003


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, body: bytes, ctype: str = "text/plain") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 (http.server naming)
        path = self.path.split("?", 1)[0]
        if path == "/metrics":
            self._send(200, generate_latest(), CONTENT_TYPE_LATEST)
            return
        if path == "/healthz":
            self._send(200, b"ok\n")
            return
        if path == "/checkout":
            start = time.perf_counter()
            burn_cpu(WORK_MS)
            self._send(200, b'{"status":"ok"}\n', "application/json")
            DURATION.labels("/checkout").observe(time.perf_counter() - start)
            REQUESTS.labels("GET", "/checkout", "200").inc()
            return
        self._send(404, b"not found\n")
        REQUESTS.labels("GET", "other", "404").inc()

    def log_message(self, *args):  # keep pod logs quiet under load
        pass


if __name__ == "__main__":
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print(f"checkout-api listening on :{PORT}, {WORK_MS} ms CPU per request", flush=True)
    server.serve_forever()
