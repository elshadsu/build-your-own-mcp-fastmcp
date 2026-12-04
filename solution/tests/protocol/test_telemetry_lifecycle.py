"""Telemetry lifecycle: no export without an endpoint, a flush on every way out, a clean stdout.

Each test runs the server as a separate process against a small local receiver that records the
POSTs it gets. The server's batch delay is set far beyond the test, so a span only arrives if the
shutdown path flushed it.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

import logtriage

STOP_TIMEOUT = 15
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")


class Receiver:
    def __init__(self) -> None:
        self.paths: list[str] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                owner.paths.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-protobuf")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def receiver():
    running = Receiver()
    yield running
    running.close()


def launch(tmp_path: Path, receiver: Receiver | None, *extra: str, env_extra: dict | None = None) -> subprocess.Popen:
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    (root / "app.log").write_text("2040-01-01T00:00:00.000Z INFO worker ready\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}
    env["OTEL_BSP_SCHEDULE_DELAY"] = "600000"
    env["LOG_TRIAGE_TOKENS"] = "lifecycle-token=tester"
    if receiver is not None:
        env["OTEL_EXPORTER_OTLP_ENDPOINT"] = receiver.url
    env.update(env_extra or {})
    args = [sys.executable, "-m", "logtriage", "--root", str(root), "--reports", str(tmp_path / "reports"), *extra]
    return subprocess.Popen(
        args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )


def send(proc: subprocess.Popen, message: dict) -> None:
    proc.stdin.write((json.dumps(message) + "\n").encode())
    proc.stdin.flush()


def call_list_logs(proc: subprocess.Popen) -> None:
    send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
    assert json.loads(proc.stdout.readline())["id"] == 1
    send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_logs", "arguments": {}}})
    assert json.loads(proc.stdout.readline())["id"] == 2


def finish(proc: subprocess.Popen) -> tuple[bytes, bytes]:
    try:
        out, err = proc.communicate(timeout=STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise
    return out, err


def assert_protocol_only(out: bytes) -> None:
    for line in out.splitlines():
        assert json.loads(line).get("jsonrpc") == "2.0", "stdout carries something other than MCP messages"


def test_the_version_is_0_5_0():
    assert logtriage.__version__ == "0.5.0"


def test_no_endpoint_means_no_export_and_a_clean_exit(tmp_path):
    proc = launch(tmp_path, None)
    call_list_logs(proc)
    proc.stdin.close()
    out, _ = finish(proc)
    assert proc.returncode == 0
    assert_protocol_only(out)


def test_stdin_eof_flushes_the_batch(tmp_path, receiver):
    proc = launch(tmp_path, receiver)
    call_list_logs(proc)
    assert receiver.paths == []  # the batch delay has not passed
    proc.stdin.close()
    out, _ = finish(proc)
    assert proc.returncode == 0
    assert "/v1/traces" in receiver.paths
    assert_protocol_only(out)


@POSIX_ONLY
@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM], ids=["sigint", "sigterm"])
def test_a_signal_over_stdio_flushes_and_exits(tmp_path, receiver, sig):
    proc = launch(tmp_path, receiver)
    call_list_logs(proc)
    proc.send_signal(sig)
    out, _ = finish(proc)
    assert proc.returncode == 0
    assert "/v1/traces" in receiver.paths
    assert_protocol_only(out)


@POSIX_ONLY
@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM], ids=["sigint", "sigterm"])
def test_a_signal_over_http_flushes_and_exits(tmp_path, receiver, sig):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    proc = launch(tmp_path, receiver, "--http", f"127.0.0.1:{port}")
    try:
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("the HTTP server did not start listening")
        import urllib.request

        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/mcp", data=body, method="POST",
            headers={"Authorization": "Bearer lifecycle-token", "Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream"},
        )
        try:
            urllib.request.urlopen(request, timeout=10).close()
        except OSError:
            pass
        proc.send_signal(sig)
        out, _ = finish(proc)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert "/v1/traces" in receiver.paths
    assert out == b""


def test_an_unreachable_receiver_is_reported_without_endpoint_or_headers(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]  # closed again: nothing listens here
    marker = "otlp-credential-marker"
    proc = launch(tmp_path, None, env_extra={
        "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{port}",
        "OTEL_EXPORTER_OTLP_HEADERS": f"authorization=Bearer {marker}",
    })
    call_list_logs(proc)
    proc.stdin.close()
    started = time.monotonic()
    out, err = finish(proc)
    assert time.monotonic() - started < 10, "the flush is bounded"
    assert_protocol_only(out)
    text = err.decode("utf-8", "replace")
    for secret in (marker, "Bearer", str(port)):
        assert secret not in text, f"stderr names {secret!r}"
