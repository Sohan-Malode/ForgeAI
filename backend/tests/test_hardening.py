import asyncio, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.hardening import Hardening

async def echo_app(scope, receive, send):
    """A tiny app: reads the whole body and answers with how many bytes it got."""
    n = 0
    while True:
        m = await receive()
        n += len(m.get("body", b""))
        if not m.get("more_body"): break
    body = str(n).encode()
    extra = [(b"content-security-policy", b"sandbox")] if scope["path"].endswith("/preview/") else []
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", str(len(body)).encode()), *extra]})
    await send({"type": "http.response.body", "body": body})

HOSTS = {"localhost", "127.0.0.1", "::1"}
ORIGINS = {"http://localhost:5173", "http://127.0.0.1:5173", "http://127.0.0.1:8000"}

def call(method="GET", path="/api/x", host="127.0.0.1:8000", origin=None, body=b"", chunks=None, content_length=True, **kw):
    app = Hardening(echo_app, allowed_hosts=HOSTS, allowed_origins=ORIGINS, **kw)
    headers = [(b"host", host.encode())] if host is not None else []
    if origin is not None: headers.append((b"origin", origin.encode()))
    parts = chunks if chunks is not None else [body]
    if content_length: headers.append((b"content-length", str(sum(len(p) for p in parts)).encode()))
    scope = {"type": "http", "method": method, "path": path, "headers": headers}
    queue = [{"type": "http.request", "body": p, "more_body": i < len(parts) - 1} for i, p in enumerate(parts)]
    sent = []
    async def receive(): return queue.pop(0) if queue else {"type": "http.disconnect"}
    async def send(m): sent.append(m)
    asyncio.run(app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], {k.decode(): v.decode() for k, v in start["headers"]}, b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")

class HostTests(unittest.TestCase):
    def test_only_localhost_names_are_served(self):
        for host in ["127.0.0.1:8000", "localhost:5173", "LOCALHOST", "[::1]:8000", "127.0.0.1", "localhost:80"]:
            self.assertEqual(call(host=host)[0], 200, host)
        for host in ["evil.example.com", "evil.example.com:8000", "127.0.0.1.evil.com", "localhost.evil.com:8000", "192.168.1.5:8000", "", None, "0.0.0.0:8000"]:
            self.assertEqual(call(host=host)[0], 400, host)

class OriginTests(unittest.TestCase):
    def test_cross_site_writes_are_refused_but_own_origins_and_tools_work(self):
        for method in ["POST", "PUT", "PATCH", "DELETE"]:
            for origin in ["http://evil.example.com", "https://127.0.0.1:5173", "http://127.0.0.1:5174", "null", "http://localhost:5173.evil.com"]:
                self.assertEqual(call(method, origin=origin)[0], 403, f"{method} {origin}")
            for origin in ["http://localhost:5173", "http://127.0.0.1:5173", "http://127.0.0.1:8000/", "HTTP://LOCALHOST:5173"]:
                self.assertEqual(call(method, origin=origin)[0], 200, f"{method} {origin}")
            self.assertEqual(call(method)[0], 200)   # no Origin header: curl, httpx, the smoke test
    def test_reads_are_not_blocked_by_origin(self):
        self.assertEqual(call("GET", origin="http://evil.example.com")[0], 200)   # CORS keeps the response unreadable

class SizeTests(unittest.TestCase):
    def test_json_bodies_are_small_uploads_are_larger(self):
        self.assertEqual(call("POST", body=b"x" * 900_000)[0], 200)
        self.assertEqual(call("POST", body=b"x" * 1_100_000)[0], 413)
        self.assertEqual(call("POST", path="/api/files", body=b"x" * 5_000_000)[0], 200)
        self.assertEqual(call("POST", path="/api/files", body=b"x" * 27_000_000)[0], 413)
        self.assertEqual(call("GET", body=b"x" * 2_000_000)[0], 200)   # reads carry no body in practice
    def test_streamed_bodies_without_a_content_length_are_cut_off_too(self):
        status, _, _ = call("POST", chunks=[b"x" * 400_000] * 4, content_length=False); self.assertEqual(status, 413)
        status, _, body = call("POST", chunks=[b"x" * 200_000] * 4, content_length=False); self.assertEqual((status, body), (200, b"800000"))
    def test_limits_are_configurable(self):
        self.assertEqual(call("POST", body=b"x" * 300, max_body=200)[0], 413); self.assertEqual(call("POST", body=b"x" * 100, max_body=200)[0], 200)

class HeaderTests(unittest.TestCase):
    def test_security_headers(self):
        _, h, _ = call("GET"); self.assertEqual(h["x-content-type-options"], "nosniff"); self.assertEqual(h["referrer-policy"], "no-referrer"); self.assertEqual(h["x-frame-options"], "DENY")
    def test_the_preview_keeps_its_own_frame_policy(self):
        _, h, _ = call("GET", path="/api/projects/x/preview/"); self.assertNotIn("x-frame-options", h); self.assertEqual(h["content-security-policy"], "sandbox"); self.assertEqual(h["x-content-type-options"], "nosniff")
    def test_refusals_carry_headers_too(self):
        status, h, _ = call("GET", host="evil.example.com"); self.assertEqual(status, 400); self.assertEqual(h["x-content-type-options"], "nosniff")
    def test_non_http_scopes_pass_through(self):
        seen = []
        async def app(scope, receive, send): seen.append(scope["type"])
        asyncio.run(Hardening(app, allowed_hosts=HOSTS, allowed_origins=ORIGINS)({"type": "lifespan"}, None, None)); self.assertEqual(seen, ["lifespan"])

if __name__ == "__main__": unittest.main()
