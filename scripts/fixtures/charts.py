"""One small dataset per built-in chart template, and what each template draws from it.

    uv run python scripts/make_fixtures.py charts --out tests/data/charts/fixtures

Each dataset is a CSV named after its template, shaped like data the template
is meant for, with a column or two it has no use for. Beside them, `render/`
holds one JSON file per template: the spec with the columns filled in and the
rows it draws. The UI's render test reads those, since it can't run DuckDB.

Numbers come from `random.Random(seed).random()` and plain arithmetic only, so
the files are the same on every platform and Python version.
"""

import datetime as dt
import json
import random
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import duckdb

DEFAULT_SEED = 15
RENDER_DIR = "render"
SOURCE_CELL = "rows"
"""The cell id the render cases pretend the data comes from."""

Table = tuple[list[str], list[list[str]]]


class Rand:
    """The few draws the generators need, all made from `random()`."""

    def __init__(self, seed: int) -> None:
        self._random = random.Random(seed)

    def u(self) -> float:
        return self._random.random()

    def below(self, n: int) -> int:
        return min(int(self.u() * n), n - 1)

    def between(self, low: int, high: int) -> int:
        return low + self.below(high - low + 1)

    def pick[T](self, items: Sequence[T]) -> T:
        return items[self.below(len(items))]

    def weighted[T](self, items: Sequence[T], weights: Sequence[float]) -> T:
        point = self.u() * sum(weights)
        for item, weight in zip(items, weights, strict=True):
            point -= weight
            if point < 0:
                return item
        return items[-1]

    def chance(self, p: float) -> bool:
        return self.u() < p

    def bell(self) -> float:
        """Roughly normal, mean 0 and standard deviation 1, without any libm call."""
        return sum(self.u() for _ in range(12)) - 6.0


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def stamp(day: dt.date, second_of_day: int) -> str:
    hours, rest = divmod(second_of_day, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{day.isoformat()} {hours:02d}:{minutes:02d}:{seconds:02d}"


START = dt.date(2026, 1, 5)
"""A Monday, so weeks line up."""


def days(count: int, start: dt.date = START) -> list[dt.date]:
    return [start + dt.timedelta(days=n) for n in range(count)]


def anomaly_bands(r: Rand) -> Table:
    rows: list[list[str]] = []
    for n, day in enumerate(days(120)):
        count = r.between(8, 11)
        scale = 1.0
        if n == 64:
            scale = 6.0
        if n == 97:
            count = 44
        for _ in range(count):
            u = r.u()
            cents = int((2000 + 18000 * u * u) * scale)
            rows.append([day.isoformat(), money(cents), r.pick(["card", "transfer", "cash"])])
    return ["txn_date", "txn_amount", "channel"], rows


def round_amounts(r: Rand) -> Table:
    rows: list[list[str]] = []
    for n in range(1400):
        if r.chance(0.16):
            cents = r.weighted([10000, 20000, 30000, 50000, 100000], [5, 3, 2, 3, 1])
        else:
            u = r.u()
            cents = int(500 + 120000 * u * u * u)
            if cents % 10000 == 0:
                cents += 37
        rows.append([str(n + 1), money(cents), r.pick(["EUR", "EUR", "EUR", "GBP"])])
    return ["payment_id", "amount", "currency"], rows


def activity_heatmap(r: Rand) -> Table:
    hour_weights = [1, 1, 1, 1, 1, 2, 4, 7, 9, 9, 8, 8, 9, 8, 7, 7, 8, 10, 12, 13, 12, 9, 5, 2]
    rows: list[list[str]] = []
    for day in days(42):
        weekend = day.weekday() >= 5
        for _ in range(r.between(26, 34)):
            hour = r.weighted(range(24), hour_weights)
            second = hour * 3600 + r.below(3600)
            rows.append([stamp(day, second), r.pick(["ios", "android", "web"])])
        if weekend:
            # The planted pattern: a burst of logins around three in the morning.
            for _ in range(r.between(18, 24)):
                rows.append([stamp(day, 3 * 3600 + r.below(3000)), "web"])
    rows.sort(key=lambda row: row[0])
    return ["login_at", "device"], rows


def account_velocity(r: Rand) -> Table:
    accounts = [f"ACC-{n:04d}" for n in range(1, 41)]
    rows: list[list[str]] = []
    for n, day in enumerate(days(30)):
        for account in accounts:
            for _ in range(r.weighted([0, 1, 2, 3], [5, 3, 1.5, 0.5])):
                rows.append([account, stamp(day, r.below(86400)), money(r.between(500, 40000))])
        if n == 11:
            for _ in range(46):
                rows.append(["ACC-0017", stamp(day, 36000 + r.below(7200)), money(99900)])
        if n == 20:
            for _ in range(27):
                rows.append(["ACC-0031", stamp(day, r.below(86400)), money(r.between(500, 9000))])
    rows.sort(key=lambda row: (row[1], row[0]))
    return ["account_id", "txn_ts", "txn_amount"], rows


def conversion_funnel(r: Rand) -> Table:
    steps = ["visit", "signup", "add_payment", "first_purchase", "repeat_purchase"]
    carry_on = [0.62, 0.55, 0.6, 0.35]
    rows: list[list[str]] = []
    for user in range(1, 501):
        day = START + dt.timedelta(days=r.below(21))
        second = r.below(80000)
        for position, step in enumerate(steps):
            rows.append([str(1000 + user), step, str(position + 1), stamp(day, second)])
            if position == len(carry_on) or not r.chance(carry_on[position]):
                break
            second = min(second + r.between(30, 600), 86399)
    return ["user_id", "step", "step_order", "event_time"], rows


def dau_mau(r: Rand) -> Table:
    players: list[tuple[int, int, float]] = []
    for player in range(1, 151):
        u = r.u()
        players.append((5000 + player, r.below(25), 0.05 + 0.6 * u * u))
    rows: list[list[str]] = []
    for n, day in enumerate(days(60)):
        weekend = 1.25 if day.weekday() >= 5 else 1.0
        for player, joined, keen in players:
            if n >= joined and r.chance(min(keen * weekend, 0.95)):
                rows.append([day.isoformat(), str(player), str(r.between(1, 6))])
    return ["event_date", "player_id", "sessions"], rows


def ab_test(r: Rand) -> Table:
    rows: list[list[str]] = []
    for user in range(1, 2401):
        variant = "treatment" if r.chance(0.5) else "control"
        converted = r.chance(0.145 if variant == "treatment" else 0.11)
        revenue = money(r.between(900, 6900)) if converted else "0.00"
        rows.append([str(20000 + user), variant, "1" if converted else "0", revenue])
    return ["user_id", "variant", "converted", "revenue"], rows


def sources_sinks(r: Rand) -> Table:
    reasons = [
        ("quest_reward", 50, 200, 6.0),
        ("daily_bonus", 25, 25, 5.0),
        ("level_up", 100, 300, 2.0),
        ("shop_purchase", -400, -80, 4.0),
        ("upgrade", -250, -50, 3.0),
        ("entry_fee", -20, -20, 4.0),
    ]
    rows: list[list[str]] = []
    for n, day in enumerate(days(28)):
        # A sale in the last week pulls coins out faster than they come in.
        weights = [w * (2.2 if n >= 21 and low < 0 else 1.0) for _, low, _, w in reasons]
        for _ in range(r.between(48, 60)):
            reason, low, high, _ = r.weighted(reasons, weights)
            rows.append(
                [
                    stamp(day, r.below(86400)),
                    str(7000 + r.below(90)),
                    reason,
                    str(r.between(low, high)),
                ]
            )
    rows.sort(key=lambda row: row[0])
    return ["event_time", "player_id", "reason", "coins_delta"], rows


def waterfall(r: Rand) -> Table:
    items = [
        ("Revenue", 62_500_000),
        ("Cost of sales", -24_000_000),
        ("Salaries", -15_500_000),
        ("Marketing", -6_000_000),
        ("Rent", -2_250_000),
        ("Other income", 1_400_000),
        ("Tax", -3_200_000),
    ]
    rows: list[list[str]] = []
    for half in ("H1", "H2"):
        for position, (item, cents) in enumerate(items):
            wobble = 0.9 + 0.2 * r.u()
            rows.append([str(position + 1), item, half, money(int(cents * wobble))])
    return ["line_no", "line_item", "half", "amount"], rows


def candlestick(r: Rand) -> Table:
    rows: list[list[str]] = []
    close = 14200
    day = START
    while len(rows) < 90:
        if day.weekday() < 5:
            open_ = close + int(r.bell() * 40)
            close = max(open_ + int(r.bell() * 180) + 12, 500)
            high = max(open_, close) + r.between(10, 160)
            low = min(open_, close) - r.between(10, 160)
            rows.append(
                [
                    day.isoformat(),
                    money(open_),
                    money(high),
                    money(low),
                    money(close),
                    str(r.between(80, 400) * 1000),
                ]
            )
        day += dt.timedelta(days=1)
    return ["trade_date", "open", "high", "low", "close", "volume"], rows


def running_balance(r: Rand) -> Table:
    small = ["Groceries", "Coffee", "Transport", "Pharmacy", "Books", "Lunch"]
    rows: list[list[str]] = [[START.isoformat(), "Opening transfer", money(320000)]]
    for day in days(92):
        if day.day == 1:
            rows.append([day.isoformat(), "Rent", money(-95000)])
        if day.day == 25:
            rows.append([day.isoformat(), "Salary", money(240000)])
        for _ in range(r.weighted([0, 1, 2, 3, 4], [1, 3, 3, 2, 1])):
            rows.append([day.isoformat(), r.pick(small), money(-r.between(250, 6500))])
        if r.chance(0.04):
            rows.append([day.isoformat(), "Refund", money(r.between(1500, 9000))])
    return ["booked_at", "description", "amount"], rows


def period_over_period(r: Rand) -> Table:
    season = [0.82, 0.8, 0.9, 0.96, 1.0, 1.05, 0.98, 0.9, 1.04, 1.1, 1.3, 1.45]
    rows: list[list[str]] = []
    day = dt.date(2024, 1, 1)
    while day <= dt.date(2025, 10, 31):
        growth = 1.0 if day.year == 2024 else 1.18
        weekend = 0.7 if day.weekday() >= 5 else 1.0
        cents = int(410_000 * season[day.month - 1] * growth * weekend * (0.85 + 0.3 * r.u()))
        rows.append([day.isoformat(), money(cents)])
        day += dt.timedelta(days=1)
    return ["order_date", "revenue"], rows


def small_multiples(r: Rand) -> Table:
    regions = [
        ("North", 900, 4.0),
        ("South", 700, -1.5),
        ("East", 500, 1.0),
        ("West", 450, 6.0),
        ("Central", 300, 0.0),
        ("Online", 200, 9.0),
        ("Export", 60, 0.2),
    ]
    rows: list[list[str]] = []
    for n, day in enumerate(days(182)):
        for _ in range(5):
            region, base, slope = r.pick(regions)
            cents = int((base + slope * n) * 100 * (0.6 + 0.8 * r.u()))
            rows.append([day.isoformat(), region, money(max(cents, 100))])
    return ["order_date", "region", "sales"], rows


def scatter_trend(r: Rand) -> Table:
    channels = [("search", 0.05, 6.0), ("social", 0.035, 3.0), ("email", 0.06, 10.0)]
    rows: list[list[str]] = []
    for _ in range(420):
        channel, rate, floor = r.weighted(channels, [5, 4, 2])
        spend = r.between(2000, 90000)
        signups = max(int(floor + rate * spend / 100 * 10 + r.bell() * 9), 0)
        rows.append([money(spend), str(signups), channel])
    return ["ad_spend", "signups", "channel"], rows


def stacked_area(r: Rand) -> Table:
    products = [
        ("Notebook", 1400, 5),
        ("Pen set", 900, 4),
        ("Desk lamp", 800, 3),
        ("Backpack", 650, 3),
        ("Planner", 500, 2),
        ("Stickers", 180, 1),
        ("Bookmarks", 120, 1),
        ("Gift card", 90, 1),
    ]
    rows: list[list[str]] = []
    for n, day in enumerate(days(140)):
        for _ in range(7):
            product, base, weight = r.weighted(products, [p[2] for p in products])
            lift = 1.0 + (0.012 * n if weight >= 4 else 0.002 * n)
            cents = int(base * lift * (0.5 + r.u()))
            rows.append([day.isoformat(), product, money(max(cents, 100))])
    return ["day", "product", "revenue"], rows


FIXTURES: dict[str, Callable[[Rand], Table]] = {
    "anomaly_bands": anomaly_bands,
    "round_amounts": round_amounts,
    "activity_heatmap": activity_heatmap,
    "account_velocity": account_velocity,
    "conversion_funnel": conversion_funnel,
    "dau_mau": dau_mau,
    "ab_test": ab_test,
    "sources_sinks": sources_sinks,
    "waterfall": waterfall,
    "candlestick": candlestick,
    "running_balance": running_balance,
    "period_over_period": period_over_period,
    "small_multiples": small_multiples,
    "scatter_trend": scatter_trend,
    "stacked_area": stacked_area,
}
"""Template id to the generator of its dataset."""


def csv_text(name: str, seed: int = DEFAULT_SEED) -> str:
    """One dataset as CSV text. Each dataset has its own stream, so adding one moves no other."""
    header, rows = FIXTURES[name](Rand(seed * 1000 + list(FIXTURES).index(name)))
    return "".join(",".join(row) + "\n" for row in [header, *rows])


def read_csv(path: Path) -> Any:
    """A fixture as an Arrow table, with the types DuckDB reads from the file."""
    con = duckdb.connect(config={"threads": 1})
    try:
        return con.read_csv(str(path)).to_arrow_table()
    finally:
        con.close()


def columns(path: Path) -> list[tuple[str, str]]:
    """A fixture's column names and DuckDB types."""
    return [(f.name, _duck_type(str(f.type))) for f in read_csv(path).schema]


def render_case(template_id: str, path: Path) -> dict[str, Any]:
    """What a template draws from its own fixture: the filled-in spec and its rows."""
    from stelle.data.charts.matching import match
    from stelle.data.charts.notebook import SAMPLE_ROWS, chart_rows, run_prep
    from stelle.data.charts.render import render_prep, render_spec, resolve_options
    from stelle.data.charts.store import builtin_templates
    from stelle.data.models import Column

    template = next(t.template for t in builtin_templates() if t.template.id == template_id)
    table = read_csv(path)
    found = match(template, [Column(name=n, type=t) for n, t in columns(path)])
    if not found.fits:
        raise ValueError(f"{template_id} doesn't fit its own fixture: {found.missing}")
    options = resolve_options(template, {})
    sql = render_prep(template, found.mapping, options, SOURCE_CELL)
    drawn = table if sql is None else run_prep(sql, SOURCE_CELL, table)
    return {
        "template": template_id,
        "name": template.name,
        "group": template.group,
        "mapping": found.mapping,
        "options": options,
        "prep": sql,
        "spec": render_spec(template, found.mapping, options),
        "rows": chart_rows(drawn, SAMPLE_ROWS),
    }


_ARROW_TYPES = {
    "int64": "BIGINT",
    "int32": "INTEGER",
    "double": "DOUBLE",
    "float": "FLOAT",
    "string": "VARCHAR",
    "large_string": "VARCHAR",
    "bool": "BOOLEAN",
    "date32[day]": "DATE",
}


def _duck_type(arrow: str) -> str:
    if arrow.startswith("timestamp"):
        return "TIMESTAMP"
    if arrow.startswith("decimal"):
        return "DECIMAL"
    return _ARROW_TYPES[arrow]


def case_text(case: dict[str, Any]) -> str:
    return json.dumps(case, indent=1, ensure_ascii=False) + "\n"


def generate(out: Path, *, seed: int = DEFAULT_SEED) -> list[Path]:
    """Write every dataset and its render case. Returns the files written."""
    out.mkdir(parents=True, exist_ok=True)
    (out / RENDER_DIR).mkdir(exist_ok=True)
    written: list[Path] = []
    for name in FIXTURES:
        path = out / f"{name}.csv"
        path.write_text(csv_text(name, seed), encoding="utf-8", newline="\n")
        written.append(path)
        case = out / RENDER_DIR / f"{name}.json"
        case.write_text(case_text(render_case(name, path)), encoding="utf-8", newline="\n")
        written.append(case)
    return written
