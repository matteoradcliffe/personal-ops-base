"""Run the local Personal Ops dashboard."""

from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Event, Thread
import warnings
import webbrowser

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn

from auth import OwnerAuth, SESSION_COOKIE, SESSION_MAX_AGE_SECONDS
from budget_routes import create_budget_router
from diary_routes import create_diary_router
from roadmap_routes import create_roadmap_router
from owner_profile import (
    ACCENT_OPTIONS,
    AVATAR_MEDIA_TYPE,
    MAX_AVATAR_BYTES,
    MOOD_OPTIONS,
    THEME_OPTIONS,
    ProfileStore,
)
from plan import PersonalPlan
from todos import PersonalTodoStore


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
DEFAULT_PORT = 8765
LOGIN_COOKIE = "personal_ops_login"
LOGIN_TOKEN_MAX_AGE = 600
_AVATAR_REQUEST_LIMIT = MAX_AVATAR_BYTES + 16_384
_LARGE_AVATAR_REQUEST = "The photo exceeds the 10 MB limit."


def data_directory(directory: Path | None = None) -> Path:
    destination = Path(directory or os.getenv("OPS_BASE_DATA_DIR") or Path.home() / ".personal-ops-base")
    destination = destination.expanduser().resolve()
    if destination.is_relative_to(ROOT):
        raise ValueError("Choose a data directory outside the source checkout.")
    return destination


def _match(left: str | None, right: str | None) -> bool:
    return bool(left and right and secrets.compare_digest(left.encode(), right.encode()))


def _demo_records(todos: PersonalTodoStore, plan: PersonalPlan) -> None:
    todos.create("Outline a presentation")
    finished = todos.create("Pick a study topic")
    todos.toggle(finished.todo_id)
    _, revision = plan.read()
    plan.save(
        "# Sample plan\n\n## This week\n- Set aside time to read.\n- Try a 25-minute focus session.\n",
        revision,
    )


async def _avatar_stream(request: Request):
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > _AVATAR_REQUEST_LIMIT:
            raise MultiPartException(_LARGE_AVATAR_REQUEST)
        yield chunk


def create_app(directory: Path | None = None, *, demo: bool = False) -> FastAPI:
    if demo and directory is None:
        raise ValueError("Demo mode requires a temporary data directory.")
    directory = data_directory(directory)
    todos = PersonalTodoStore(directory / "tasks.json")
    plan = PersonalPlan(directory / "plan.md")
    profile = ProfileStore(directory / "profile.sqlite3")
    owner = None if demo else OwnerAuth(directory)
    if owner is not None and not owner.is_initialized:
        raise ValueError("Run dashboard.py --setup to set your dashboard password.")
    if demo:
        _demo_records(todos, plan)
        profile.update_preferences("Sample Owner", "system", "forest")
        profile.set_mood(MOOD_OPTIONS[0][0])
    demo_token = secrets.token_urlsafe(32)
    login_token = secrets.token_urlsafe(32)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", HOST])
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    templates = Jinja2Templates(directory=ROOT / "templates")

    @app.middleware("http")
    async def private_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        diary_page = request.url.path == "/diary"
        response.headers["Permissions-Policy"] = "microphone=(self)" if diary_page else "microphone=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
            + ("; media-src 'self' blob:; connect-src 'self'" if diary_page else "")
        )
        return response

    def session_csrf(request: Request) -> str | None:
        return demo_token if owner is None else owner.session(request.cookies.get(SESSION_COOKIE))

    def authorize(request: Request, value: str) -> None:
        token = session_csrf(request)
        if token is None:
            raise HTTPException(401, "Sign in to your dashboard.")
        if not _match(value, token):
            raise HTTPException(403, "Reload the dashboard and try again.")

    def login_form(request: Request, *, error: str = "", status_code: int = 200):
        response = templates.TemplateResponse(
            request=request, name="login.html", context={"login_token": login_token, "error": error},
            status_code=status_code,
        )
        response.set_cookie(
            LOGIN_COOKIE, login_token, max_age=LOGIN_TOKEN_MAX_AGE, httponly=True, samesite="strict",
        )
        return response

    @app.get("/login", response_class=HTMLResponse)
    def login(request: Request):
        if session_csrf(request) is not None:
            return RedirectResponse("/", status_code=303)
        return login_form(request)

    @app.post("/login")
    def sign_in(request: Request, password: str = Form(), csrf: str = Form()):
        if owner is None:
            return RedirectResponse("/", status_code=303)
        if not _match(csrf, login_token) or not _match(csrf, request.cookies.get(LOGIN_COOKIE)):
            raise HTTPException(403, "Reload the sign-in page and try again.")
        client_key = request.client.host if request.client else HOST
        token = owner.login(password, client_key)
        if token is None:
            return login_form(request, error="Sign-in failed. Check your password or try again shortly.", status_code=401)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(LOGIN_COOKIE, httponly=True, samesite="strict")
        response.set_cookie(
            SESSION_COOKIE, token, max_age=SESSION_MAX_AGE_SECONDS, httponly=True, samesite="strict",
        )
        return response

    @app.post("/logout")
    def sign_out(request: Request, csrf: str = Form()):
        authorize(request, csrf)
        if owner is not None:
            owner.logout(request.cookies.get(SESSION_COOKIE))
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="strict")
        return response

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        token = session_csrf(request)
        if token is None:
            return RedirectResponse("/login", status_code=303)
        content, revision = plan.read()
        return templates.TemplateResponse(request=request, name="home.html", context={
            "tasks": todos.list(), "plan": content, "revision": revision, "token": token, "demo": demo,
            "profile": profile.get(),
        })

    @app.post("/tasks")
    def add(request: Request, title: str = Form(), due: str = Form(""), csrf: str = Form()):
        authorize(request, csrf)
        try:
            todos.create(title, due_at=due)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse("/", status_code=303)

    @app.post("/tasks/{task_id}/toggle")
    def toggle(request: Request, task_id: str, csrf: str = Form()):
        authorize(request, csrf)
        try:
            todos.toggle(task_id)
        except LookupError as exc:
            raise HTTPException(404, "Task not found") from exc
        return RedirectResponse("/", status_code=303)

    @app.post("/plan")
    def save(request: Request, content: str = Form(), revision: str = Form(), csrf: str = Form()):
        authorize(request, csrf)
        try:
            plan.save(content, revision)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse("/", status_code=303)


    def render_profile(request: Request, token: str, *, error: str = "", status_code: int = 200):
        notices = {"preferences": "Profile saved.", "mood": "Mood saved.", "photo": "Photo saved.", "removed": "Photo removed."}
        return templates.TemplateResponse(
            request=request, name="profile.html", status_code=status_code, context={
                "profile": profile.get(), "themes": THEME_OPTIONS, "accents": ACCENT_OPTIONS,
                "moods": MOOD_OPTIONS, "token": token, "error": error,
                "notice": notices.get(request.query_params.get("saved", ""), ""), "demo": demo,
            },
        )

    @app.get("/profile", response_class=HTMLResponse)
    def profile_page(request: Request):
        token = session_csrf(request)
        if token is None:
            return RedirectResponse("/login", status_code=303)
        return render_profile(request, token)

    @app.post("/profile")
    def save_profile(
        request: Request, csrf: str = Form(), display_name: str = Form(""),
        theme: str = Form(), accent: str = Form(),
    ):
        authorize(request, csrf)
        try:
            profile.update_preferences(display_name, theme, accent)
        except ValueError as exc:
            return render_profile(request, csrf, error=str(exc), status_code=400)
        return RedirectResponse("/profile?saved=preferences", status_code=303)

    @app.post("/profile/mood")
    def save_mood(request: Request, csrf: str = Form(), mood: str = Form("")):
        authorize(request, csrf)
        try:
            profile.set_mood(mood)
        except ValueError as exc:
            return render_profile(request, csrf, error=str(exc), status_code=400)
        return RedirectResponse("/profile?saved=mood", status_code=303)

    @app.get("/profile/avatar")
    def read_avatar(request: Request):
        if session_csrf(request) is None:
            raise HTTPException(401, "Sign in to your dashboard.")
        avatar = profile.read_avatar()
        if avatar is None:
            raise HTTPException(404, "No profile photo is saved.")
        return Response(avatar, media_type=AVATAR_MEDIA_TYPE)

    @app.post("/profile/avatar")
    async def save_avatar(request: Request):
        token = session_csrf(request)
        if token is None:
            raise HTTPException(401, "Sign in to your dashboard.")
        if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
            raise HTTPException(415, "Choose a JPEG or PNG photo.")
        try:
            form = await MultiPartParser(
                request.headers, _avatar_stream(request), max_files=1, max_fields=1, max_part_size=1024,
            ).parse()
        except MultiPartException as exc:
            status = 413 if exc.message == _LARGE_AVATAR_REQUEST else 400
            return await run_in_threadpool(render_profile, request, token, error=exc.message, status_code=status)
        try:
            submitted = form.get("csrf")
            if not isinstance(submitted, str) or not _match(submitted, token):
                raise HTTPException(403, "Reload the dashboard and try again.")
            upload = form.get("avatar")
            if not isinstance(upload, UploadFile):
                raise ValueError("Choose a JPEG or PNG photo.")
            content = await upload.read(MAX_AVATAR_BYTES + 1)
            await run_in_threadpool(profile.set_avatar, upload.content_type or "", content)
        except ValueError as exc:
            return await run_in_threadpool(render_profile, request, token, error=str(exc), status_code=400)
        finally:
            await form.close()
        return RedirectResponse("/profile?saved=photo", status_code=303)

    @app.post("/profile/avatar/remove")
    def remove_avatar(request: Request, csrf: str = Form()):
        authorize(request, csrf)
        profile.remove_avatar()
        return RedirectResponse("/profile?saved=removed", status_code=303)

    for create_router in (create_diary_router, create_budget_router, create_roadmap_router):
        app.include_router(create_router(directory, templates, session_csrf, authorize, profile, demo))

    return app


def initialize_owner() -> None:
    owner = OwnerAuth(data_directory())
    if owner.is_initialized:
        print("Personal Ops is already set up.")
        return
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            password = getpass.getpass("Choose a dashboard password: ")
            confirmation = getpass.getpass("Confirm dashboard password: ")
    except (EOFError, getpass.GetPassWarning) as exc:
        raise ValueError("Run setup in an interactive terminal so password input can stay hidden.") from exc
    if password != confirmation:
        raise ValueError("The passwords did not match. Run setup again to retry.")
    owner.initialize(password)
    print("Personal Ops is set up.")


def run_dashboard(app: FastAPI, port: int, *, open_browser: bool) -> None:
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, access_log=False, proxy_headers=False))
    stopped = Event()
    if open_browser:
        def open_when_ready() -> None:
            for _ in range(100):
                if stopped.wait(0.1):
                    return
                if server.started:
                    webbrowser.open(f"http://{HOST}:{port}/")
                    return

        Thread(target=open_when_ready, daemon=True).start()
    try:
        server.run()
    finally:
        stopped.set()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Personal Ops on this computer.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--setup", action="store_true", help="Set up the local owner password")
    modes.add_argument("--demo", action="store_true", help="Start with fictional data in a temporary directory")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Leave browser launch to the user")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("the port must be from 1 to 65535")
    try:
        if args.setup:
            initialize_owner()
        elif args.demo:
            with TemporaryDirectory(prefix="personal-ops-demo-") as directory:
                run_dashboard(create_app(Path(directory), demo=True), args.port, open_browser=not args.no_browser)
        else:
            run_dashboard(create_app(), args.port, open_browser=not args.no_browser)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
