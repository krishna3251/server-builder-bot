"""Read-only review server. The editor produces a local file, never Discord writes."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import discord
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from server_builder_plans import MAX_PLAN_BYTES, TITLES, catalog_plan, parse_plan
from services.structural_history import History

API = "https://discord.com/api/v10"


class DiscordLogin:
    def __init__(self):
        self.client_id = os.environ["DASHBOARD_CLIENT_ID"]
        self.secret = os.environ["DASHBOARD_CLIENT_SECRET"]
        self.redirect = os.environ["DASHBOARD_REDIRECT"]
        url = urlsplit(self.redirect)
        if url.scheme != "https" or not url.hostname or url.path != "/callback" or url.query or url.fragment:
            raise ValueError("Use an HTTPS callback ending in /callback.")

    def login(self, state):
        return "https://discord.com/oauth2/authorize?" + urlencode({
            "client_id": self.client_id, "redirect_uri": self.redirect, "response_type": "code",
            "scope": "identify guilds", "state": state,
        })

    async def exchange(self, code):
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(API + "/oauth2/token", data={
                "client_id": self.client_id, "client_secret": self.secret, "grant_type": "authorization_code",
                "code": code, "redirect_uri": self.redirect,
            })
            response.raise_for_status()
            data = response.json()
            return data["access_token"], min(900, int(data["expires_in"]))

    async def guilds(self, token):
        async with httpx.AsyncClient(timeout=8) as client:
            result = await client.get(API + "/users/@me/guilds", headers={"Authorization": "Bearer " + token})
            result.raise_for_status()
            return result.json()


def simulate(snapshot, target, roles):
    """Simulate base permissions and role overwrites only, without member-specific data."""
    resources = {str(item["id"]): item for item in snapshot["resources"]}
    if target not in resources or resources[target]["kind"] not in ("text", "voice", "forum", "stage", "news"):
        raise HTTPException(400, "Unknown channel")
    audio = resources[target]["kind"] in ("voice", "stage")
    value = snapshot["everyone_permissions"]
    for key in roles:
        if key not in resources or resources[key]["kind"] != "role":
            raise HTTPException(400, "Unknown role")
        value |= resources[key]["settings"]["permissions"]
    if discord.Permissions(value).administrator:
        return {"view": True, "post": True, "connect": audio}
    allow = deny = 0
    for source, grant, block in resources[target]["access"]:
        if source == snapshot["guild"]:
            value = (value & ~block) | grant
        elif str(source) in roles:
            allow |= grant
            deny |= block
    permissions = discord.Permissions((value & ~deny) | allow)
    return {"view": permissions.view_channel, "post": permissions.view_channel and permissions.send_messages,
            "connect": audio and permissions.view_channel and permissions.connect}


def create_app(provider=None, directory=None):
    provider = provider or DiscordLogin()
    root = Path(directory or os.environ.get("BOT_DATA_DIR", "data"))
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    sessions = {}
    pending = {}

    @app.middleware("http")
    async def prevent_caching(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    def prune():
        now = time.monotonic()
        for store in (pending, sessions):
            for key, (_, expiry) in list(store.items()):
                if now >= expiry:
                    del store[key]

    @app.get("/login")
    async def login():
        prune()
        if len(pending) >= 512:
            raise HTTPException(429)
        state = secrets.token_urlsafe(32)
        nonce = secrets.token_urlsafe(32)
        pending[nonce] = (state, time.monotonic() + 300)
        response = RedirectResponse(provider.login(state), status_code=303)
        response.set_cookie("__Host-login", nonce, secure=True, httponly=True, samesite="lax", max_age=300)
        return response

    @app.get("/callback")
    async def callback(request: Request, state: str, code: str):
        prune()
        check = pending.pop(request.cookies.get("__Host-login"), None)
        if not check or not state.isascii() or not secrets.compare_digest(check[0], state):
            raise HTTPException(403)
        try:
            token, lifetime = await provider.exchange(code)
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise HTTPException(401, "Sign in again.") from None
        key = secrets.token_urlsafe(32)
        sessions[key] = (token, time.monotonic() + lifetime)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("__Host-login", secure=True, httponly=True)
        response.set_cookie("__Host-session", key, secure=True, httponly=True, samesite="lax", max_age=lifetime)
        return response

    @app.post("/logout")
    async def logout(request: Request):
        sessions.pop(request.cookies.get("__Host-session"), None)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie("__Host-session", secure=True, httponly=True)
        return response

    async def authorized(request):
        prune()
        session = sessions.get(request.cookies.get("__Host-session"))
        if not session:
            raise HTTPException(401)
        try:
            guilds = await provider.guilds(session[0])
            return {str(g["id"]): g["name"] for g in guilds if g.get("owner") is True
                    or discord.Permissions(int(g["permissions"])).administrator}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise HTTPException(403, "Cannot verify server access.") from None

    async def latest(request, guild_id):
        if not guild_id.isdecimal() or guild_id not in await authorized(request):
            raise HTTPException(403)
        try:
            rows = await History(root, int(guild_id)).read()
        except (OSError, ValueError):
            raise HTTPException(503, "Snapshot unavailable.") from None
        if not rows:
            raise HTTPException(404, "Save a snapshot in Discord first.")
        return rows[0]

    @app.get("/api/guilds")
    async def index(request: Request):
        return {"guilds": await authorized(request), "catalog": TITLES}

    @app.get("/api/guilds/{guild_id}")
    async def detail(request: Request, guild_id: str):
        row = await latest(request, guild_id)
        return {"timestamp": row["timestamp"], "resources": [
            {"id": str(r["id"]), "kind": r["kind"], "name": r["name"],
             "parent": str(r["parent"]) if r["parent"] else None, "position": r["position"]}
            for r in row["resources"]]}

    @app.get("/api/guilds/{guild_id}/simulate")
    async def simulation(request: Request, guild_id: str, channel: str, roles: str = ""):
        return simulate(await latest(request, guild_id), channel, set(roles.split(",")) - {""})

    @app.get("/api/guilds/{guild_id}/progress")
    async def progress(request: Request, guild_id: str):
        if guild_id not in await authorized(request) or not guild_id.isdecimal():
            raise HTTPException(403)
        if os.environ.get("BUILDER_DATABASE_URL"):
            return {"status": "Use /server_history for SQL builds"}
        try:
            raw = await asyncio.to_thread((root / "builder_tools.json").read_text, encoding="utf-8")
            state = json.loads(raw).get(guild_id, {})
        except FileNotFoundError:
            state = {}
        journal = state.get("journal", {})
        return {"status": state.get("build_status", "none"), "receipts": len(journal.get("created", {})),
                "operations": len(journal.get("operations", []))}

    @app.get("/api/catalog/{key}")
    async def template(request: Request, key: str):
        await authorized(request)
        if key not in TITLES:
            raise HTTPException(404)
        return catalog_plan(key)

    @app.post("/api/validate")
    async def validate(request: Request):
        await authorized(request)
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_PLAN_BYTES:
                raise HTTPException(413)
            data.extend(chunk)
        try:
            plan = parse_plan(data.decode("utf-8"))
            json.dumps(plan, ensure_ascii=False, allow_nan=False).encode("utf-8")
            return plan
        except (ValueError, RecursionError) as error:
            detail = str(error)[:300].encode("utf-8", errors="replace").decode()
            raise HTTPException(400, detail) from None

    static = Path(__file__).parent / "dist"
    if static.is_dir():
        app.mount("/", StaticFiles(directory=static, html=True))
    return app
