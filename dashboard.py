"""Local dashboard for one person's tasks and plan."""
import os
import secrets
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from plan import PersonalPlan
from todos import PersonalTodoStore

ROOT = Path(__file__).resolve().parent


def data_directory() -> Path:
    directory = Path(os.getenv("OPS_BASE_DATA_DIR") or Path.home() / ".personal-ops-base").expanduser().resolve()
    if directory == ROOT or ROOT in directory.parents:
        raise ValueError("Choose a data directory outside the source checkout.")
    return directory


def create_app() -> FastAPI:
    directory = data_directory()
    todos = PersonalTodoStore(directory / "tasks.json")
    plan = PersonalPlan(directory / "plan.md")
    token = secrets.token_urlsafe(32)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    templates = Jinja2Templates(directory=ROOT / "templates")

    def authorize(value: str) -> None:
        if not secrets.compare_digest(value.encode(), token.encode()):
            raise HTTPException(403, "Reload the dashboard and try again.")

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        content, revision = plan.read()
        return templates.TemplateResponse(request=request, name="home.html", context={
            "tasks": todos.list(), "plan": content, "revision": revision, "token": token,
        }, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY",
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"})

    @app.post("/tasks")
    def add(title: str = Form(), due: str = Form(""), csrf: str = Form()):
        authorize(csrf)
        try:
            todos.create(title, due_at=due)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        return RedirectResponse("/", status_code=303)

    @app.post("/tasks/{task_id}/toggle")
    def toggle(task_id: str, csrf: str = Form()):
        authorize(csrf)
        try:
            todos.toggle(task_id)
        except LookupError as exc:
            raise HTTPException(404, "Task not found") from exc
        return RedirectResponse("/", status_code=303)

    @app.post("/plan")
    def save(content: str = Form(), revision: str = Form(), csrf: str = Form()):
        authorize(csrf)
        try:
            plan.save(content, revision)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse("/", status_code=303)

    return app


if __name__ == "__main__":
    uvicorn.run(create_app(), host="127.0.0.1", port=8765, access_log=False)
