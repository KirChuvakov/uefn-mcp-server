"""Offline tests for the listener's request checks (0.6.1). No UEFN; a real HTTP server on a free port.

Before 0.6.1 the listener ran any POST from any local client, a web page in the user's browser
included, and `execute_python` runs arbitrary Python. These tests compile the real _MCPHandler and its
checks from uefn_listener.py, serve them on 127.0.0.1 with a fake editor tick that answers queued
commands, and check that:

- a command runs only with the token the listener wrote to listener-<port>.token;
- a missing or wrong token, a non-JSON Content-Type (a browser's text/plain "simple" POST), an Origin
  header and a foreign Host (DNS rebinding) are refused, and nothing reaches the command queue;
- GET (status) needs no token but gets the same Host and Origin checks;
- mcp_server.py reads the token file and sends it, and reports a refusal without resending.

    python tests/test_listener_auth_offline.py        (pytest also collects it)
"""
import hmac
import http.client
import json
import os
import queue
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _listener_ast as la  # noqa: E402

NAMES = ["TOKEN_HEADER", "HTTP_TIMEOUT_SEC", "POLL_INTERVAL_SEC", "PROTOCOL_VERSION", "_token_dir",
         "_token_path", "_write_token", "_remove_token", "_request_refusal", "_MCPHandler"]


class _Listener:
    """The real handler on a free port, a token written to a temp folder, a fake tick answering commands."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="uefn-mcp-auth-")
        os.environ["UEFN_MCP_TOKEN_DIR"] = self.dir
        self.commands = queue.Queue()
        self.ran = []
        self.responses = {}
        self.lock = threading.Lock()
        fake = la.fake_unreal(_mcp_bound_port=0, _mcp_request_counter=0)
        self.ns = la.load(NAMES, fake_unreal=fake, extra={
            "hmac": hmac, "secrets": secrets, "time": time, "BaseHTTPRequestHandler": BaseHTTPRequestHandler,
            "_metrics": {}, "_command_queue": self.commands, "_responses": self.responses,
            "_responses_lock": self.lock, "_log": lambda msg, level="info": None})
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        fake._mcp_bound_port = self.port
        self.token = self.ns["_write_token"](self.port)
        self.server = HTTPServer(("127.0.0.1", self.port), self.ns["_MCPHandler"])
        self.server.auth_token = self.token
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.stop_tick = threading.Event()
        threading.Thread(target=self._tick, daemon=True).start()

    def _tick(self):
        while not self.stop_tick.is_set():
            try:
                req_id, command, params = self.commands.get(timeout=0.05)
            except queue.Empty:
                continue
            self.ran.append(command)
            with self.lock:
                self.responses[req_id] = {"success": True, "result": {"echo": command}}

    def close(self):
        self.stop_tick.set()
        self.server.shutdown()
        self.server.server_close()
        self.ns["_remove_token"](self.port, self.token)
        os.environ.pop("UEFN_MCP_TOKEN_DIR", None)
        shutil.rmtree(self.dir, ignore_errors=True)

    def request(self, method, headers=None, body=None, host=None):
        """Send with exactly these headers (http.client adds only Host and Content-Length)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.putrequest(method, "/", skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        data = body.encode() if isinstance(body, str) else body
        if data is not None:
            conn.putheader("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders(data)
        resp = conn.getresponse()
        out = resp.status, json.loads(resp.read().decode() or "{}")
        conn.close()
        return out


CMD = json.dumps({"command": "execute_python", "params": {"code": "result = 1"}})


def _with_listener(fn):
    lis = _Listener()
    try:
        fn(lis)
    finally:
        lis.close()


def test_token_file_written_and_removed():
    def body(lis):
        path = os.path.join(lis.dir, f"listener-{lis.port}.token")
        with open(path, encoding="ascii") as fh:
            assert fh.read() == lis.token
        assert len(lis.token) >= 40
        lis.ns["_remove_token"](lis.port, "someone-else")
        assert os.path.exists(path), "a token of another listener must not be removed"
    _with_listener(body)


def test_post_with_token_runs():
    def body(lis):
        status, out = lis.request("POST", {"Content-Type": "application/json", "X-UEFN-MCP-Token": lis.token}, CMD)
        assert status == 200 and out == {"success": True, "result": {"echo": "execute_python"}}
        assert lis.ran == ["execute_python"]
    _with_listener(body)


def test_refusals_run_nothing():
    def body(lis):
        good = {"Content-Type": "application/json", "X-UEFN-MCP-Token": lis.token}
        cases = [
            ("no token", {"Content-Type": "application/json"}, None, 401),
            ("wrong token", {"Content-Type": "application/json", "X-UEFN-MCP-Token": "x" * 43}, None, 401),
            ("browser simple POST", {"Content-Type": "text/plain;charset=UTF-8", "Origin": "https://evil.example"},
             None, 403),
            ("text/plain with token", {"Content-Type": "text/plain", "X-UEFN-MCP-Token": lis.token}, None, 415),
            ("no content type", {"X-UEFN-MCP-Token": lis.token}, None, 415),
            ("Origin with token", dict(good, Origin="http://127.0.0.1:1234"), None, 403),
            ("null Origin", dict(good, Origin="null"), None, 403),
            ("rebound Host", good, "evil.example:%d" % lis.port, 403),
            ("Host on another port", good, "127.0.0.1:1", 403),
        ]
        for name, headers, host, want in cases:
            status, out = lis.request("POST", headers, CMD, host=host)
            assert status == want, f"{name}: HTTP {status} {out}"
            assert out["success"] is False and out["error"], name
        assert lis.ran == [], f"a refused request ran: {lis.ran}"
        status, _ = lis.request("POST", good, CMD, host=f"localhost:{lis.port}")
        assert status == 200 and lis.ran == ["execute_python"]
    _with_listener(body)


def test_get_checks_host_and_origin_only():
    def body(lis):
        status, out = lis.request("GET")
        assert status == 200 and out["status"] == "ok" and out["version"] == "0.4.1"
        assert lis.request("GET", {"Origin": "https://evil.example"})[0] == 403
        assert lis.request("GET", host="rebind.evil.example")[0] == 403
    _with_listener(body)


def test_mcp_server_sends_the_token():
    def body(lis):
        sys.path.insert(0, la.ROOT)
        old = os.environ.get("UEFN_MCP_PORT")
        os.environ["UEFN_MCP_PORT"] = "18765"
        try:
            import mcp_server as ms
        finally:
            if old is None:
                os.environ.pop("UEFN_MCP_PORT", None)
            else:
                os.environ["UEFN_MCP_PORT"] = old
        assert ms.TOKEN_HEADER == lis.ns["TOKEN_HEADER"]
        assert ms._read_token(lis.port) == lis.token
        ms._discovered_port = lis.port
        ms._discover_port = lambda: lis.port
        assert ms._send_command("ping_like") == {"echo": "ping_like"}
        assert lis.ran == ["ping_like"]
        lis.server.auth_token = "rotated"  # the file no longer matches: refused, reported once, not resent
        try:
            ms._send_command("execute_python", {"code": "x"})
        except RuntimeError as e:
            assert "HTTP 401" in str(e), e
        else:
            raise AssertionError("a refused command must raise")
        assert lis.ran == ["ping_like"]
    _with_listener(body)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
