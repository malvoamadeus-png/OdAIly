"""Minimal loopback HTTP server hosting the 3-model ONNX equity news jury."""
from __future__ import annotations

import json
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .runtime import EquityJuryEngine, default_jury_model_dir


class _Handler(BaseHTTPRequestHandler):
    engine: EquityJuryEngine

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
        if self.path.split("?", 1)[0] != "/score":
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
            title = str(payload.get("title") or "").strip()
            content = str(payload.get("content") or "").strip()
            raw_text = str(payload.get("text") or "").strip()
            text = raw_text or (f"{title}. {content}".strip(". ") if title or content else "")
            if not text:
                self._send_json(400, {"error": "text_or_title_required"})
                return
            threshold_raw = payload.get("threshold")
            threshold = float(threshold_raw) if threshold_raw is not None else None
            result = self.engine.score(text, threshold=threshold)
            self._send_json(200, result)
        except Exception as exc:
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})


def run_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8789,
    model_dir: str | None = None,
    intra_op_threads: int = 2,
) -> int:
    engine = EquityJuryEngine(model_dir or default_jury_model_dir(), intra_op_threads=intra_op_threads)
    handler = type("EquityJuryHandler", (_Handler,), {"engine": engine})
    server = ThreadingHTTPServer((host, port), handler)

    def _shutdown(_signum: int, _frame: Any) -> None:
        server.shutdown()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    print(
        f"[odaily] equity jury server started host={host} port={port} "
        f"version={engine.version} jurors={','.join(sorted(engine.jurors.keys()))} "
        f"threshold={engine.default_threshold}",
        flush=True,
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(run_server())
