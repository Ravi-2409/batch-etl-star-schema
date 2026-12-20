"""Deterministic synthetic data generator for the fictional "Northwind Outfitters" OLTP.

The generator simulates N business days of a retail chain and writes one CSV per source
table into ``out_dir``. Every *version* of a mutable row is written (customers, products,
stores and orders change over time), each stamped with ``updated_at``. The extractor in
``retail_dw.source`` then emulates querying the live OLTP "as it looked" at the end of any
day, which is what lets you replay history and run any day deterministically.

Realistic messiness is injected on purpose so the pipeline has something to handle:

* changing customer attributes (moves, loyalty tier changes)  -> SCD Type 2
* email corrections and product price changes                 -> SCD Type 1
* customers synced late from the CRM (after their first order) -> inferred members
* store POS terminals that sync orders the next morning       -> late-arriving facts
* returns that update an order days later                     -> fact updates
* dirty values: emails with spaces/case, country spellings, duplicate order lines,
  negative quantities, missing product ids                    -> cleaning + validation

Same seed + same Faker version => byte-identical CSVs.
"""

from __future__ import annotations

import csv
import random
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from faker import Faker

# (city, state, country) for customers and stores. Real places, fake people.
CITIES: list[tuple[str, str, str]] = [
    ("Seattle", "WA", "US"),
    ("Portland", "OR", "US"),
    ("San Francisco", "CA", "US"),
    ("Denver", "CO", "US"),
    ("Austin", "TX", "US"),
    ("Chicago", "IL", "US"),
    ("Boston", "MA", "US"),
    ("New York", "NY", "US"),
    ("Atlanta", "GA", "US"),
    ("Toronto", "ON", "CA"),
    ("Vancouver", "BC", "CA"),
]

REGION_BY_STATE = {
    "WA": "West", "OR": "West", "CA": "West", "CO": "Mountain", "TX": "South",
    "IL": "Midwest", "MA": "Northeast", "NY": "Northeast", "GA": "South",
    "ON": "Canada", "BC": "Canada",
}

# Dirty spellings that the staging layer must normalise.
COUNTRY_VARIANTS = {"US": ["US", "USA", "United States", "us "], "CA": ["CA", "Canada", "can"]}

CATEGORIES: dict[str, list[str]] = {
    "Footwear": ["Trail Runner", "Hiking Boot", "Camp Sandal", "Winter Boot"],
    "Apparel": ["Rain Jacket", "Fleece", "Base Layer", "Hiking Pants", "Wool Socks"],
    "Camping": ["Tent", "Sleeping Bag", "Camp Stove", "Headlamp"],
    "Climbing": ["Harness", "Chalk Bag", "Climbing Rope", "Helmet"],
    "Cycling": ["Bike Light", "Cycling Gloves", "Water Bottle Cage"],
}
BRANDS = ["Summitcraft", "Northpeak", "Riverstone", "Alder & Fir", "Granite Labs"]
TIERS = ["BRONZE", "SILVER", "GOLD"]
PAYMENT_METHODS = ["CARD", "CARD", "CARD", "GIFT_CARD", "CASH", "WALLET"]

FIELDS: dict[str, list[str]] = {
    "customers": [
        "customer_id", "first_name", "last_name", "email", "city", "state", "country",
        "loyalty_tier", "created_at", "updated_at",
    ],
    "products": [
        "product_id", "product_name", "category", "brand", "list_price", "created_at",
        "updated_at",
    ],
    "stores": [
        "store_id", "store_name", "store_type", "city", "state", "region", "opened_date",
        "created_at", "updated_at",
    ],
    "orders": [
        "order_id", "customer_id", "store_id", "order_ts", "order_status",
        "payment_method", "created_at", "updated_at",
    ],
    "order_items": [
        "order_id", "line_number", "product_id", "quantity", "unit_price",
        "discount_amount", "created_at", "updated_at",
    ],
}


@dataclass
class GeneratorConfig:
    """Knobs for the simulation. Defaults produce ~1,400 orders over 14 days."""

    out_dir: Path
    start_date: date = date(2026, 1, 1)
    days: int = 14
    seed: int = 42
    initial_customers: int = 200
    new_customers_per_day: int = 8
    orders_per_day: int = 100
    late_customer_rate: float = 0.25  # share of new customers synced a day late
    late_order_rate: float = 0.06  # share of in-store orders synced the next morning
    return_rate: float = 0.03
    customer_change_per_day: int = 6
    dirty: bool = True  # inject dirty values (turn off for clean unit-test fixtures)


@dataclass
class _State:
    customers: dict[str, dict[str, Any]] = field(default_factory=dict)
    products: dict[str, dict[str, Any]] = field(default_factory=dict)
    rows: dict[str, list[dict[str, Any]]] = field(
        default_factory=lambda: {name: [] for name in FIELDS}
    )


def _ts(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def _at(day: date, rng: random.Random, start_hour: int = 8, end_hour: int = 22) -> datetime:
    seconds = rng.randint(start_hour * 3600, end_hour * 3600 - 1)
    return datetime.combine(day, time()) + timedelta(seconds=seconds)


class RetailDataGenerator:
    """Simulates the OLTP system day by day and records every row version."""

    def __init__(self, config: GeneratorConfig) -> None:
        self.cfg = config
        self.rng = random.Random(config.seed)
        self.fake = Faker("en_US")
        self.fake.seed_instance(config.seed)
        self.state = _State()
        self._customer_seq = 0
        self._order_seq = 0

    # ------------------------------------------------------------------ helpers
    def _dirty_email(self, email: str) -> str:
        if not self.cfg.dirty:
            return email
        roll = self.rng.random()
        if roll < 0.08:
            return f"  {email.upper()} "  # whitespace + upper case
        if roll < 0.10:
            return email.replace("@", "#")  # invalid -> validation warning
        return email

    def _dirty_country(self, country: str) -> str:
        if not self.cfg.dirty:
            return country
        return self.rng.choice(COUNTRY_VARIANTS[country])

    def _emit(self, table: str, row: dict[str, Any]) -> None:
        self.state.rows[table].append(dict(row))

    # ------------------------------------------------------------- dimensions
    def _make_stores(self) -> None:
        epoch = datetime(2025, 12, 31, 0, 0, 0)
        stores = [
            ("S001", "Seattle Flagship", "PHYSICAL", 0),
            ("S002", "Portland Pearl", "PHYSICAL", 1),
            ("S003", "SF Mission", "PHYSICAL", 2),
            ("S004", "Denver LoDo", "PHYSICAL", 3),
            ("S005", "Austin South", "PHYSICAL", 4),
            ("S006", "Chicago Loop", "PHYSICAL", 5),
            ("S007", "Toronto Queen St", "PHYSICAL", 9),
            ("S900", "Web Store", "ONLINE", 0),
        ]
        for store_id, name, store_type, city_idx in stores:
            city, state, _ = CITIES[city_idx]
            row = {
                "store_id": store_id, "store_name": name, "store_type": store_type,
                "city": city, "state": state, "region": REGION_BY_STATE[state],
                "opened_date": "2020-03-01", "created_at": _ts(epoch), "updated_at": _ts(epoch),
            }
            self._emit("stores", row)
        self.store_ids = [s[0] for s in stores]
        self.physical_store_ids = [s[0] for s in stores if s[2] == "PHYSICAL"]

    def _make_products(self) -> None:
        epoch = datetime(2025, 12, 31, 0, 0, 0)
        seq = 0
        for category, items in CATEGORIES.items():
            for item in items:
                for brand in self.rng.sample(BRANDS, 3):
                    seq += 1
                    price = round(self.rng.uniform(9, 420), 2)
                    row = {
                        "product_id": f"P{seq:04d}", "product_name": f"{brand} {item}",
                        "category": category, "brand": brand, "list_price": price,
                        "created_at": _ts(epoch), "updated_at": _ts(epoch),
                    }
                    if self.cfg.dirty and seq == 7:
                        row["category"] = None  # missing category -> 'Uncategorized'
                    self.state.products[row["product_id"]] = row
                    self._emit("products", row)

    def _new_customer(self, created: datetime, visible_at: datetime) -> dict[str, Any]:
        self._customer_seq += 1
        first, last = self.fake.first_name(), self.fake.last_name()
        city, state, country = self.rng.choice(CITIES)
        email = f"{first}.{last}{self._customer_seq}@example.com".lower()
        row = {
            "customer_id": f"C{self._customer_seq:05d}", "first_name": first,
            "last_name": last, "email": self._dirty_email(email), "city": city,
            "state": state, "country": self._dirty_country(country),
            "loyalty_tier": "BRONZE", "created_at": _ts(created), "updated_at": _ts(visible_at),
            "_visible_at": visible_at,
        }
        self.state.customers[row["customer_id"]] = row
        self._emit("customers", {k: v for k, v in row.items() if not k.startswith("_")})
        return row

    def _change_customer(self, cust: dict[str, Any], when: datetime) -> None:
        """Create a new version of a customer: move city, change tier or fix email."""
        roll = self.rng.random()
        if roll < 0.45:  # moved -> SCD2
            city, state, country = self.rng.choice(
                [c for c in CITIES if c[0] != cust["city"]]
            )
            cust.update(city=city, state=state, country=self._dirty_country(country))
        elif roll < 0.85:  # tier change -> SCD2
            idx = TIERS.index(cust["loyalty_tier"])
            cust["loyalty_tier"] = TIERS[min(idx + 1, len(TIERS) - 1)] if idx < 2 else "SILVER"
        else:  # email correction -> SCD1 attribute
            cust["email"] = f"{cust['first_name']}.{cust['last_name']}.new@example.com".lower()
        cust["updated_at"] = _ts(when)
        cust["_visible_at"] = when
        self._emit("customers", {k: v for k, v in cust.items() if not k.startswith("_")})

    # ------------------------------------------------------------------ facts
    def _make_order(self, day: date, order_ts: datetime, customer_id: str | None) -> None:
        cfg, rng = self.cfg, self.rng
        self._order_seq += 1
        order_id = f"O{self._order_seq:07d}"
        store_id = rng.choice(self.store_ids)
        synced = order_ts + timedelta(minutes=rng.randint(1, 10))
        if store_id in self.physical_store_ids and rng.random() < cfg.late_order_rate:
            # Offline POS terminal: the order reaches the OLTP the next morning.
            next_day = datetime.combine(day + timedelta(days=1), time())
            synced = next_day + timedelta(minutes=rng.randint(60, 360))
        header = {
            "order_id": order_id, "customer_id": customer_id, "store_id": store_id,
            "order_ts": _ts(order_ts), "order_status": "COMPLETED",
            "payment_method": rng.choice(PAYMENT_METHODS), "created_at": _ts(order_ts),
            "updated_at": _ts(synced),
        }
        self._emit("orders", header)

        n_lines = rng.choices([1, 2, 3, 4], weights=[45, 30, 15, 10])[0]
        product_ids = rng.sample(sorted(self.state.products), n_lines)
        for line_no, product_id in enumerate(product_ids, start=1):
            product = self.state.products[product_id]
            qty = rng.choices([1, 2, 3], weights=[75, 20, 5])[0]
            price = float(product["list_price"])
            discount_pct = rng.choices([0, 0.1, 0.2], weights=[80, 15, 5])[0]
            line = {
                "order_id": order_id, "line_number": line_no, "product_id": product_id,
                "quantity": qty, "unit_price": price,
                "discount_amount": round(qty * price * discount_pct, 2),
                "created_at": _ts(order_ts), "updated_at": _ts(synced),
            }
            if cfg.dirty:
                roll = rng.random()
                if roll < 0.005:
                    line["quantity"] = -qty  # bad value -> rejected
                elif roll < 0.008:
                    line["product_id"] = None  # missing FK -> rejected
            self._emit("order_items", line)
            if cfg.dirty and rng.random() < 0.01:
                self._emit("order_items", line)  # exact duplicate -> deduped

        if rng.random() < cfg.return_rate:
            returned_at = synced + timedelta(days=rng.randint(2, 4), hours=rng.randint(0, 5))
            self._emit("orders", {**header, "order_status": "RETURNED",
                                  "updated_at": _ts(returned_at)})

    # -------------------------------------------------------------------- run
    def generate(self) -> dict[str, int]:
        cfg, rng = self.cfg, self.rng
        self._make_stores()
        self._make_products()

        for _ in range(cfg.initial_customers):
            created = datetime(2025, 1, 1) + timedelta(minutes=rng.randint(0, 364 * 24 * 60))
            cust = self._new_customer(created, created)
            cust["loyalty_tier"] = rng.choice(TIERS)
            # rewrite the just-emitted row with the randomised tier
            self.state.rows["customers"][-1]["loyalty_tier"] = cust["loyalty_tier"]

        for offset in range(cfg.days):
            day = cfg.start_date + timedelta(days=offset)
            day_start = datetime.combine(day, time())

            # 1) product price changes early in the day (SCD1)
            for product_id in rng.sample(sorted(self.state.products), 2):
                product = self.state.products[product_id]
                factor = rng.choice([0.9, 1.05, 1.1])
                product["list_price"] = round(float(product["list_price"]) * factor, 2)
                product["updated_at"] = _ts(day_start + timedelta(minutes=30))
                self._emit("products", product)

            # 2) one store gets renamed mid-simulation (SCD1)
            if offset == cfg.days // 2:
                store = dict(self.state.rows["stores"][2])
                store.update(store_name="SF Mission District",
                             updated_at=_ts(day_start + timedelta(minutes=5)))
                self._emit("stores", store)

            # 3) attribute changes for existing, already-visible customers (SCD2/SCD1)
            visible = [c for c in self.state.customers.values()
                       if c["_visible_at"] < day_start]
            for cust in rng.sample(visible, min(cfg.customer_change_per_day, len(visible))):
                self._change_customer(cust, _at(day, rng, 6, 20))

            # 4) brand-new customers; some arrive late from the CRM sync
            todays_new: list[dict[str, Any]] = []
            for _ in range(cfg.new_customers_per_day):
                created = _at(day, rng, 7, 18)
                visible_at = created
                if rng.random() < cfg.late_customer_rate:
                    visible_at = created + timedelta(days=1, hours=rng.randint(1, 6))
                todays_new.append(self._new_customer(created, visible_at))

            # 5) orders: each new customer orders right away, plus regular traffic
            for cust in todays_new:
                order_ts = datetime.strptime(cust["created_at"], "%Y-%m-%d %H:%M:%S")
                order_ts += timedelta(minutes=rng.randint(5, 90))
                self._make_order(day, order_ts, cust["customer_id"])
            existing_ids = sorted(c["customer_id"] for c in self.state.customers.values()
                                  if c["created_at"] < _ts(day_start))
            for _ in range(cfg.orders_per_day - len(todays_new)):
                customer_id = None if rng.random() < 0.05 else rng.choice(existing_ids)
                self._make_order(day, _at(day, rng), customer_id)

        return self._write()

    def _write(self) -> dict[str, int]:
        out = Path(self.cfg.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        counts: dict[str, int] = {}
        for table, columns in FIELDS.items():
            rows = sorted(
                self.state.rows[table],
                key=lambda r, cols=columns: (str(r["updated_at"]), str(r[cols[0]]),
                                             str(r.get("line_number", ""))),
            )
            with (out / f"{table}.csv").open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                for row in rows:
                    writer.writerow({k: ("" if row.get(k) is None else row.get(k))
                                     for k in columns})
            counts[table] = len(rows)
        return counts


def generate(config: GeneratorConfig) -> dict[str, int]:
    """Convenience wrapper used by the CLI, scripts and tests."""
    return RetailDataGenerator(config).generate()
