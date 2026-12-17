"""Protections for a local API that a web browser can reach. Pure ASGI middleware, stdlib only.

 * Host check: only localhost names are served (stops DNS-rebinding, where a hostile website makes the browser talk to
   127.0.0.1 under its own name).
 * Origin check: a browser always sends Origin on cross-site writes; those from any site other than ForgeAI's own are
   refused, so a web page you happen to visit cannot start, stop or delete things.
 * Body size limits: small for normal requests, larger only for file uploads.
 * Security headers on every response.
"""
from __future__ import annotations

UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


class BodyTooLarge(Exception):
    pass


def _hostname(host: str) -> str:
    host = host.strip().lower()
    if host.startswith("["):                      # [::1]:8000
        return host[1:].split("]")[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class Hardening:
    def __init__(self, app, *, allowed_hosts: set[str], allowed_origins: set[str], max_body: int = 1_000_000,
                 upload_prefixes: tuple[str, ...] = ("/api/files",), upload_max: int = 26_000_000):
        self.app = app
        self.hosts = {h.lower() for h in allowed_hosts}
        self.origins = {o.lower().rstrip("/") for o in allowed_origins}
        self.max_body, self.upload_prefixes, self.upload_max = max_body, upload_prefixes, upload_max

    @staticmethod
    async def _reply(send, status: int, text: str) -> None:
        body = text.encode()
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode()),
            (b"x-content-type-options", b"nosniff"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope["headers"]}
        host = _hostname(headers.get(b"host", b"").decode("latin-1"))
        if host not in self.hosts:
            await self._reply(send, 400, "Invalid host header")
            return
        path, method = scope.get("path", ""), scope["method"]
        limit = None
        if method in UNSAFE:
            origin = headers.get(b"origin")
            if origin is not None and origin.decode("latin-1").lower().rstrip("/") not in self.origins:
                await self._reply(send, 403, "Cross-site requests are not allowed")
                return
            limit = self.upload_max if path.startswith(self.upload_prefixes) else self.max_body
            declared = headers.get(b"content-length")
            if declared and declared.isdigit() and int(declared) > limit:
                await self._reply(send, 413, "Request body is too large")
                return

        total = 0
        started = False

        async def limited_receive():
            nonlocal total
            msg = await receive()
            if limit is not None and msg["type"] == "http.request":
                total += len(msg.get("body", b""))
                if total > limit:
                    raise BodyTooLarge()
            return msg

        async def secured_send(msg):
            nonlocal started
            if msg["type"] == "http.response.start":
                started = True
                h = list(msg.get("headers", []))
                names = {k.lower() for k, _ in h}
                for k, v in ((b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer")):
                    if k not in names:
                        h.append((k, v))
                if b"x-frame-options" not in names and b"content-security-policy" not in names:
                    h.append((b"x-frame-options", b"DENY"))   # the project preview sets its own frame policy
                msg = {**msg, "headers": h}
            await send(msg)

        try:
            await self.app(scope, limited_receive, secured_send)
        except BodyTooLarge:
            if not started:
                await self._reply(send, 413, "Request body is too large")
