from __future__ import annotations

from calendar import monthrange
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import sqlite3
from unicodedata import normalize

MAX_AMOUNT_CENTS = 99_999_999_999
MAX_TITLE_LENGTH = 120
MAX_CATEGORY_LENGTH = 60
DEFAULT_CATEGORIES = ("Housing", "Groceries", "Eating out", "Transport", "Bills", "Savings", "Other")


@dataclass(frozen=True, slots=True)
class BudgetCategory:
    id: int
    name: str
    limit_cents: int | None
    spent_cents: int

    @property
    def remaining_cents(self) -> int | None:
        return None if self.limit_cents is None else self.limit_cents - self.spent_cents

@dataclass(frozen=True, slots=True)
class BudgetTransaction:
    id: int
    kind: str
    title: str
    amount_cents: int
    entry_date: str
    category_id: int | None
    category_name: str | None
    bill_id: int | None
    bill_month: str | None

@dataclass(frozen=True, slots=True)
class BudgetBill:
    id: int
    title: str
    due_date: str
    amount_cents: int
    category_id: int
    category_name: str
    recurring: bool
    paid_on: str | None
    schedule_date: str
    paid_amount_cents: int | None

@dataclass(frozen=True, slots=True)
class BudgetGoal:
    id: int
    title: str
    target_cents: int
    saved_cents: int

@dataclass(frozen=True, slots=True)
class BudgetMonth:
    planned_income_cents: int
    received_cents: int
    spent_cents: int
    due_cents: int
    categories: tuple[BudgetCategory, ...]
    transactions: tuple[BudgetTransaction, ...]
    bills: tuple[BudgetBill, ...]
    goals: tuple[BudgetGoal, ...]


_SCHEMA = (
    """
    CREATE TABLE categories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL UNIQUE
    )
    """,
    """
    CREATE TABLE monthly_income (
        month TEXT PRIMARY KEY,
        planned_cents INTEGER NOT NULL CHECK (planned_cents >= 0)
    )
    """,
    """
    CREATE TABLE category_limits (
        month TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id),
        limit_cents INTEGER NOT NULL CHECK (limit_cents >= 0),
        PRIMARY KEY (month, category_id)
    )
    """,
    """
    CREATE TABLE bills (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        category_id INTEGER NOT NULL REFERENCES categories(id),
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        due_date TEXT NOT NULL,
        recurring INTEGER NOT NULL CHECK (recurring IN (0, 1))
    )
    """,
    """
    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT NOT NULL CHECK (kind IN ('income', 'expense')),
        title TEXT NOT NULL,
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        entry_date TEXT NOT NULL,
        category_id INTEGER REFERENCES categories(id),
        bill_id INTEGER REFERENCES bills(id),
        bill_month TEXT,
        UNIQUE (bill_id, bill_month),
        CHECK ((kind = 'income' AND category_id IS NULL) OR (kind = 'expense' AND category_id IS NOT NULL)),
        CHECK ((bill_id IS NULL AND bill_month IS NULL)
            OR (kind = 'expense' AND bill_id IS NOT NULL AND bill_month IS NOT NULL))
    )
    """,
    "CREATE INDEX transactions_by_date ON transactions (entry_date, id)",
    """
    CREATE TABLE goals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        target_cents INTEGER NOT NULL CHECK (target_cents > 0),
        saved_cents INTEGER NOT NULL CHECK (saved_cents >= 0)
    )
    """,
)


class BudgetStore:
    """Owner's monthly plans, cash ledger, bills, and savings in a separate database."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _connection(self, *, write: bool = False):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=15)) as connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA secure_delete = ON")
            self._initialize(connection)
            with connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        if connection.execute("PRAGMA user_version").fetchone()[0] != 0:
            return
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("PRAGMA user_version").fetchone()[0] != 0:
                return
            for statement in _SCHEMA:
                connection.execute(statement)
            connection.executemany(
                "INSERT INTO categories (name, name_key) VALUES (?, ?)",
                ((name, _category_key(name)) for name in DEFAULT_CATEGORIES),
            )
            connection.execute("PRAGMA user_version = 1")

    def month_view(self, month: str) -> BudgetMonth:
        selected = _validate_month(month)
        last_day = monthrange(selected.year, selected.month)[1]
        with self._connection() as connection:
            income = connection.execute(
                "SELECT planned_cents FROM monthly_income WHERE month = ?", (month,)
            ).fetchone()
            transactions = tuple(
                BudgetTransaction(*row)
                for row in connection.execute(
                    """
                    SELECT t.id, t.kind, t.title, t.amount_cents, t.entry_date, t.category_id, c.name,
                           t.bill_id, t.bill_month
                    FROM transactions AS t LEFT JOIN categories AS c ON c.id = t.category_id
                    WHERE t.entry_date BETWEEN ? AND ?
                    ORDER BY t.entry_date DESC, t.id DESC
                    """,
                    (f"{month}-01", f"{month}-{last_day:02d}"),
                )
            )
            spent_by_category: dict[int, int] = {}
            received = 0
            for item in transactions:
                if item.category_id is None:
                    received += item.amount_cents
                else:
                    spent_by_category[item.category_id] = spent_by_category.get(item.category_id, 0) + item.amount_cents

            categories = tuple(
                BudgetCategory(category_id, name, limit, spent_by_category.get(category_id, 0))
                for category_id, name, limit in connection.execute(
                    """
                    SELECT c.id, c.name, l.limit_cents FROM categories AS c
                    LEFT JOIN category_limits AS l ON l.category_id = c.id AND l.month = ? ORDER BY c.id
                    """,
                    (month,),
                )
            )
            bills = _bills_for_month(connection, month, last_day)
            goals = tuple(
                BudgetGoal(*row)
                for row in connection.execute("SELECT id, title, target_cents, saved_cents FROM goals ORDER BY id")
            )
        return BudgetMonth(
            income[0] if income else 0, received, sum(spent_by_category.values()),
            sum(bill.amount_cents for bill in bills if bill.paid_on is None), categories, transactions, bills, goals,
        )

    def set_income_plan(self, month: str, cents: int) -> None:
        _validate_month(month)
        _validate_amount(cents, minimum=0)
        with self._connection(write=True) as connection:
            connection.execute(
                """
                INSERT INTO monthly_income (month, planned_cents) VALUES (?, ?)
                ON CONFLICT (month) DO UPDATE SET planned_cents = excluded.planned_cents
                """,
                (month, cents),
            )

    def add_category(self, name: str) -> int:
        name = _clean_text(name, "category name", MAX_CATEGORY_LENGTH)
        with self._connection(write=True) as connection:
            try:
                cursor = connection.execute(
                    "INSERT INTO categories (name, name_key) VALUES (?, ?)", (name, _category_key(name))
                )
            except sqlite3.IntegrityError:
                raise ValueError("A category with that name already exists.") from None
            return cursor.lastrowid

    def rename_category(self, category_id: int, name: str) -> None:
        name = _clean_text(name, "category name", MAX_CATEGORY_LENGTH)
        _validate_id(category_id, "category")
        with self._connection(write=True) as connection:
            try:
                cursor = connection.execute(
                    "UPDATE categories SET name = ?, name_key = ? WHERE id = ?",
                    (name, _category_key(name), category_id),
                )
            except sqlite3.IntegrityError:
                raise ValueError("A category with that name already exists.") from None
            if cursor.rowcount == 0:
                raise LookupError("Budget category was not found.")

    def set_limit(self, month: str, category_id: int, cents: int | None) -> None:
        _validate_month(month)
        _validate_id(category_id, "category")
        if cents is not None:
            _validate_amount(cents, minimum=0)
        with self._connection(write=True) as connection:
            _require_category(connection, category_id)
            if cents is None:
                connection.execute(
                    "DELETE FROM category_limits WHERE month = ? AND category_id = ?", (month, category_id)
                )
            else:
                connection.execute(
                    """
                    INSERT INTO category_limits (month, category_id, limit_cents) VALUES (?, ?, ?)
                    ON CONFLICT (month, category_id) DO UPDATE SET limit_cents = excluded.limit_cents
                    """,
                    (month, category_id, cents),
                )

    def copy_limits(self, source_month: str, destination_month: str) -> int:
        _validate_month(source_month)
        _validate_month(destination_month)
        with self._connection(write=True) as connection:
            cursor = connection.execute(
                """
                INSERT INTO category_limits (month, category_id, limit_cents)
                SELECT ?, category_id, limit_cents FROM category_limits WHERE month = ?
                ON CONFLICT (month, category_id) DO NOTHING
                """,
                (destination_month, source_month),
            )
            return cursor.rowcount

    def record_transaction(
        self, kind: str, title: str, amount_cents: int, entry_date: str, category_id: int | None = None
    ) -> int:
        values = _transaction_values(kind, title, amount_cents, entry_date, category_id)
        with self._connection(write=True) as connection:
            if values[4] is not None:
                _require_category(connection, values[4])
            cursor = connection.execute(
                "INSERT INTO transactions (kind, title, amount_cents, entry_date, category_id) VALUES (?, ?, ?, ?, ?)",
                values,
            )
            return cursor.lastrowid

    def edit_transaction(
        self, transaction_id: int, kind: str, title: str, amount_cents: int, entry_date: str,
        category_id: int | None = None,
    ) -> None:
        _validate_id(transaction_id, "transaction")
        values = _transaction_values(kind, title, amount_cents, entry_date, category_id)
        with self._connection(write=True) as connection:
            _require_manual_transaction(connection, transaction_id)
            if values[4] is not None:
                _require_category(connection, values[4])
            connection.execute(
                "UPDATE transactions SET kind = ?, title = ?, amount_cents = ?, entry_date = ?, category_id = ? WHERE id = ?",
                (*values, transaction_id),
            )

    def delete_transaction(self, transaction_id: int) -> None:
        _validate_id(transaction_id, "transaction")
        with self._connection(write=True) as connection:
            _require_manual_transaction(connection, transaction_id)
            connection.execute("DELETE FROM transactions WHERE id = ?", (transaction_id,))

    def add_bill(self, title: str, category_id: int, amount_cents: int, due_date: str, recurring: bool) -> int:
        values = _bill_values(title, category_id, amount_cents, due_date, recurring)
        with self._connection(write=True) as connection:
            _require_category(connection, category_id)
            cursor = connection.execute(
                "INSERT INTO bills (title, category_id, amount_cents, due_date, recurring) VALUES (?, ?, ?, ?, ?)",
                values,
            )
            return cursor.lastrowid

    def edit_bill(self, bill_id: int, title: str, category_id: int, amount_cents: int, due_date: str, recurring: bool) -> None:
        _validate_id(bill_id, "bill")
        values = _bill_values(title, category_id, amount_cents, due_date, recurring)
        with self._connection(write=True) as connection:
            _require_category(connection, category_id)
            cursor = connection.execute(
                "UPDATE bills SET title = ?, category_id = ?, amount_cents = ?, due_date = ?, recurring = ? WHERE id = ?",
                (*values, bill_id),
            )
            if cursor.rowcount == 0:
                raise LookupError("Budget bill was not found.")

    def set_bill_paid(self, bill_id: int, month: str, paid_on: str | None) -> None:
        _validate_id(bill_id, "bill")
        _validate_month(month)
        if paid_on is not None:
            _validate_date(paid_on)

        with self._connection(write=True) as connection:
            bill = connection.execute(
                "SELECT title, category_id, amount_cents, due_date, recurring FROM bills WHERE id = ?", (bill_id,)
            ).fetchone()
            if bill is None:
                raise LookupError("Budget bill was not found.")
            title, category_id, amount, due_date, recurring = bill
            if month < due_date[:7] or (not recurring and month != due_date[:7]):
                payment = connection.execute(
                    "SELECT id FROM transactions WHERE bill_id = ? AND bill_month = ?", (bill_id, month)
                ).fetchone()
                if payment is None:
                    raise ValueError("This bill is not scheduled in the selected month.")
            if paid_on is None:
                connection.execute(
                    "DELETE FROM transactions WHERE bill_id = ? AND bill_month = ?", (bill_id, month)
                )
            else:
                # The due month identifies the bill occurrence. The paid date determines cash reporting.
                connection.execute(
                    """
                    INSERT INTO transactions (kind, title, amount_cents, entry_date, category_id, bill_id, bill_month)
                    VALUES ('expense', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (bill_id, bill_month) DO UPDATE SET entry_date = excluded.entry_date
                    """,
                    (title, amount, paid_on, category_id, bill_id, month),
                )

    def delete_bill(self, bill_id: int) -> None:
        _validate_id(bill_id, "bill")
        with self._connection(write=True) as connection:
            connection.execute("UPDATE transactions SET bill_id = NULL, bill_month = NULL WHERE bill_id = ?", (bill_id,))
            cursor = connection.execute("DELETE FROM bills WHERE id = ?", (bill_id,))
            if cursor.rowcount == 0:
                raise LookupError("Budget bill was not found.")

    def add_goal(self, title: str, target_cents: int, saved_cents: int) -> int:
        values = _goal_values(title, target_cents, saved_cents)
        with self._connection(write=True) as connection:
            cursor = connection.execute("INSERT INTO goals (title, target_cents, saved_cents) VALUES (?, ?, ?)", values)
            return cursor.lastrowid

    def edit_goal(self, goal_id: int, title: str, target_cents: int, saved_cents: int) -> None:
        _validate_id(goal_id, "goal")
        values = _goal_values(title, target_cents, saved_cents)
        with self._connection(write=True) as connection:
            cursor = connection.execute(
                "UPDATE goals SET title = ?, target_cents = ?, saved_cents = ? WHERE id = ?", (*values, goal_id)
            )
            if cursor.rowcount == 0:
                raise LookupError("Savings goal was not found.")

    def delete_goal(self, goal_id: int) -> None:
        _validate_id(goal_id, "goal")
        with self._connection(write=True) as connection:
            cursor = connection.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
            if cursor.rowcount == 0:
                raise LookupError("Savings goal was not found.")


def _bills_for_month(connection: sqlite3.Connection, month: str, last_day: int) -> tuple[BudgetBill, ...]:
    rows = connection.execute(
        """
        SELECT b.id, b.title, b.due_date, b.amount_cents, c.id, c.name, b.recurring, payment.entry_date, payment.amount_cents
        FROM bills AS b JOIN categories AS c ON c.id = b.category_id
        LEFT JOIN transactions AS payment ON payment.bill_id = b.id AND payment.bill_month = ?
        WHERE b.due_date BETWEEN ? AND ? OR (b.recurring = 1 AND b.due_date < ?) OR payment.id IS NOT NULL
        """,
        (month, f"{month}-01", f"{month}-{last_day:02d}", f"{month}-01"),
    )
    bills = []
    for bill_id, title, due_date, amount, category_id, name, recurring, paid_on, paid_amount in rows:
        day = min(int(due_date[-2:]), last_day)
        bills.append(BudgetBill(bill_id, title, f"{month}-{day:02d}", amount, category_id, name, bool(recurring), paid_on, due_date, paid_amount))
    return tuple(sorted(bills, key=lambda bill: (bill.due_date, bill.id)))


def _validate_month(value: str) -> date:
    try:
        selected = date.fromisoformat(f"{value}-01")
    except ValueError:
        raise ValueError("Choose a month using YYYY-MM.") from None
    if selected.isoformat()[:7] != value:
        raise ValueError("Choose a month using YYYY-MM.")
    return selected


def _validate_date(value: str) -> None:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return
    except (ValueError, TypeError):
        pass
    raise ValueError("Choose a date using YYYY-MM-DD.")


def _validate_amount(cents: int, *, minimum: int) -> None:
    if type(cents) is not int or not minimum <= cents <= MAX_AMOUNT_CENTS:
        qualifier = " at least $0.01 and" if minimum else " nonnegative and"
        raise ValueError(f"Enter an amount that is{qualifier} no more than $999,999,999.99.")


def _validate_id(value: int | None, item: str) -> None:
    if type(value) is not int or not 0 < value <= 2**63 - 1:
        raise ValueError(f"Choose a valid budget {item}.")


def _clean_text(value: str, name: str, limit: int) -> str:
    text = " ".join(value.split()) if isinstance(value, str) else ""
    if not text or len(text) > limit:
        raise ValueError(f"Enter a {name} between 1 and {limit} characters.")
    return text


def _category_key(name: str) -> str:
    return normalize("NFC", name.casefold())


def _require_category(connection: sqlite3.Connection, category_id: int) -> None:
    if connection.execute("SELECT id FROM categories WHERE id = ?", (category_id,)).fetchone() is None:
        raise LookupError("Budget category was not found.")


def _require_manual_transaction(connection: sqlite3.Connection, transaction_id: int) -> None:
    row = connection.execute("SELECT bill_id FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if row is None:
        raise LookupError("Budget transaction was not found.")
    if row[0] is not None:
        raise ValueError("Update or undo this payment from the bill where it was recorded.")


def _transaction_values(
    kind: str, title: str, amount_cents: int, entry_date: str, category_id: int | None
) -> tuple[str, str, int, str, int | None]:
    if kind not in ("income", "expense"):
        raise ValueError("Choose income or expense.")
    title = _clean_text(title, "transaction name", MAX_TITLE_LENGTH)
    _validate_amount(amount_cents, minimum=1)
    _validate_date(entry_date)
    if kind == "expense":
        _validate_id(category_id, "category")
    else:
        category_id = None
    return kind, title, amount_cents, entry_date, category_id


def _goal_values(title: str, target_cents: int, saved_cents: int) -> tuple[str, int, int]:
    title = _clean_text(title, "goal name", MAX_TITLE_LENGTH)
    _validate_amount(target_cents, minimum=1)
    _validate_amount(saved_cents, minimum=0)
    return title, target_cents, saved_cents


def _bill_values(title: str, category_id: int, amount_cents: int, due_date: str, recurring: bool) -> tuple[str, int, int, str, bool]:
    title = _clean_text(title, "bill name", MAX_TITLE_LENGTH)
    _validate_id(category_id, "category")
    _validate_amount(amount_cents, minimum=1)
    _validate_date(due_date)
    if not isinstance(recurring, bool):
        raise ValueError("Choose whether the bill repeats monthly.")
    return title, category_id, amount_cents, due_date, recurring
