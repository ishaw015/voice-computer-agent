"""A local stand-in for Gemini's streaming endpoint, for offline tests (no quota, no network).

Each request's reply follows a script chosen from the prompt text. A script is a list of steps:
    ("headers_after", s)  wait s seconds before sending the response headers
    ("line", text)        send one streamed chunk whose text is `text`
    ("pause", s)          wait s seconds
    ("usage", dict)       extra usageMetadata fields for the chunks that follow (e.g. cachedContentTokenCount)
While waiting, the server watches its socket, so it records the moment the client hangs up."""
from __future__ import annotations

import json
import select
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeGemini:
    def __init__(self, choose_script):
        """choose_script(prompt_text) -> (label, steps)."""
        self.choose_script = choose_script
        self.log: list[dict] = []          # one entry per request
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):  # models.get (connection warm-up)
                body = json.dumps({"name": "models/fake"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace")
                label, steps = fake.choose_script(raw)
                entry = {"label": label, "received": time.perf_counter(), "headers": None,
                         "lines_sent": 0, "hung_up": None, "finished": None}
                with fake._lock:
                    fake.log.append(entry)
                usage = {"promptTokenCount": 10, "candidatesTokenCount": 3, "totalTokenCount": 13}
                try:
                    for kind, val in steps:
                        if kind == "usage":
                            usage = {**usage, **val}
                        elif kind == "headers_after":
                            if fake._wait(self.connection, val, entry):
                                return
                            self.send_response(200)
                            self.send_header("Content-Type", "text/event-stream")
                            self.send_header("Connection", "close")
                            self.end_headers()
                            self.wfile.flush()
                            entry["headers"] = time.perf_counter()
                        elif kind == "pause":
                            if fake._wait(self.connection, val, entry):
                                return
                        elif kind == "line":
                            chunk = {"candidates": [{"content": {"role": "model", "parts": [{"text": val}]}}],
                                     "usageMetadata": usage}
                            self.wfile.write(f"data: {json.dumps(chunk)}\r\n\r\n".encode())
                            self.wfile.flush()
                            entry["lines_sent"] += 1
                    entry["finished"] = time.perf_counter()
                except (ConnectionError, OSError):
                    entry["hung_up"] = entry["hung_up"] or time.perf_counter()
                self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True, name="fake-gemini").start()

    @staticmethod
    def _wait(conn: socket.socket, seconds: float, entry: dict) -> bool:
        """Sleep, but return True as soon as the client closes the connection."""
        end = time.perf_counter() + seconds
        while (left := end - time.perf_counter()) > 0:
            readable, _, _ = select.select([conn], [], [], min(0.02, left))
            if readable:
                try:
                    if conn.recv(1, socket.MSG_PEEK) == b"":
                        entry["hung_up"] = time.perf_counter()
                        return True
                except OSError:
                    entry["hung_up"] = time.perf_counter()
                    return True
        return False

    def entry(self, label: str) -> dict | None:
        with self._lock:
            return next((e for e in reversed(self.log) if e["label"] == label), None)

    def close(self):
        self.server.shutdown()
