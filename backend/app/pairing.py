"""One short-lived website session for the loopback desktop process."""
import re
import secrets
import time
from threading import Lock

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import Response

SITE = "https://windows-skydive.vercel.app"
BASE = "/api/skydive"
router = APIRouter(prefix=BASE)
READ = re.compile(r"/(?:pair-ping|status|whatsapp-draft|catalog|app-packs|sessions(?:/[\w-]+(?:/events)?)?)")
WRITE = re.compile(r"/(?:pair|disconnect|voice/(?:intent|transcribe)|sessions|sessions/[\w-]+/(?:confirm|verify-receipt)|abort|whatsapp-draft/confirm)")
LOCAL = re.compile(r"http://(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?")
HOST = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\]|testserver)(?::\d+)?")


class Pairing:
    def __init__(self):
        self.lock = Lock()
        self.clear()

    def clear(self):
        with self.lock:
            self.code = self.token = ""
            self.until = self.expires = self.attempts = 0

    def generate(self):
        with self.lock:
            self.code = f"{secrets.randbelow(100_000_000):08d}"
            self.until = time.monotonic() + 90
            self.attempts = 5
            return self.code

    def redeem(self, code):
        with self.lock:
            if self.attempts > 0 and time.monotonic() < self.until:
                self.attempts -= 1
                if secrets.compare_digest(self.code, code):
                    self.code = ""
                    self.attempts = 0
                    self.token = secrets.token_urlsafe(32)
                    self.expires = time.monotonic() + 3600
                    return self.token
            raise HTTPException(403, "Invalid or expired code")

    def valid(self, auth):
        with self.lock:
            return bool(self.token and time.monotonic() < self.expires and
                        secrets.compare_digest(auth.encode(), ("Bearer " + self.token).encode()))


pairing = Pairing()


class Code(BaseModel):
    code: str = Field(pattern=r"^[0-9]{8}$")


@router.post("/pair-code")
async def issue_code(request: Request):
    origin = request.headers.get("origin", "")
    if not LOCAL.fullmatch(origin) or request.headers.get("x-skydive-local") != "1":
        raise HTTPException(403)
    return {"code": f"{request.scope['server'][1]}-{pairing.generate()}"}


@router.get("/pair-ping")
async def pair_ping():
    """Public loopback reachability probe so Connected Mode detects offline vs blocked vs wrong code."""
    return {"ok": True, "app": "windows-skydive", "version": "1.2.2"}


@router.get("/pair-state")
async def state():
    with pairing.lock:
        remaining = max(0, int(pairing.expires - time.monotonic())) if pairing.token else 0
        code_remaining = max(0, int(pairing.until - time.monotonic())) if pairing.code else 0
    return {
        "connected": remaining > 0,
        "expires_in_sec": remaining,
        "code_expires_in_sec": code_remaining,
    }


@router.post("/pair")
async def connect(payload: Code, request: Request):
    if request.headers.get("origin") != SITE:
        raise HTTPException(403)
    return {"token": pairing.redeem(payload.code)}


@router.post("/disconnect")
async def disconnect():
    pairing.clear()
    return {"connected": False}


class DesktopBoundary:
    """Only the production site may pair. No cookies, credentials in URLs or wildcard CORS."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        origin = headers.get("origin", "")
        local = not origin or LOCAL.fullmatch(origin)
        valid_host = HOST.fullmatch(headers.get("host", ""))
        if scope["type"] == "websocket":
            if not valid_host or not local:
                return await send({"type": "websocket.close", "code": 1008})
            return await self.app(scope, receive, send)

        async def guarded_send(message):
            if message["type"] == "http.response.start":
                h = MutableHeaders(scope=message)
                h["X-Frame-Options"] = "DENY"
                h["Cache-Control"] = "no-store"
                if origin == SITE:
                    h["Access-Control-Allow-Origin"] = SITE
                    h["Vary"] = "Origin, Access-Control-Request-Private-Network"
            await send(message)

        if not valid_host or (not local and origin != SITE):
            return await Response(status_code=403)(scope, receive, send)
        if local:
            if headers.get("sec-fetch-site") == "cross-site":
                return await Response(status_code=403)(scope, receive, send)
            return await self.app(scope, receive, guarded_send)
        path = scope["path"].removeprefix(BASE)
        method = scope["method"]
        verb = headers.get("access-control-request-method") if method == "OPTIONS" else method
        if not scope["path"].startswith(BASE + "/") or not (
            (verb == "GET" and READ.fullmatch(path)) or (verb == "POST" and WRITE.fullmatch(path))
        ):
            return await Response(status_code=403)(scope, receive, guarded_send)
        if method == "OPTIONS":
            return await Response(status_code=204, headers={
                "Access-Control-Allow-Methods": "GET, POST",
                "Access-Control-Allow-Headers": "Authorization, Content-Type",
                "Access-Control-Allow-Private-Network": "true",
                "Access-Control-Max-Age": "120",
            })(scope, receive, guarded_send)
        if path not in ("/pair", "/pair-ping") and not pairing.valid(headers.get("authorization", "")):
            return await Response(status_code=401)(scope, receive, guarded_send)
        scope["paired"] = True
        await self.app(scope, receive, guarded_send)
