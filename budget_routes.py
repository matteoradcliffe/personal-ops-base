"""Local Budget pages and owner-authorized transactions."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path as FilePath
import re
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Path, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from budget import BudgetStore
from owner_profile import ProfileStore


BudgetID = Annotated[int, Path(gt=0, le=2**63 - 1)]
BudgetChange = Callable[[BudgetStore, dict[str, str], str], object]


def _month(value: str) -> str:
    if re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", value) and value[:4] != "0000":
        return value
    raise ValueError("Choose a month using YYYY-MM.")


def _shift_month(month: str, offset: int) -> str | None:
    index = (int(month[:4]) - 1) * 12 + int(month[-2:]) - 1 + offset
    year, month_index = divmod(index, 12)
    return f"{year + 1:04d}-{month_index + 1:02d}" if 0 <= year < 9999 else None


def _amount(value: str) -> int:
    value = value.strip()
    if not re.fullmatch(r"(?:[0-9]{1,9}(?:\.[0-9]{1,2})?|\.[0-9]{1,2})", value):
        raise ValueError("Enter a dollar amount with up to two decimal places.")
    return int(Decimal(value) * 100)


def _identifier(value: str) -> int:
    if re.fullmatch(r"[0-9]{1,19}", value) and 0 < int(value) <= 2**63 - 1:
        return int(value)
    raise ValueError("Choose a budget category.")


def _money(cents: int) -> str:
    return f"{'−' if cents < 0 else ''}${Decimal(abs(cents)) / 100:,.2f}"


def _money_input(cents: int | None) -> str:
    return "" if cents is None else f"{Decimal(cents) / 100:.2f}"


def _transaction(fields: dict[str, str]) -> tuple[str, str, int, str, int | None]:
    kind = fields.get("kind", "")
    category = _identifier(fields.get("category_id", "")) if kind == "expense" else None
    return kind, fields.get("title", ""), _amount(fields.get("amount", "")), fields.get("date", "").strip(), category


def _bill(fields: dict[str, str]) -> tuple[str, int, int, str, bool]:
    return (
        fields.get("title", ""),
        _identifier(fields.get("category_id", "")),
        _amount(fields.get("amount", "")),
        fields.get("date", "").strip(),
        fields.get("recurring") == "on",
    )


def _goal(fields: dict[str, str]) -> tuple[str, int, int]:
    return fields.get("title", ""), _amount(fields.get("target", "")), _amount(fields.get("saved") or "0")


def _seed_demo(store: BudgetStore) -> None:
    month = date.today().isoformat()[:7]
    categories = {category.name: category.id for category in store.month_view(month).categories}
    store.set_income_plan(month, 285_000)
    store.set_limit(month, categories["Groceries"], 32_000)
    store.record_transaction("income", "Example paycheck", 142_500, f"{month}-01")
    store.record_transaction("expense", "Example grocery trip", 8_420, f"{month}-01", categories["Groceries"])
    store.add_bill("Example utility bill", categories["Bills"], 6_500, f"{month}-15", True)
    store.add_goal("Emergency fund", 150_000, 45_000)


def create_budget_router(
    directory: FilePath,
    templates: Jinja2Templates,
    session_csrf: Callable[[Request], str | None],
    authorize: Callable[[Request, str], None],
    profile: ProfileStore,
    demo: bool,
) -> APIRouter:
    router = APIRouter(prefix="/budget")
    store = BudgetStore(directory / "budget.sqlite3")
    if demo and not store.path.exists():
        _seed_demo(store)

    def render_budget(request: Request, month: str, token: str, *, error: str = "", status_code: int = 200):
        today = date.today().isoformat()
        context = {
            "profile": profile.get(),
            "budget": store.month_view(month),
            "token": token,
            "demo": demo,
            "month": month,
            "month_label": date.fromisoformat(f"{month}-01").strftime("%B %Y"),
            "previous_month": _shift_month(month, -1),
            "next_month": _shift_month(month, 1),
            "entry_date": today if month == today[:7] else f"{month}-01",
            "today": today,
            "money": _money,
            "money_input": _money_input,
            "notice": request.query_params.get("message", ""),
            "error": error,
        }
        return templates.TemplateResponse(request=request, name="budget.html", context=context, status_code=status_code)

    async def save(request: Request, change: BudgetChange, message: str):
        token = session_csrf(request)
        if token is None:
            raise HTTPException(401, "Sign in to your dashboard.")
        async with request.form(max_files=0, max_fields=10) as form:
            csrf = form.get("csrf")
            authorize(request, csrf if isinstance(csrf, str) else "")
            fields = {key: value for key, value in form.items() if isinstance(value, str)}
        try:
            month = _month(fields.get("month", ""))
        except ValueError as exc:
            current = date.today().isoformat()[:7]
            return await run_in_threadpool(render_budget, request, current, token, error=str(exc), status_code=400)
        try:
            destination = await run_in_threadpool(change, store, fields, month)
        except (ValueError, LookupError) as exc:
            status = 404 if isinstance(exc, LookupError) else 400
            return await run_in_threadpool(render_budget, request, month, token, error=str(exc), status_code=status)
        query = urlencode({"month": destination if isinstance(destination, str) else month, "message": message})
        return RedirectResponse(f"/budget?{query}", status_code=303)

    @router.get("")
    def budget_page(request: Request, month: str | None = None):
        token = session_csrf(request)
        if token is None:
            return RedirectResponse("/login", status_code=303)
        current = date.today().isoformat()[:7]
        try:
            selected = _month(month) if month is not None else current
        except ValueError as exc:
            return render_budget(request, current, token, error=str(exc), status_code=400)
        return render_budget(request, selected, token)

    @router.post("/plan")
    async def save_income_plan(request: Request):
        return await save(
            request, lambda store, fields, month: store.set_income_plan(month, _amount(fields.get("planned_income") or "0")),
            "Income plan saved.",
        )

    @router.post("/categories")
    async def create_category(request: Request):
        return await save(request, lambda store, fields, _: store.add_category(fields.get("name", "")), "Category added.")

    @router.post("/categories/{category_id}")
    async def rename_category(category_id: BudgetID, request: Request):
        return await save(
            request, lambda store, fields, _: store.rename_category(category_id, fields.get("name", "")), "Category updated.",
        )

    @router.post("/limits")
    async def save_limit(request: Request):
        def change(store: BudgetStore, fields: dict[str, str], month: str) -> None:
            limit = fields.get("limit", "").strip()
            store.set_limit(month, _identifier(fields.get("category_id", "")), _amount(limit) if limit else None)

        return await save(request, change, "Limit saved.")

    @router.post("/copy-limits")
    async def copy_limits(request: Request):
        def change(store: BudgetStore, fields: dict[str, str], month: str) -> str:
            destination = _shift_month(month, 1)
            if destination is None:
                raise ValueError("Choose an earlier month to copy its limits forward.")
            store.copy_limits(month, destination)
            return destination

        return await save(request, change, "Limits filled in for categories without a limit.")

    @router.post("/transactions")
    async def create_transaction(request: Request):
        def change(store: BudgetStore, fields: dict[str, str], _month: str) -> str:
            transaction = _transaction(fields)
            store.record_transaction(*transaction)
            return transaction[3][:7]

        return await save(request, change, "Transaction added.")

    @router.post("/transactions/{transaction_id}/edit")
    async def edit_transaction(transaction_id: BudgetID, request: Request):
        def change(store: BudgetStore, fields: dict[str, str], _month: str) -> str:
            transaction = _transaction(fields)
            store.edit_transaction(transaction_id, *transaction)
            return transaction[3][:7]

        return await save(request, change, "Transaction updated.")

    @router.post("/transactions/{transaction_id}/delete")
    async def delete_transaction(transaction_id: BudgetID, request: Request):
        return await save(request, lambda store, _fields, _month: store.delete_transaction(transaction_id), "Transaction deleted.")

    @router.post("/bills")
    async def create_bill(request: Request):
        def change(store: BudgetStore, fields: dict[str, str], _month: str) -> str:
            bill = _bill(fields)
            store.add_bill(*bill)
            return bill[3][:7]

        return await save(request, change, "Bill added.")

    @router.post("/bills/{bill_id}/edit")
    async def edit_bill(bill_id: BudgetID, request: Request):
        return await save(request, lambda store, fields, _month: store.edit_bill(bill_id, *_bill(fields)), "Bill updated.")

    @router.post("/bills/{bill_id}/payment")
    async def update_bill_payment(bill_id: BudgetID, request: Request):
        return await save(
            request, lambda store, fields, month: store.set_bill_paid(bill_id, month, fields.get("paid_on") or None),
            "Bill payment updated.",
        )

    @router.post("/bills/{bill_id}/delete")
    async def delete_bill(bill_id: BudgetID, request: Request):
        return await save(request, lambda store, _fields, _month: store.delete_bill(bill_id), "Bill removed.")

    @router.post("/goals")
    async def create_goal(request: Request):
        return await save(request, lambda store, fields, _: store.add_goal(*_goal(fields)), "Savings goal added.")

    @router.post("/goals/{goal_id}/edit")
    async def edit_goal(goal_id: BudgetID, request: Request):
        return await save(request, lambda store, fields, _: store.edit_goal(goal_id, *_goal(fields)), "Savings goal updated.")

    @router.post("/goals/{goal_id}/delete")
    async def delete_goal(goal_id: BudgetID, request: Request):
        return await save(request, lambda store, _fields, _month: store.delete_goal(goal_id), "Savings goal removed.")

    return router
