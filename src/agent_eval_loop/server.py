"""Local OTLP/HTTP receiver: POST /v1/traces in JSON.

Only the OTLP JSON encoding (no protobuf), so no packages are needed.
On OTel exporters: OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .otel import ingest_otlp
from .recorder import Recorder

log = logging.getLogger("agent_eval_loop")

MAX_BODY = 16 * 1024 * 1024          # after decompression
PROTOBUF_HINT = (
    "This receiver only accepts OTLP/HTTP JSON. Configure the exporter with "
    "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/json."
)


class PayloadTooLarge(Exception):
    pass


def _gunzip(data: bytes) -> bytes:
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    out = d.decompress(data, MAX_BODY + 1)
    if len(out) > MAX_BODY or d.unconsumed_tail:
        raise PayloadTooLarge
    return out


def make_handler(recorder: Recorder):
    class Handler(BaseHTTPRequestHandler):
        server_version = "agent-eval-loop"

        def _reply(self, code: int, body: dict) -> None:
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?")[0] != "/v1/traces":
                self._reply(404, {"message": "Use POST /v1/traces"})
                return
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype in ("application/x-protobuf", "application/protobuf"):
                self._reply(415, {"message": PROTOBUF_HINT})
                return
            if ctype != "application/json":
                self._reply(415, {"message": f"Unsupported Content-Type: {ctype or 'empty'}. "
                                  + PROTOBUF_HINT})
                return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY:
                self._reply(413, {"message": f"Body larger than {MAX_BODY} bytes"})
                return
            data = self.rfile.read(length)
            try:
                if (self.headers.get("Content-Encoding") or "").lower() == "gzip":
                    data = _gunzip(data)
                payload = json.loads(data or b"{}")
                if not isinstance(payload, dict):
                    raise ValueError("expected a JSON object")
            except PayloadTooLarge:
                self._reply(413, {"message": f"Body larger than {MAX_BODY} bytes"})
                return
            except (ValueError, zlib.error) as exc:
                self._reply(400, {"message": f"Invalid JSON: {exc}"})
                return
            accepted, rejected = ingest_otlp(recorder, payload)
            log.info("OTLP: %d spans accepted, %d rejected", accepted, rejected)
            body: dict = {}
            if rejected:
                body["partialSuccess"] = {"rejectedSpans": str(rejected),
                                          "errorMessage": "spans missing traceId, spanId, name or start time"}
            self._reply(200, body)

        def log_message(self, format, *args) -> None:  # silence the per-request log
            log.debug("%s - %s", self.address_string(), format % args)

    return Handler


def is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def make_server(recorder: Recorder, host: str = "127.0.0.1", port: int = 4318) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(recorder))
    server.daemon_threads = True
    return server
