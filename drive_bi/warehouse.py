"""Transactions, assertions et restitution SQL du pipeline local."""

import hashlib
import json
import sqlite3
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock

from .fixtures import PRODUCTS, STORES, Batch


STORE_LABELS = dict(STORES)
PRODUCT_CODES = {row[0] for row in PRODUCTS}
ORDER_FIELDS = ("event_id", "line_id", "store", "sku", "ordered_at", "recorded_at", "ordered_units",
                "picked_units", "substituted_units", "promotion")
STOCK_FIELDS = ("event_id", "store", "sku", "stock_at", "available_units")
LOCKED_ORDER_FIELDS = ("store", "sku", "ordered_at", "ordered_units", "promotion")
STALE_MINUTES = 120
MAX_LOOKBACK_MINUTES = 1080

SCHEMA = """
CREATE TABLE IF NOT EXISTS product (
    sku TEXT PRIMARY KEY, label TEXT NOT NULL, category TEXT NOT NULL, price_cents INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    event_id TEXT PRIMARY KEY, line_id TEXT NOT NULL, store TEXT NOT NULL, sku TEXT NOT NULL,
    ordered_at TEXT NOT NULL, recorded_at TEXT NOT NULL, ordered_units INTEGER NOT NULL,
    picked_units INTEGER NOT NULL, substituted_units INTEGER NOT NULL, promotion INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS order_versions ON orders(line_id, recorded_at DESC);
CREATE TABLE IF NOT EXISTS stocks (
    event_id TEXT PRIMARY KEY, store TEXT NOT NULL, sku TEXT NOT NULL, stock_at TEXT NOT NULL,
    available_units INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS stock_lookup ON stocks(store, sku, stock_at DESC);
CREATE TABLE IF NOT EXISTS pipeline (
    id INTEGER PRIMARY KEY, digest TEXT NOT NULL, batch TEXT NOT NULL, batch_key TEXT NOT NULL,
    status TEXT NOT NULL, version INTEGER NOT NULL, rows INTEGER NOT NULL,
    issues TEXT NOT NULL, at TEXT NOT NULL, duration_ms REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS pipeline_digest ON pipeline(digest);
CREATE TABLE IF NOT EXISTS facts (
    version INTEGER NOT NULL, event_id TEXT NOT NULL, line_id TEXT NOT NULL,
    date TEXT NOT NULL, store TEXT NOT NULL, sku TEXT NOT NULL, product TEXT NOT NULL,
    category TEXT NOT NULL, ordered_at TEXT NOT NULL, recorded_at TEXT NOT NULL, stock_at TEXT,
    ordered_units INTEGER NOT NULL, picked_units INTEGER NOT NULL, substituted_units INTEGER NOT NULL,
    unfulfilled_units INTEGER NOT NULL, promotion INTEGER NOT NULL, stock INTEGER,
    freshness_minutes INTEGER, state TEXT NOT NULL, unmet_value_cents INTEGER NOT NULL,
    PRIMARY KEY (version, line_id)
);
CREATE INDEX IF NOT EXISTS fact_filters ON facts(version, date, store, category);
"""

BUILD_FACTS_SQL = """
INSERT INTO facts
WITH deduped AS (
    SELECT *, ROW_NUMBER() OVER (PARTITION BY line_id ORDER BY recorded_at DESC, event_id DESC) AS version_rank
    FROM orders
),
joined AS (
    SELECT o.*, p.label AS product, p.category, p.price_cents, s.available_units AS stock, s.stock_at,
           CASE WHEN s.stock_at IS NOT NULL
                THEN ROUND((julianday(o.ordered_at) - julianday(s.stock_at)) * 1440)
           END AS freshness_minutes
    FROM deduped o
    JOIN product p USING(sku)
    LEFT JOIN stocks s ON s.event_id = (
        SELECT event_id FROM stocks
        WHERE store = o.store AND sku = o.sku
          AND stock_at <= o.ordered_at
          AND julianday(stock_at) >= julianday(o.ordered_at) - :lookback / 1440.0
        ORDER BY stock_at DESC, event_id DESC LIMIT 1
    )
    WHERE o.version_rank = 1
)
SELECT :version, event_id, line_id, substr(ordered_at, 1, 10), store, sku, product, category,
       ordered_at, recorded_at, stock_at, ordered_units, picked_units, substituted_units,
       ordered_units - picked_units - substituted_units, promotion, stock, freshness_minutes,
       CASE
           WHEN picked_units = ordered_units THEN 'ok'
           WHEN stock_at IS NULL THEN 'stock_inconnu'
           WHEN freshness_minutes > :stale THEN 'flux_perime'
           WHEN stock = 0 THEN 'rupture'
           ELSE 'ecart_stock'
       END,
       (ordered_units - picked_units - substituted_units) * price_cents
FROM joined
"""


class Quality:
    def __init__(self):
        self.details = {}
        self.counts = Counter()

    def add(self, rule, severity, detail):
        self.counts[(rule, severity)] += 1
        self.details.setdefault((rule, severity), detail)

    def issues(self):
        return [
            {"rule": rule, "severity": severity, "count": count, "detail": self.details[(rule, severity)]}
            for (rule, severity), count in sorted(self.counts.items(), key=lambda item: (item[0][1] != "error", item[0][0]))
        ]

    def blocked(self):
        return any(severity == "error" for _, severity in self.counts)


def _iso_utc(value):
    if not isinstance(value, str):
        raise ValueError("horodatage non textuel")
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None or parsed.microsecond:
        raise ValueError("heure UTC précise à la seconde requise")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _validate(source, fields, kind, quality):
    if not isinstance(source, dict) or set(source) != set(fields):
        quality.add("SCHEMA", "error", f"Champs manquants ou inattendus dans {kind}.")
        return None
    row = {field: source[field] for field in fields}
    for field in ("event_id", "store", "sku") + (("line_id",) if kind == "orders" else ()):
        if not isinstance(row[field], str) or not row[field].strip() or row[field] != row[field].strip():
            quality.add("IDENTIFIANT", "error", f"Identifiant vide ou mal formé dans {kind}.")
            return None
    if row["store"] not in STORE_LABELS or row["sku"] not in PRODUCT_CODES:
        quality.add("REFERENTIEL", "error", "Référence article ou Drive absente du référentiel.")
        return None
    try:
        times = ("ordered_at", "recorded_at") if kind == "orders" else ("stock_at",)
        row.update({field: _iso_utc(row[field]) for field in times})
    except ValueError:
        quality.add("HORODATAGE", "error", f"Horodatage invalide dans {kind}.")
        return None
    if kind == "orders":
        if row["recorded_at"] < row["ordered_at"]:
            quality.add("HORODATAGE", "error", "Un événement de préparation précède la commande.")
            return None
        qs = [row[field] for field in ("ordered_units", "picked_units", "substituted_units")]
        if (any(type(qty) is not int or qty < 0 or qty > 100_000 for qty in qs)
                or not qs[0] or sum(qs[1:]) > qs[0] or type(row["promotion"]) is not int
                or row["promotion"] not in (0, 1)):
            quality.add("QUANTITES", "error", "La préparation et les substitutions doivent rester dans la quantité commandée.")
            return None
    elif type(row["available_units"]) is not int or not 0 <= row["available_units"] <= 1_000_000:
        quality.add("QUANTITES", "error", "La disponibilité en stock doit être un entier positif ou nul.")
        return None
    return row


def _candidate(conn, sources, fields, kind, quality):
    accepted = {}
    versions = {}
    identity = {}
    for source in sources:
        row = _validate(source, fields, kind, quality)
        if row is None:
            continue
        event_id = row["event_id"]
        previous = accepted.get(event_id)
        if previous is None:
            existing = conn.execute(f"SELECT * FROM {kind} WHERE event_id = ?", (event_id,)).fetchone()
            previous = dict(existing) if existing else None
        if previous is not None:
            if row == previous:
                quality.add("DOUBLON_IDENTIQUE", "warning", "Réémission identique ignorée.")
            else:
                quality.add("DOUBLON_CONFLICTUEL", "error", "Le même identifiant pointe vers des contenus différents.")
            continue
        if kind == "orders":
            key = row["line_id"]
            fixed = tuple(row[field] for field in LOCKED_ORDER_FIELDS)
            older = identity.get(key)
            if older is None:
                existing = conn.execute("SELECT * FROM orders WHERE line_id = ? LIMIT 1", (key,)).fetchone()
                older = tuple(existing[field] for field in LOCKED_ORDER_FIELDS) if existing else None
            if older is not None and older != fixed:
                quality.add("LIGNE_MUTEE", "error", "Une correction modifie les attributs de la ligne d’origine.")
                continue
            identity[key] = fixed
            lookup, value = (key, row["recorded_at"]), (row["picked_units"], row["substituted_units"])
            prior = versions.get(lookup)
            if prior is None:
                existing = conn.execute(
                    "SELECT picked_units, substituted_units FROM orders WHERE line_id = ? AND recorded_at = ?", lookup
                ).fetchone()
                prior = tuple(existing) if existing else None
        else:
            lookup, value = (row["store"], row["sku"], row["stock_at"]), row["available_units"]
            prior = versions.get(lookup)
            if prior is None:
                existing = conn.execute(
                    "SELECT available_units FROM stocks WHERE store = ? AND sku = ? AND stock_at = ?", lookup
                ).fetchone()
                prior = existing[0] if existing else None
        if prior is not None:
            if prior == value:
                quality.add("DOUBLON_IDENTIQUE", "warning", "Version logique ou relevé identique ignorés.")
            else:
                quality.add("VERSION_AMBIGUE", "error", "Deux valeurs différentes partagent la même clé et le même horodatage.")
            continue
        versions[lookup] = value
        accepted[event_id] = row
    return [tuple(row[field] for field in fields) for row in accepted.values()]


class Warehouse:
    def __init__(self, path="runtime/drive.sqlite3"):
        self.path = str(path)
        self._lock = RLock()
        self._memory = sqlite3.connect(":memory:", check_same_thread=False) if self.path == ":memory:" else None
        if self._memory is None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript(SCHEMA)
            conn.executemany("INSERT OR IGNORE INTO product VALUES (?, ?, ?, ?)", PRODUCTS)

    def close(self):
        with self._lock:
            if self._memory is not None:
                self._memory.close()

    @contextmanager
    def _connection(self):
        with self._lock:
            conn = self._memory if self._memory is not None else sqlite3.connect(self.path, timeout=15)
            conn.row_factory = sqlite3.Row
            try:
                with conn:
                    yield conn
            finally:
                if self._memory is None:
                    conn.close()

    @staticmethod
    def _version(conn):
        return conn.execute("SELECT COALESCE(MAX(version), 0) FROM pipeline WHERE status = 'published'").fetchone()[0]

    def has_publish(self):
        with self._connection() as conn:
            return self._version(conn) > 0

    def active_version(self):
        with self._connection() as conn:
            return self._version(conn)

    @staticmethod
    def _result(row, replayed=False):
        result = dict(row)
        result["issues"] = json.loads(row["issues"])
        result["replayed"] = replayed
        return result

    def publish(self, batch: Batch):
        start = time.perf_counter()
        digest = hashlib.sha256(json.dumps(
            [batch.key, batch.orders, batch.stocks], sort_keys=True, ensure_ascii=False
        ).encode()).hexdigest()
        with self._connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cached = conn.execute("SELECT * FROM pipeline WHERE digest = ?", (digest,)).fetchone()
            if cached:
                return self._result(cached, replayed=True)
            version = self._version(conn)
            quality = Quality()
            orders = _candidate(conn, batch.orders, ORDER_FIELDS, "orders", quality)
            stocks = _candidate(conn, batch.stocks, STOCK_FIELDS, "stocks", quality)
            if not orders and not stocks and not quality.blocked():
                quality.add("LOT_VIDE", "error", "Le lot ne contient aucun nouvel événement.")
            status = "blocked" if quality.blocked() else "published"
            if status == "published":
                version += 1
                conn.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", orders)
                conn.executemany("INSERT INTO stocks VALUES (?, ?, ?, ?, ?)", stocks)
                conn.execute(BUILD_FACTS_SQL, {"version": version, "stale": STALE_MINUTES, "lookback": MAX_LOOKBACK_MINUTES})
            rows = conn.execute("SELECT COUNT(*) FROM facts WHERE version = ?", (version,)).fetchone()[0]
            cursor = conn.execute(
                "INSERT INTO pipeline(digest,batch,batch_key,status,version,rows,issues,at,duration_ms) VALUES(?,?,?,?,?,?,?,?,?)",
                (digest, batch.name, batch.key, status, version, rows, json.dumps(quality.issues(), ensure_ascii=False),
                 datetime.now(timezone.utc).isoformat(timespec="seconds"), round((time.perf_counter() - start) * 1000, 2))
            )
            result = conn.execute("SELECT * FROM pipeline WHERE id = ?", (cursor.lastrowid,)).fetchone()
            return self._result(result)

    def history(self):
        with self._connection() as conn:
            return [self._result(row) for row in conn.execute("SELECT * FROM pipeline ORDER BY id DESC")]

    def dimensions(self):
        with self._connection() as conn:
            start, end = conn.execute(
                "SELECT MIN(date), MAX(date) FROM facts WHERE version = ?", (self._version(conn),)
            ).fetchone()
        return {"stores": list(STORE_LABELS), "store_labels": dict(STORE_LABELS),
                "categories": sorted({row[2] for row in PRODUCTS}), "start": start, "end": end}

    @staticmethod
    def _filter(version, start, end, store, category):
        clauses, params = ["version = ?"], [version]
        for expression, value in (("date >= ?", start), ("date <= ?", end), ("store = ?", store), ("category = ?", category)):
            if value is not None:
                clauses.append(expression)
                params.append(value)
        return " AND ".join(clauses), params

    def kpis(self, start=None, end=None, store=None, category=None):
        with self._connection() as conn:
            where, params = self._filter(self._version(conn), start, end, store, category)
            return [dict(row) for row in conn.execute(
                f"""
                SELECT date, store, category, COUNT(*) AS line_count,
                       SUM(ordered_units) AS ordered_units, SUM(picked_units) AS picked_units,
                       SUM(substituted_units) AS substituted_units, SUM(unfulfilled_units) AS unfulfilled_units,
                       (SUM(picked_units) + SUM(substituted_units)) * 1.0 / SUM(ordered_units) AS fill_rate,
                       SUM(picked_units) * 1.0 / SUM(ordered_units) AS original_fill_rate,
                       SUM(state = 'rupture') AS stockout_lines, SUM(state = 'flux_perime') AS stale_lines,
                       SUM(state = 'ecart_stock') AS suspect_lines, SUM(state = 'stock_inconnu') AS unknown_lines,
                       SUM(unmet_value_cents) AS unmet_value_cents
                FROM facts WHERE {where}
                GROUP BY date, store, category ORDER BY date, store, category
                """, params)]

    def incidents(self, start=None, end=None, store=None, category=None):
        with self._connection() as conn:
            where, params = self._filter(self._version(conn), start, end, store, category)
            return [dict(row) for row in conn.execute(
                f"""
                SELECT *, line_id AS order_line, stock AS available_units
                FROM facts WHERE {where} AND state != 'ok'
                ORDER BY date DESC, unfulfilled_units DESC, store, sku
                """, params)]
