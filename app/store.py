"""SQLite storage and the workflow state machine.

Prices are stored as text so that they stay exact decimals.
"""

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path

from app.domain.models import Transaction
from app.integrations.pricecharting_page import CardPage


class State(StrEnum):
    RECEIVED = "RECEIVED"
    RESEARCHING = "RESEARCHING"
    PRICING_COMPLETE = "PRICING_COMPLETE"
    AWAITING_PRICE = "AWAITING_PRICE"
    AWAITING_CONDITION = "AWAITING_CONDITION"
    AWAITING_PHOTOS = "AWAITING_PHOTOS"
    GENERATING_LISTING = "GENERATING_LISTING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    PUBLISHING = "PUBLISHING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


# PUBLISHING gains its transitions when eBay publishing is built.
_ALLOWED = {
    State.RECEIVED: {State.RESEARCHING, State.FAILED, State.CANCELLED},
    State.RESEARCHING: {State.PRICING_COMPLETE, State.FAILED, State.CANCELLED},
    State.PRICING_COMPLETE: {
        State.AWAITING_PRICE,
        State.AWAITING_CONDITION,
        State.FAILED,
        State.CANCELLED,
    },
    State.AWAITING_PRICE: {State.AWAITING_CONDITION, State.CANCELLED},
    State.AWAITING_CONDITION: {State.AWAITING_PHOTOS, State.CANCELLED},
    State.AWAITING_PHOTOS: {State.GENERATING_LISTING, State.CANCELLED},
    State.GENERATING_LISTING: {State.AWAITING_APPROVAL, State.CANCELLED},
    State.AWAITING_APPROVAL: {State.APPROVED, State.CANCELLED},
    State.APPROVED: {State.CANCELLED},
}
# Work that only exists in memory, so it cannot continue after a restart.
_IN_PROGRESS = (State.RECEIVED, State.RESEARCHING, State.PRICING_COMPLETE)
_FINISHED = (State.PUBLISHED, State.FAILED, State.CANCELLED)

SIDES = ("front", "back")

_SCHEMA = """
CREATE TABLE cards (
    id INTEGER PRIMARY KEY,
    pricecharting_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    set_name TEXT NOT NULL,
    collector_number TEXT,
    ungraded_estimate TEXT,
    estimate_currency TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE workflows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    source_url TEXT NOT NULL,
    state TEXT NOT NULL,
    card_id INTEGER REFERENCES cards(id),
    condition TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX workflows_by_user_state ON workflows (user_id, state);
CREATE TABLE workflow_events (
    id INTEGER PRIMARY KEY,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    from_state TEXT,
    to_state TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX workflow_events_by_workflow ON workflow_events (workflow_id);
CREATE TABLE transactions (
    id INTEGER PRIMARY KEY,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    price TEXT NOT NULL,
    currency TEXT NOT NULL,
    sale_date TEXT NOT NULL,
    condition TEXT NOT NULL,
    is_graded INTEGER NOT NULL,
    source TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    title TEXT,
    url TEXT
);
CREATE INDEX transactions_by_workflow ON transactions (workflow_id);
CREATE TABLE listing_images (
    id INTEGER PRIMARY KEY,
    workflow_id INTEGER NOT NULL REFERENCES workflows(id),
    side TEXT NOT NULL CHECK (side IN ('front', 'back')),
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (workflow_id, side)
);
"""

# Added in version 2.
_LISTINGS_SCHEMA = """
CREATE TABLE listings (
    id INTEGER PRIMARY KEY,
    workflow_id INTEGER NOT NULL UNIQUE REFERENCES workflows(id),
    sku TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    suggested_price TEXT,
    price TEXT,
    currency TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    editing TEXT CHECK (editing IN ('title', 'description', 'price')),
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""

# Added in version 3: when the listing was last put in an eBay upload file.
_EXPORT_SCHEMA = "ALTER TABLE listings ADD COLUMN exported_at TEXT;"

# Added in version 4: the user's own price in pounds, asked for when a lookup is blocked.
_PRICE_SCHEMA = "ALTER TABLE workflows ADD COLUMN asking_price TEXT;"

_VERSIONS = (_SCHEMA, _LISTINGS_SCHEMA, _EXPORT_SCHEMA, _PRICE_SCHEMA)

_SELECT = """
SELECT w.*, c.pricecharting_id, c.name, c.set_name, c.collector_number, c.ungraded_estimate, c.estimate_currency,
       (SELECT group_concat(side) FROM listing_images i WHERE i.workflow_id = w.id) AS sides
FROM workflows w LEFT JOIN cards c ON c.id = w.card_id
"""


class InvalidTransition(Exception):
    pass


@dataclass(frozen=True)
class Listing:
    workflow_id: int
    sku: str
    title: str
    description: str
    suggested_price: Decimal | None
    price: Decimal | None
    currency: str
    # Goes up with every edit, so an approval can name exactly what was approved.
    revision: int
    # The field whose new value the user is about to type.
    editing: str | None
    created_at: datetime
    exported: bool


@dataclass(frozen=True)
class Workflow:
    id: int
    user_id: int
    chat_id: int
    source_url: str
    state: State
    condition: str | None
    product_id: str | None
    card_name: str | None
    set_name: str | None
    collector_number: str | None
    ungraded_estimate: Decimal | None
    estimate_currency: str | None
    photo_sides: frozenset[str]
    asking_price: Decimal | None

    @property
    def missing_side(self) -> str | None:
        return next((side for side in SIDES if side not in self.photo_sides), None)

    @property
    def needs_input(self) -> bool:
        """True while this card must be dealt with before starting another."""
        if self.state is State.AWAITING_PHOTOS:
            return self.missing_side is not None
        return self.state in (
            *_IN_PROGRESS,
            State.AWAITING_PRICE,
            State.AWAITING_CONDITION,
            State.AWAITING_APPROVAL,
        )

    @property
    def can_write_listing(self) -> bool:
        if self.state is State.AWAITING_PHOTOS:
            return self.missing_side is None
        return self.state is State.GENERATING_LISTING


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _listing(row: sqlite3.Row) -> Listing:
    suggested, price = row["suggested_price"], row["price"]
    return Listing(
        workflow_id=row["workflow_id"],
        sku=row["sku"],
        title=row["title"],
        description=row["description"],
        suggested_price=None if suggested is None else Decimal(suggested),
        price=None if price is None else Decimal(price),
        currency=row["currency"],
        revision=row["revision"],
        editing=row["editing"],
        created_at=datetime.fromisoformat(row["created_at"]),
        exported=row["exported_at"] is not None,
    )


class Store:
    def __init__(self, path: Path | str) -> None:
        if isinstance(path, Path):
            path.parent.mkdir(parents=True, exist_ok=True)
        # The default journal is kept on purpose: WAL needs shared memory, which is
        # unreliable on Unraid's /mnt/user file system.
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > len(_VERSIONS):
            raise RuntimeError(f"The database (version {version}) is from a newer app.")
        for number, schema in enumerate(_VERSIONS[version:], start=version + 1):
            self._db.executescript(f"BEGIN; {schema} PRAGMA user_version = {number}; COMMIT;")

    def close(self) -> None:
        self._db.close()

    def create_workflow(self, user_id: int, chat_id: int, source_url: str) -> Workflow:
        now = _now()
        with self._db:
            cursor = self._db.execute(
                "INSERT INTO workflows (user_id, chat_id, source_url, state, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, chat_id, source_url, State.RECEIVED, now, now),
            )
            assert cursor.lastrowid is not None
            self._add_event(cursor.lastrowid, None, State.RECEIVED, None)
        return self.get(cursor.lastrowid)

    def get(self, workflow_id: int) -> Workflow:
        rows = self._select("WHERE w.id = ?", (workflow_id,))
        if not rows:
            raise KeyError(workflow_id)
        return rows[0]

    def for_user(self, workflow_id: int, user_id: int) -> Workflow | None:
        rows = self._select("WHERE w.id = ? AND w.user_id = ?", (workflow_id, user_id))
        return rows[0] if rows else None

    def unfinished(self, user_id: int) -> list[Workflow]:
        marks = ",".join("?" * len(_FINISHED))
        return self._select(
            f"WHERE w.user_id = ? AND w.state NOT IN ({marks}) ORDER BY w.id", (user_id, *_FINISHED)
        )

    def current(self, user_id: int) -> Workflow | None:
        """The one card that is waiting for this user."""
        return next((w for w in reversed(self.unfinished(user_id)) if w.needs_input), None)

    def count_by_state(self, user_id: int) -> dict[State, int]:
        rows = self._db.execute(
            "SELECT state, count(*) FROM workflows WHERE user_id = ? GROUP BY state", (user_id,)
        )
        return {State(state): count for state, count in rows}

    def transition(self, workflow_id: int, to: State, detail: str | None = None) -> Workflow:
        with self._db:
            self._transition(workflow_id, to, detail)
        return self.get(workflow_id)

    def save_research(self, workflow_id: int, page: CardPage) -> Workflow:
        with self._db:
            card_id = self._db.execute(
                "INSERT INTO cards (pricecharting_id, name, set_name, collector_number,"
                " ungraded_estimate, estimate_currency, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (pricecharting_id) DO UPDATE SET name = excluded.name,"
                " set_name = excluded.set_name, collector_number = excluded.collector_number,"
                " ungraded_estimate = excluded.ungraded_estimate,"
                " estimate_currency = excluded.estimate_currency, updated_at = excluded.updated_at"
                " RETURNING id",
                (
                    page.product_id,
                    page.name,
                    page.set_name,
                    page.collector_number,
                    None if page.ungraded_estimate is None else str(page.ungraded_estimate),
                    page.estimate_currency,
                    _now(),
                ),
            ).fetchone()[0]
            self._db.execute(
                "UPDATE workflows SET card_id = ? WHERE id = ?", (card_id, workflow_id)
            )
            self._save_transactions(workflow_id, page.transactions)
            self._transition(workflow_id, State.PRICING_COMPLETE, None)
        return self.get(workflow_id)

    def transactions(self, workflow_id: int) -> list[Transaction]:
        rows = self._db.execute(
            "SELECT * FROM transactions WHERE workflow_id = ? ORDER BY id", (workflow_id,)
        )
        return [
            Transaction(
                price=Decimal(r["price"]),
                currency=r["currency"],
                sale_date=date.fromisoformat(r["sale_date"]),
                condition=r["condition"],
                is_graded=bool(r["is_graded"]),
                source=r["source"],
                retrieved_at=datetime.fromisoformat(r["retrieved_at"]),
                title=r["title"],
                url=r["url"],
            )
            for r in rows
        ]

    def set_asking_price(self, workflow_id: int, price: Decimal) -> Workflow:
        with self._db:
            self._transition(workflow_id, State.AWAITING_CONDITION, f"own price {price}")
            self._db.execute(
                "UPDATE workflows SET asking_price = ? WHERE id = ?", (str(price), workflow_id)
            )
        return self.get(workflow_id)

    def set_condition(self, workflow_id: int, condition: str) -> Workflow:
        with self._db:
            self._transition(workflow_id, State.AWAITING_PHOTOS, condition)
            self._db.execute(
                "UPDATE workflows SET condition = ? WHERE id = ?", (condition, workflow_id)
            )
        return self.get(workflow_id)

    def add_image(self, workflow_id: int, side: str, path: str, sha256: str) -> Workflow:
        with self._db:
            self._db.execute(
                "INSERT INTO listing_images (workflow_id, side, path, sha256, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (workflow_id, side, path, sha256, _now()),
            )
        return self.get(workflow_id)

    def photo_paths(self, workflow_id: int) -> list[str]:
        """Front first: eBay shows the first photo in search results."""
        rows = self._db.execute(
            "SELECT path FROM listing_images WHERE workflow_id = ? ORDER BY side = 'back'",
            (workflow_id,),
        )
        return [row["path"] for row in rows]

    def listing(self, workflow_id: int) -> Listing | None:
        row = self._db.execute(
            "SELECT * FROM listings WHERE workflow_id = ?", (workflow_id,)
        ).fetchone()
        return _listing(row) if row else None

    def listings(self) -> list[Listing]:
        return [_listing(row) for row in self._db.execute("SELECT * FROM listings ORDER BY id")]

    def save_listing(
        self,
        workflow_id: int,
        *,
        title: str,
        description: str,
        suggested_price: Decimal | None,
        currency: str,
        model: str,
    ) -> Listing:
        """Store the first draft and ask for approval. The user's own price comes first."""
        now = datetime.now(UTC)
        asking = self.get(workflow_id).asking_price
        price = suggested_price if asking is None else asking
        with self._db:
            self._transition(workflow_id, State.AWAITING_APPROVAL, None)
            self._db.execute(
                "INSERT INTO listings (workflow_id, sku, title, description, suggested_price,"
                " price, currency, model, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    workflow_id,
                    # The date keeps SKUs unique on eBay if the database is ever recreated.
                    f"PKM-{now:%Y%m%d}-{workflow_id}",
                    title,
                    description,
                    None if suggested_price is None else str(suggested_price),
                    None if price is None else str(price),
                    currency,
                    model,
                    now.isoformat(),
                    now.isoformat(),
                ),
            )
        return self._existing_listing(workflow_id)

    def start_edit(self, workflow_id: int, field: str | None) -> None:
        with self._db:
            self._db.execute(
                "UPDATE listings SET editing = ? WHERE workflow_id = ?", (field, workflow_id)
            )

    def edit_listing(self, workflow_id: int, field: str, value: str) -> Listing:
        if field not in ("title", "description", "price"):
            raise ValueError(field)
        if self.get(workflow_id).state is not State.AWAITING_APPROVAL:
            raise InvalidTransition(f"Workflow {workflow_id} can no longer be edited.")
        with self._db:
            self._db.execute(
                f"UPDATE listings SET {field} = ?, editing = NULL, revision = revision + 1,"
                " updated_at = ? WHERE workflow_id = ?",
                (value, _now(), workflow_id),
            )
        return self._existing_listing(workflow_id)

    def approved(self, user_id: int) -> list[Listing]:
        rows = self._db.execute(
            "SELECT l.* FROM listings l JOIN workflows w ON w.id = l.workflow_id"
            " WHERE w.user_id = ? AND w.state = ? ORDER BY w.id",
            (user_id, State.APPROVED),
        )
        return [_listing(row) for row in rows]

    def mark_exported(self, workflow_ids: Iterable[int], file_name: str) -> None:
        """Record which file each card went into, so it is not uploaded twice by accident."""
        now = _now()
        with self._db:
            for workflow_id in workflow_ids:
                self._db.execute(
                    "UPDATE listings SET exported_at = ? WHERE workflow_id = ?", (now, workflow_id)
                )
                self._add_event(workflow_id, State.APPROVED, State.APPROVED, f"in {file_name}")

    def _existing_listing(self, workflow_id: int) -> Listing:
        listing = self.listing(workflow_id)
        assert listing is not None
        return listing

    def fail_interrupted(self) -> list[Workflow]:
        """Close work that a restart cut off. Call once at startup."""
        marks = ",".join("?" * len(_IN_PROGRESS))
        interrupted = self._select(f"WHERE w.state IN ({marks})", _IN_PROGRESS)
        return [self.transition(w.id, State.FAILED, "app restarted") for w in interrupted]

    def _select(self, where: str, params: Iterable[object]) -> list[Workflow]:
        return [
            Workflow(
                id=r["id"],
                user_id=r["user_id"],
                chat_id=r["chat_id"],
                source_url=r["source_url"],
                state=State(r["state"]),
                condition=r["condition"],
                product_id=r["pricecharting_id"],
                card_name=r["name"],
                set_name=r["set_name"],
                collector_number=r["collector_number"],
                ungraded_estimate=(
                    None if r["ungraded_estimate"] is None else Decimal(r["ungraded_estimate"])
                ),
                estimate_currency=r["estimate_currency"],
                photo_sides=frozenset(r["sides"].split(",") if r["sides"] else ()),
                asking_price=None if r["asking_price"] is None else Decimal(r["asking_price"]),
            )
            for r in self._db.execute(_SELECT + where, tuple(params))
        ]

    def _transition(self, workflow_id: int, to: State, detail: str | None) -> None:
        row = self._db.execute(
            "SELECT state FROM workflows WHERE id = ?", (workflow_id,)
        ).fetchone()
        if row is None:
            raise KeyError(workflow_id)
        current = State(row["state"])
        if to not in _ALLOWED.get(current, ()):
            raise InvalidTransition(f"Workflow {workflow_id} cannot go from {current} to {to}.")
        self._db.execute(
            "UPDATE workflows SET state = ?, updated_at = ? WHERE id = ?", (to, _now(), workflow_id)
        )
        self._add_event(workflow_id, current, to, detail)

    def _add_event(
        self, workflow_id: int, from_state: State | None, to: State, detail: str | None
    ) -> None:
        self._db.execute(
            "INSERT INTO workflow_events (workflow_id, from_state, to_state, detail, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (workflow_id, from_state, to, detail, _now()),
        )

    def _save_transactions(self, workflow_id: int, transactions: Iterable[Transaction]) -> None:
        self._db.executemany(
            "INSERT INTO transactions (workflow_id, price, currency, sale_date, condition,"
            " is_graded, source, retrieved_at, title, url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    workflow_id,
                    str(t.price),
                    t.currency,
                    t.sale_date.isoformat(),
                    t.condition,
                    t.is_graded,
                    t.source,
                    t.retrieved_at.isoformat(),
                    t.title,
                    t.url,
                )
                for t in transactions
            ],
        )
