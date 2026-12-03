"""The chart fixtures in the repo are what the fixed-seed script writes."""

import contextlib
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fixtures import charts as chart_fixtures
from make_fixtures import main

from tests.data.charts.conftest import FIXTURES, OWN_MAPPING, TEMPLATES


def test_there_is_a_fixture_and_a_render_case_for_every_template() -> None:
    assert sorted(chart_fixtures.FIXTURES) == sorted(TEMPLATES)
    assert sorted(p.stem for p in FIXTURES.glob("*.csv")) == sorted(TEMPLATES)
    assert sorted(p.stem for p in (FIXTURES / "render").glob("*.json")) == sorted(TEMPLATES)


@dataclass(frozen=True)
class Generated:
    out: Path
    printed: str


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Generated:
    """Everything `make_fixtures.py charts` writes, made once for the tests below."""
    out = tmp_path_factory.mktemp("charts") / "out"
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        assert main(["charts", "--out", str(out)]) == 0
    return Generated(out, printed.getvalue())


@pytest.mark.parametrize("name", sorted(chart_fixtures.FIXTURES))
def test_the_csv_is_what_the_seed_makes(name: str, generated: Generated) -> None:
    on_disk = (FIXTURES / f"{name}.csv").read_bytes()
    assert on_disk == (generated.out / f"{name}.csv").read_bytes(), (
        "Run: uv run python scripts/make_fixtures.py charts --out tests/data/charts/fixtures"
    )
    assert b"\r" not in on_disk
    assert chart_fixtures.csv_text(name, seed=16).encode("utf-8") != on_disk


def close(a: Any, b: Any) -> bool:
    """Equal, with floats compared loosely: sums can differ in the last digit by platform."""
    if isinstance(a, float) or isinstance(b, float):
        if not isinstance(a, int | float) or not isinstance(b, int | float):
            return False
        return a == pytest.approx(b, rel=1e-9, abs=1e-9)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b, strict=True))  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return a == b


@pytest.mark.parametrize("name", sorted(chart_fixtures.FIXTURES))
def test_the_render_case_matches_the_template(name: str, generated: Generated) -> None:
    """The UI's render test draws these files, so they have to follow the templates."""
    on_disk = json.loads((FIXTURES / "render" / f"{name}.json").read_text(encoding="utf-8"))
    fresh = json.loads((generated.out / "render" / f"{name}.json").read_text(encoding="utf-8"))
    assert on_disk["spec"] == fresh["spec"], (
        "Run: uv run python scripts/make_fixtures.py charts --out tests/data/charts/fixtures"
    )
    assert on_disk["prep"] == fresh["prep"]
    assert {k: v for k, v in on_disk["mapping"].items() if v} == OWN_MAPPING[name]
    assert close(on_disk["rows"], fresh["rows"])
    assert on_disk["rows"], "the template draws nothing from its own fixture"


def test_the_fixtures_hold_the_patterns_the_templates_look_for() -> None:
    def rows(name: str) -> list[dict[str, Any]]:
        return json.loads((FIXTURES / "render" / f"{name}.json").read_text(encoding="utf-8"))[
            "rows"
        ]

    outside = [r["period"][:10] for r in rows("anomaly_bands") if r["outside"]]
    assert {"2026-03-10", "2026-04-12"} <= set(outside) and len(outside) <= 4
    velocity = rows("account_velocity")
    assert [r["account"] for r in velocity[:2]] == ["ACC-0017", "ACC-0031"]
    assert velocity[0]["peak"] > 10 * velocity[0]["typical"]
    heat = max(rows("activity_heatmap"), key=lambda r: r["row_count"])
    assert heat["hour"] == 3 and heat["weekday"] in ("Sat", "Sun")
    assert len(rows("activity_heatmap")) == 7 * 24
    funnel = rows("conversion_funnel")
    assert [r["step"] for r in funnel] == [
        "visit",
        "signup",
        "add_payment",
        "first_purchase",
        "repeat_purchase",
    ]
    assert [r["users"] for r in funnel] == sorted((r["users"] for r in funnel), reverse=True)
    control, treatment = rows("ab_test")
    assert treatment["mean"] > control["mean"] and control["lower"] < control["mean"]
    waterfall = rows("waterfall")
    assert waterfall[-1]["label"] == "Total"
    assert waterfall[-1]["end"] == pytest.approx(sum(r["amount"] for r in waterfall[:-1]))
    round_rows = [r for r in rows("round_amounts") if r["kind"] == "Multiple of 100"]
    assert {r["bin_start"] for r in round_rows} >= {100.0, 200.0, 300.0, 500.0, 1000.0}
    assert {r["category"] for r in rows("stacked_area")} >= {"Notebook", "Other"}
    assert len({r["category"] for r in rows("small_multiples")}) == 6
    assert sorted({r["period"] for r in rows("period_over_period")}) == ["2024", "2025"]


def test_the_command_writes_every_file(generated: Generated) -> None:
    written = sorted(p.relative_to(generated.out).as_posix() for p in generated.out.rglob("*.*"))
    assert len(written) == 2 * len(TEMPLATES)
    assert "render/waterfall.json" in written and "waterfall.csv" in written
    assert "waterfall.csv" in generated.printed
