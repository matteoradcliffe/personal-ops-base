"""The local Long-Term Plan workspace."""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Callable
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from life_roadmap import Milestone, Overview, Phase, RoadmapStore
from owner_profile import ProfileStore


_CATEGORY_LABELS = {
    "career": "Career",
    "family": "Family",
    "military": "Military",
    "finance": "Finance",
    "travel": "Travel",
    "entrepreneurship": "Entrepreneurship",
    "personal-development": "Personal development",
}
_STATUS_LABELS = {
    "confirmed": "Confirmed",
    "active": "Active goal",
    "aspiration": "Future aspiration",
    "conditional": "Conditional opportunity",
}
_TRACKED_STATUSES = {"confirmed", "active"}
_MESSAGES = {
    "overview": "Plan preferences saved.",
    "phase-added": "Phase added.",
    "phase-saved": "Phase saved.",
    "phase-removed": "Phase removed.",
    "milestone-added": "Milestone added.",
    "milestone-saved": "Milestone saved.",
    "milestone-completed": "Milestone completed.",
    "milestone-reopened": "Milestone reopened.",
    "milestone-removed": "Milestone removed.",
}


def _target_end(target: str) -> date:
    parts = tuple(map(int, target.split("-")))
    if len(parts) == 1:
        return date(parts[0], 12, 31)
    if len(parts) == 2:
        year, month = parts
        return date(year, month, monthrange(year, month)[1])
    return date(*parts)


def _roadmap_context(store: RoadmapStore, today: date) -> dict[str, object]:
    overview, phases, milestones = store.read()
    groups: dict[int, list[Milestone]] = {phase.id: [] for phase in phases}
    for milestone in milestones:
        groups[milestone.phase_id].append(milestone)
    progress = {}
    for phase_id, items in groups.items():
        tracked = [item for item in items if item.status in _TRACKED_STATUSES]
        progress[phase_id] = (sum(item.completed for item in tracked), len(tracked))

    automatic_phase = next(
        (phase.id for phase in reversed(phases)
         if phase.start_year <= today.year and (phase.end_year is None or today.year <= phase.end_year)),
        None,
    )
    next_phase = next((phase.id for phase in phases if phase.start_year > today.year), None)
    upcoming = sorted(
        (item for item in milestones if item.target and not item.completed
         and item.status in _TRACKED_STATUSES and _target_end(item.target) >= today),
        key=lambda item: (item.target, item.id),
    )[:5]
    return {
        "roadmap_overview": overview,
        "roadmap_phases": phases,
        "roadmap_groups": groups,
        "roadmap_progress": progress,
        "roadmap_current_id": overview.current_phase_id or automatic_phase,
        "roadmap_next_id": next_phase,
        "roadmap_upcoming": upcoming,
        "roadmap_category_labels": _CATEGORY_LABELS,
        "roadmap_status_labels": _STATUS_LABELS,
        "current_year": today.year,
    }


def _text(form: FormData, name: str) -> str:
    value = form.get(name)
    if not isinstance(value, str):
        raise ValueError("Some plan fields are missing. Reload the page and try again.")
    return value.strip()


def _number(form: FormData, name: str) -> int:
    value = _text(form, name)
    if not value.isascii() or not value.isdecimal() or len(value) > 19:
        raise ValueError(f"Enter a valid {name.replace('_', ' ')}.")
    return int(value)


def _optional_number(form: FormData, name: str) -> int | None:
    return _number(form, name) if _text(form, name) else None


def _phase(form: FormData, phase_id: int | None = None) -> Phase:
    return Phase(
        id=phase_id if phase_id is not None else 0,
        title=_text(form, "title"),
        start_year=_number(form, "start_year"),
        end_year=_optional_number(form, "end_year"),
        age_start=_optional_number(form, "age_start"),
        age_end=_optional_number(form, "age_end"),
        notes=_text(form, "notes"),
        revision=_number(form, "revision") if phase_id is not None else 0,
    )


def _milestone(form: FormData, phase_id: int, milestone_id: int | None = None) -> Milestone:
    return Milestone(
        id=milestone_id if milestone_id is not None else 0,
        phase_id=phase_id,
        title=_text(form, "title"),
        category=_text(form, "category"),
        status=_text(form, "status"),
        target=_text(form, "target"),
        notes=_text(form, "notes"),
        completed=False,
        revision=_number(form, "revision") if milestone_id is not None else 0,
    )


def _seed_demo(store: RoadmapStore, year: int) -> None:
    store.seed(
        Overview("Make time to learn\nKeep weekends flexible", "Explore work that helps people learn."),
        [
            Phase(1, "Build a routine", year, year + 1, None, None, "Protect one hour a week for a new interest."),
            Phase(2, "Explore new directions", year + 2, year + 4, None, None, ""),
        ],
        [
            Milestone(0, 1, "Choose a topic to learn", "personal-development", "active", "", "", True),
            Milestone(0, 1, "Finish a first project", "career", "active", str(year + 1), "", False),
            Milestone(0, 2, "Take a weekend train trip", "travel", "aspiration", "", "", False),
        ],
    )


def create_roadmap_router(
    directory: Path,
    templates: Jinja2Templates,
    session_csrf: Callable[[Request], str | None],
    authorize: Callable[[Request, str], None],
    profile: ProfileStore,
    demo: bool,
) -> APIRouter:
    router = APIRouter(prefix="/roadmap")
    store = RoadmapStore(directory / "life-roadmap.sqlite3")
    if demo:
        _seed_demo(store, date.today().year)

    def render(request: Request, token: str, *, error: str = "", status_code: int = 200):
        context = _roadmap_context(store, date.today())
        return templates.TemplateResponse(
            request=request,
            name="roadmap.html",
            context={
                **context,
                "csrf_token": token,
                "profile": profile.get(),
                "demo": demo,
                "error": error,
                "message": "" if error else _MESSAGES.get(request.query_params.get("saved", ""), ""),
            },
            status_code=status_code,
        )

    async def change(request: Request, apply: Callable[[FormData], tuple[str, str]]):
        token = session_csrf(request)
        if token is None:
            raise HTTPException(401, "Sign in to your dashboard.")
        async with request.form(max_files=0, max_fields=12, max_part_size=64_000) as form:
            submitted = form.get("csrf")
            authorize(request, submitted if isinstance(submitted, str) else "")
            try:
                message, anchor = await run_in_threadpool(apply, form)
            except ValueError as exc:
                return await run_in_threadpool(render, request, token, error=str(exc), status_code=400)
        query = urlencode({"saved": message})
        return RedirectResponse(f"/roadmap?{query}#{anchor}", status_code=303)

    @router.get("", response_class=HTMLResponse)
    def page(request: Request):
        token = session_csrf(request)
        if token is None:
            return RedirectResponse("/login", status_code=303)
        return render(request, token)

    @router.post("/overview")
    async def update_overview(request: Request):
        def apply(form: FormData) -> tuple[str, str]:
            store.update_overview(Overview(
                core_priorities=_text(form, "core_priorities"),
                career_preferences=_text(form, "career_preferences"),
                current_phase_id=_optional_number(form, "current_phase_id"),
                revision=_number(form, "revision"),
            ))
            return "overview", "life-overview"

        return await change(request, apply)

    @router.post("/phases")
    async def add_phase(request: Request):
        def apply(form: FormData) -> tuple[str, str]:
            phase_id = store.add_phase(_phase(form))
            return "phase-added", f"life-phase-{phase_id}"

        return await change(request, apply)

    @router.post("/phases/{phase_id}")
    async def update_phase(request: Request, phase_id: int):
        def apply(form: FormData) -> tuple[str, str]:
            store.update_phase(_phase(form, phase_id))
            return "phase-saved", f"life-phase-{phase_id}"

        return await change(request, apply)

    @router.post("/phases/{phase_id}/delete")
    async def delete_phase(request: Request, phase_id: int):
        def apply(form: FormData) -> tuple[str, str]:
            store.delete_phase(phase_id, _number(form, "revision"))
            return "phase-removed", "life-timeline"

        return await change(request, apply)

    @router.post("/phases/{phase_id}/milestones")
    async def add_milestone(request: Request, phase_id: int):
        def apply(form: FormData) -> tuple[str, str]:
            milestone_id = store.add_milestone(_milestone(form, phase_id))
            return "milestone-added", f"life-milestone-{milestone_id}"

        return await change(request, apply)

    @router.post("/milestones/{milestone_id}")
    async def update_milestone(request: Request, milestone_id: int):
        def apply(form: FormData) -> tuple[str, str]:
            store.update_milestone(_milestone(form, _number(form, "phase_id"), milestone_id))
            return "milestone-saved", f"life-milestone-{milestone_id}"

        return await change(request, apply)

    @router.post("/milestones/{milestone_id}/complete")
    async def complete_milestone(request: Request, milestone_id: int):
        def apply(form: FormData) -> tuple[str, str]:
            state = _text(form, "completed")
            if state not in {"0", "1"}:
                raise ValueError("Choose whether the milestone is complete.")
            completed = state == "1"
            store.set_completed(milestone_id, _number(form, "revision"), completed)
            return ("milestone-completed" if completed else "milestone-reopened"), f"life-milestone-{milestone_id}"

        return await change(request, apply)

    @router.post("/milestones/{milestone_id}/delete")
    async def delete_milestone(request: Request, milestone_id: int):
        def apply(form: FormData) -> tuple[str, str]:
            phase_id = store.delete_milestone(milestone_id, _number(form, "revision"))
            return "milestone-removed", f"life-phase-{phase_id}"

        return await change(request, apply)

    return router
