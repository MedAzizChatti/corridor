"""Arrival times, the schedule and the on-time numbers."""

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from geoalchemy2 import WKTElement
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.registry import ToolContext, ToolResult
from app.agent.service import REGISTRY
from app.models import (
    Artifact,
    Company,
    Hazard,
    PastDelivery,
    Run,
    Shipment,
    SimState,
    Thread,
    Warehouse,
)
from app.sim.eta import Stretch, arrival
from app.sim.leader import step
from app.world.builder import build_world
from app.world.routing import FakeRouter
from tests.factories import DISPATCHER, long_trips, make_company

NOW = datetime(2026, 10, 29, 15, tzinfo=UTC)
HOUR = timedelta(hours=1)

# --- 1. The rule alone


def test_arrival_without_a_storm() -> None:
    assert arrival(NOW, 0, 6000, 10) == NOW + timedelta(minutes=10)
    assert arrival(NOW, 5900, 6000, 10) == NOW + timedelta(minutes=1)  # a whole tick
    assert arrival(NOW, 6000, 6000, 10) == NOW


def test_slower_inside_the_storm_until_it_ends() -> None:
    always = Stretch(0, 6000, NOW + 9 * HOUR)
    assert arrival(NOW, 0, 6000, 10, [always]) == NOW + timedelta(minutes=15)  # 14.3
    passed = Stretch(0, 1000, NOW + 9 * HOUR)
    assert arrival(NOW, 3000, 6000, 10, [passed]) == NOW + timedelta(minutes=5)
    # 9 slow minutes (420 m each), and full speed from the minute when the storm ends.
    short = Stretch(0, 6000, NOW + timedelta(minutes=10))
    assert arrival(NOW, 0, 6000, 10, [short]) == NOW + timedelta(minutes=13)


def test_a_truck_that_has_not_left_starts_later() -> None:
    departs = NOW + timedelta(minutes=29, seconds=30)
    assert arrival(NOW, 0, 600, 10, departs_at=departs) == NOW + timedelta(minutes=31)


# --- 2. Against the simulator


@pytest.fixture
async def ctx(db_session: AsyncSession) -> AsyncIterator[ToolContext]:
    """Long trips, 20 minutes after the start, with a storm across the middle."""
    company = await build_world(db_session, long_trips(), FakeRouter())
    db_session.add(
        Hazard(
            company_id=company.id,
            code="STORM",
            name="Wind",
            kind="wind",
            threshold=24,
            peak=30,
            issued_at=datetime(2026, 10, 29, 12, tzinfo=UTC),
            ends_at=datetime(2026, 10, 29, 14, tzinfo=UTC),
            geom=WKTElement(
                "MULTIPOLYGON(((-75.4 39, -74.6 39, -74.6 43, -75.4 43, -75.4 39)))", srid=4326
            ),
        )
    )
    for _ in range(20):
        await step(db_session, "test-world")
    yield await context(db_session, company)


async def context(session: AsyncSession, company: Company) -> ToolContext:
    state = await session.get_one(SimState, company.id, populate_existing=True)
    thread = Thread(company_id=company.id)
    session.add(thread)
    await session.flush()
    run = Run(thread_id=thread.id, user_message="?", sim_time=state.sim_time)
    session.add(run)
    await session.flush()
    return ToolContext(session, company.id, run.id, state.sim_time, FakeRouter(), DISPATCHER)


async def call(ctx: ToolContext, name: str, **arguments: object) -> ToolResult:
    return await REGISTRY.call(name, json.dumps(arguments), ctx)


async def saved(ctx: ToolContext) -> dict:
    data = await ctx.session.scalar(
        select(Artifact.data)
        .where(Artifact.run_id == ctx.run_id)
        .order_by(Artifact.id.desc())
        .limit(1)
    )
    assert data is not None
    return data


async def test_the_prediction_is_what_really_happens(ctx: ToolContext) -> None:
    await call(ctx, "get_schedule")
    predicted = {
        row["code"]: datetime.fromisoformat(row["expected_arrival"])
        for row in (await saved(ctx))["rows"]
    }
    assert sum(row["late"] for row in (await saved(ctx))["rows"]) >= 2  # the storm matters

    for _ in range(300):
        await step(ctx.session, "test-world")
    real = await ctx.session.execute(
        select(Shipment.code, Shipment.delivered_at).where(Shipment.company_id == ctx.company_id)
    )
    for code, delivered_at in real:
        assert delivered_at is not None
        assert abs(delivered_at - predicted[code]) <= timedelta(minutes=2), code


# --- 3. The schedule


async def test_the_schedule_after_delivery_shows_the_real_time(ctx: ToolContext) -> None:
    for _ in range(300):
        await step(ctx.session, "test-world")
    later = replace(ctx, sim_time=ctx.sim_time + 5 * HOUR)
    result = await call(later, "get_schedule")
    assert "3 deliveries today" in result.content
    rows = (await saved(later))["rows"]
    assert {row["status"] for row in rows} == {"delivered"}
    for row in rows:
        gap = datetime.fromisoformat(row["expected_arrival"]) - datetime.fromisoformat(
            row["planned_arrival"]
        )
        assert row["delay_min"] == round(gap.total_seconds() / 60)
        assert row["late"] == (gap > timedelta(minutes=15))


async def test_another_company_has_its_own_schedule(ctx: ToolContext) -> None:
    other = await make_company(ctx.session, "other-co")
    theirs = replace(ctx, company_id=other.id)
    assert "0 deliveries today" in (await call(theirs, "get_schedule")).content


# --- 4. Metrics


@pytest.fixture
async def history(ctx: ToolContext) -> ToolContext:
    """Known numbers instead of the generated history. A: 2 of 3 on time. B: 0 of 1."""
    await ctx.session.execute(delete(PastDelivery).where(PastDelivery.company_id == ctx.company_id))
    ids = dict(
        (
            await ctx.session.execute(
                select(Warehouse.code, Warehouse.id).where(Warehouse.company_id == ctx.company_id)
            )
        )
        .tuples()
        .all()
    )
    yesterday = datetime(2026, 10, 28, 12, tzinfo=UTC)
    for code, planned, minutes in (
        ("A", yesterday, -5),
        ("A", yesterday, 15),  # exactly the limit: still on time
        ("A", yesterday - timedelta(days=1), 16),
        ("B", datetime(2026, 10, 28, 3, tzinfo=UTC), 60),  # 23:00 on the 27th in New York
        ("C", ctx.sim_time - timedelta(days=8), 0),  # too old
    ):
        ctx.session.add(
            PastDelivery(
                company_id=ctx.company_id,
                warehouse_id=ids[code],
                planned_arrival_at=planned,
                delivered_at=planned + timedelta(minutes=minutes),
            )
        )
    await ctx.session.flush()
    return ctx


async def test_on_time_rate_by_warehouse(history: ToolContext) -> None:
    result = await call(history, "query_metrics", metric="on_time_rate", group_by="warehouse")
    assert "A 67% of 3; B 0% of 1" in result.content
    data = await saved(history)
    assert (data["metric"], data["group_by"]) == ("on_time_rate", "warehouse")
    assert data["rows"] == [
        {"code": "A", "value": 0.67, "deliveries": 3},
        {"code": "B", "value": 0.0, "deliveries": 1},
    ]


async def test_days_are_local_days_in_order(history: ToolContext) -> None:
    await call(history, "query_metrics", metric="deliveries", group_by="day")
    rows = (await saved(history))["rows"]
    # B was delivered at 04:00 UTC on the 28th: midnight in New York, so already the 28th.
    assert [(row["code"], row["value"]) for row in rows] == [("2026-10-27", 1), ("2026-10-28", 3)]


async def test_todays_deliveries_count_for_the_warehouse_that_received_them(
    history: ToolContext,
) -> None:
    await history.session.execute(
        delete(PastDelivery).where(PastDelivery.company_id == history.company_id)
    )
    at = history.sim_time - timedelta(minutes=1)
    diverted_to = select(Warehouse.id).where(
        Warehouse.company_id == history.company_id, Warehouse.code == "C"
    )
    await history.session.execute(
        update(Shipment)
        .where(Shipment.company_id == history.company_id, Shipment.code == "S001")
        .values(
            status="delivered",
            delivered_at=at,
            planned_arrival_at=at - HOUR,
            diverted_to_id=diverted_to.scalar_subquery(),
        )
    )
    result = await call(history, "query_metrics", metric="average_delay", group_by="warehouse")
    assert "C 60 min of 1." in result.content


@pytest.mark.parametrize(
    "bad",
    [{"metric": "profit", "group_by": "day"}, {"metric": "deliveries", "group_by": "1; DROP"}],
)
async def test_only_known_questions(ctx: ToolContext, bad: dict) -> None:
    assert (await call(ctx, "query_metrics", **bad)).is_error


async def test_history_covers_the_days_before_and_is_repeatable(db_session: AsyncSession) -> None:
    async def build() -> list[tuple]:
        company = await build_world(db_session, long_trips(), FakeRouter())
        query = (
            select(Warehouse.code, PastDelivery.planned_arrival_at, PastDelivery.delivered_at)
            .join(Warehouse, Warehouse.id == PastDelivery.warehouse_id)
            .where(PastDelivery.company_id == company.id)
            .order_by(PastDelivery.id)
        )
        return [tuple(row) for row in await db_session.execute(query)]

    first = await build()
    assert first == await build()
    days = {planned.date() for _, planned, _ in first}
    assert days == {date(2026, 10, day) for day in range(23, 29)}
