"""Minimal loopback HTTP server hosting one shared ONNX classifier engine."""
from __future__ import annotations

import json
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .runtime import LocalClassifierEngine, default_model_dir


class _Handler(BaseHTTPRequestHandler):
    engine: LocalClassifierEngine

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/health":
            self._send_json(200, self.engine.health())
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] != "/predict":
            self._send_json(404, {"error": "not_found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0 or length > 2_000_000:
                self._send_json(400, {"error": "invalid_content_length"})
                return
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                self._send_json(400, {"error": "payload_must_be_object"})
                return
            task = str(payload.get("task") or "").strip()
            record = payload.get("record")
            if not task or not isinstance(record, dict):
                self._send_json(400, {"error": "task_and_record_required"})
                return
            result = self.engine.predict(task, record)
            self._send_json(200, result)
        except KeyError as exc:
            self._send_json(404, {"error": str(exc)})
        except Exception as exc:
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})


def run_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8788,
    model_dir: str | None = None,
    intra_op_threads: int = 2,
) -> int:
    engine = LocalClassifierEngine(model_dir or default_model_dir(), intra_op_threads=intra_op_threads)
    handler = type("LocalClassifierHandler", (_Handler,), {"engine": engine})
    server = ThreadingHTTPServer((host, port), handler)

    def _shutdown(_signum: int, _frame: Any) -> None:
        server.shutdown()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    print(
        f"[odaily] local classifier server started host={host} port={port} "
        f"version={engine.version} heads={','.join(sorted(engine.heads.keys()))}",
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(run_server())
