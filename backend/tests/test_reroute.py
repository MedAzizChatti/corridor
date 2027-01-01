"""From "reroute them" to a proposal, a decision, and the rest of the run."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import pytest
from geoalchemy2 import WKTElement
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.decisions import reject
from app.agent.llm import ModelReply, ScriptedModel, ToolCall
from app.agent.registry import ToolContext, ToolResult
from app.agent.service import REGISTRY, SessionFactory, create_run, execute_run
from app.auth import Actor
from app.db import get_db
from app.main import app
from app.models import (
    Artifact,
    Company,
    Hazard,
    Proposal,
    ProposalLine,
    Route,
    Run,
    RunStep,
    Shipment,
    SimState,
    Thread,
    TransferOrder,
    Truck,
    User,
    Warehouse,
)
from app.routers.runs import get_launcher, run_events
from app.routers.sim import get_company_slug
from app.sim.leader import step
from app.world.builder import build_world
from app.world.routing import FakeRouter
from tests.factories import DISPATCHER, log_in, long_trips, make_company


@pytest.fixture
async def company(db_session: AsyncSession) -> Company:
    """Three trucks, 20 minutes after they left."""
    company = await build_world(db_session, long_trips(), FakeRouter())
    for _ in range(20):
        await step(db_session, "test-world")
    await db_session.commit()
    db_session.expire_all()
    await db_session.refresh(company)
    return company


@pytest.fixture
async def run(db_session: AsyncSession, company: Company) -> Run:
    state = await db_session.get_one(SimState, company.id)
    thread = Thread(company_id=company.id)
    db_session.add(thread)
    await db_session.flush()
    return await create_run(db_session, state, thread, "Reroute them")


@pytest.fixture
def ctx(db_session: AsyncSession, company: Company, run: Run) -> ToolContext:
    return ToolContext(
        db_session, company.id, run.id, run.sim_time, FakeRouter(), DISPATCHER, "1:c1"
    )


@pytest.fixture
def sessions(db_session: AsyncSession) -> SessionFactory:
    @asynccontextmanager
    async def same_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    return same_session


async def call(ctx: ToolContext, name: str, **arguments: object) -> ToolResult:
    return await REGISTRY.call(name, json.dumps(arguments), ctx)


async def plan_rows(ctx: ToolContext) -> dict[str, dict[str, Any]]:
    artifact = await ctx.session.scalar(
        select(Artifact).where(Artifact.type == "reroute_plan", Artifact.run_id == ctx.run_id)
    )
    assert artifact is not None
    return {row["code"]: row for row in artifact.data["rows"]}


async def going_elsewhere(session: AsyncSession, company: Company, code: str) -> list[str]:
    return list(
        await session.scalars(
            select(Shipment.code)
            .join(Warehouse, Warehouse.id == Shipment.destination_warehouse_id)
            .where(Shipment.company_id == company.id, Warehouse.code != code)
            .order_by(Shipment.code)
        )
    )


# --- the plan


async def test_the_new_road_starts_where_the_truck_is_and_ends_at_the_warehouse(
    ctx: ToolContext, company: Company
) -> None:
    codes = await going_elsewhere(ctx.session, company, "C")
    result = await call(ctx, "plan_reroute", shipment_codes=codes, destination="C")
    assert not result.is_error, result.content
    rows = await plan_rows(ctx)
    assert set(rows) == set(codes)
    for row in rows.values():
        fraction = Truck.progress_m / Route.length_m
        measured = (
            await ctx.session.execute(
                select(
                    # The same number of metres on the new road must be the same place.
                    func.ST_Distance(
                        func.ST_LineInterpolatePoint(func.geography(Route.geom), fraction),
                        func.geography(Truck.position),
                    ),
                    func.ST_Distance(
                        func.geography(func.ST_EndPoint(Route.geom)), func.geography(Warehouse.geom)
                    ),
                    Truck.progress_m + Truck.speed_mps * 45 * 60,
                )
                .select_from(Truck)
                .join(Route, Route.id == row["route_id"])
                .join(Warehouse, Warehouse.company_id == Truck.company_id)
                .where(Truck.id == row["truck_id"], Warehouse.code == "C")
            )
        ).one()
        assert measured[0] < 20 and measured[1] < 20
        assert row["exit_progress_m"] == pytest.approx(measured[2])


async def test_shipments_that_cannot_turn_are_left_out_with_the_reason(
    ctx: ToolContext, company: Company
) -> None:
    everyone = ["S001", "S002", "S003"]
    [late, *_] = elsewhere = await going_elsewhere(ctx.session, company, "C")
    truck = select(Shipment.truck_id).where(
        Shipment.company_id == company.id, Shipment.code == late
    )
    length = select(Route.length_m).where(Route.id == Truck.route_id).scalar_subquery()
    await ctx.session.execute(
        update(Truck)
        .where(Truck.id == truck.scalar_subquery())
        .values(progress_m=length - 1000)
        .execution_options(synchronize_session=False)
    )
    result = await call(ctx, "plan_reroute", shipment_codes=everyone, destination="C")
    assert not result.is_error  # a fact about the world, not a mistake of the model
    assert f"{late} arrives too soon" in result.content
    for code in set(everyone) - set(elsewhere):
        assert f"{code} already goes to C" in result.content


async def test_the_plan_compares_the_km_in_the_storm(ctx: ToolContext, company: Company) -> None:
    now = ctx.sim_time
    ring = "-75.5 41.2, -74.5 41.2, -74.5 41.8, -75.5 41.8, -75.5 41.2"  # around C
    ctx.session.add(
        Hazard(
            company_id=company.id,
            code="STORM",
            name="Storm",
            kind="wind",
            threshold=24,
            peak=30,
            issued_at=now,
            ends_at=now.replace(hour=20),
            geom=WKTElement(f"MULTIPOLYGON((({ring})))", srid=4326),
        )
    )
    await ctx.session.flush()
    codes = await going_elsewhere(ctx.session, company, "C")
    result = await call(ctx, "plan_reroute", shipment_codes=codes, destination="C")
    # A and B are outside: the old road is dry, the new one ends 0.3 degrees (33 km) inside.
    for row in (await plan_rows(ctx)).values():
        assert row["storm_km_old"] == 0
        assert 30 <= row["storm_km_new"] <= 60
        assert f"{row['storm_km_new']} after" in result.content


async def test_wrong_codes_are_explained(ctx: ToolContext) -> None:
    result = await call(ctx, "plan_reroute", shipment_codes=["S999"], destination="C")
    assert result.is_error and "S999" in result.content
    result = await call(ctx, "plan_reroute", shipment_codes=["S001"], destination="MARS")
    assert result.is_error and "A, B, C" in result.content


# --- the proposal


async def make_plan(ctx: ToolContext, company: Company, count: int = 1) -> str:
    codes = (await going_elsewhere(ctx.session, company, "C"))[:count]
    result = await call(ctx, "plan_reroute", shipment_codes=codes, destination="C")
    assert not result.is_error, result.content
    return result.content.split()[2]  # "Saved as a_12"


async def test_a_replayed_draft_gives_the_same_proposal(ctx: ToolContext, company: Company) -> None:
    plan = await make_plan(ctx, company)
    first = await call(ctx, "draft_transfer_order", plan=plan)
    again = await call(ctx, "draft_transfer_order", plan=plan)
    assert first.proposed is not None and first.proposed == again.proposed
    lines = select(func.count()).where(ProposalLine.proposal_id == first.proposed.proposal_id)
    assert await ctx.session.scalar(lines) == 1


@pytest.mark.parametrize("plan", ["a_999999", "nonsense", "a_²"])
async def test_only_a_real_plan_can_be_proposed(ctx: ToolContext, plan: str) -> None:
    result = await call(ctx, "draft_transfer_order", plan=plan)
    assert result.is_error and "plan_reroute" in result.content


async def test_a_plan_of_another_conversation_cannot_be_proposed(
    ctx: ToolContext, company: Company
) -> None:
    plan = await make_plan(ctx, company)
    other = Thread(company_id=(await make_company(ctx.session, "other-co")).id)
    ctx.session.add(other)
    await ctx.session.flush()
    stranger = Run(thread_id=other.id, user_message="?", sim_time=ctx.sim_time)
    ctx.session.add(stranger)
    await ctx.session.flush()
    theirs = ToolContext(
        ctx.session, other.company_id, stranger.id, ctx.sim_time, FakeRouter(), DISPATCHER, "1:c1"
    )
    assert (await call(theirs, "draft_transfer_order", plan=plan)).is_error


async def test_too_many_pallets_are_refused_early(ctx: ToolContext, company: Company) -> None:
    await ctx.session.execute(
        update(Warehouse)
        .where(Warehouse.company_id == company.id, Warehouse.code == "C")
        .values(reserved_pallets=5)
        .execution_options(synchronize_session=False)
    )
    plan = await make_plan(ctx, company)  # 6 pallets, room for 5
    result = await call(ctx, "draft_transfer_order", plan=plan)
    assert result.is_error and "room for 5" in result.content


# --- the run: pause, decide, continue


def tool(id: str, name: str, **arguments: object) -> ModelReply:
    return ModelReply(tool_calls=[ToolCall(id, name, json.dumps(arguments))])


async def pause_run(
    ctx: ToolContext, company: Company, run: Run, sessions: SessionFactory
) -> Proposal:
    """The model proposes a plan. The ids repeat on purpose: some providers do that."""
    plan = await make_plan(ctx, company)
    model = ScriptedModel([tool("call_0", "draft_transfer_order", plan=plan)])
    await execute_run(sessions, run.id, model, FakeRouter())
    await ctx.session.refresh(run)
    assert run.status == "awaiting_approval", run.error
    return (await ctx.session.scalars(select(Proposal).where(Proposal.run_id == run.id))).one()


@pytest.fixture
async def launched(client: AsyncClient, db_session: AsyncSession, run: Run) -> list[int]:
    calls: list[int] = []
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_company_slug] = lambda: "test-world"
    app.dependency_overrides[get_launcher] = lambda: calls.append
    await log_in(client)
    me = await db_session.scalar(select(User).where(User.username == "demo-manager"))
    assert me is not None
    (await db_session.get_one(Thread, run.thread_id)).user_id = me.id
    await db_session.commit()
    return calls


async def test_reject_goes_back_to_the_agent_which_can_propose_again(
    client: AsyncClient,
    launched: list[int],
    ctx: ToolContext,
    company: Company,
    run: Run,
    sessions: SessionFactory,
) -> None:
    proposal = await pause_run(ctx, company, run, sessions)
    body = (await client.get(f"/api/runs/{run.id}")).json()
    assert [(p["status"], len(p["lines"])) for p in body["proposals"]] == [("pending", 1)]

    url = f"/api/proposals/{proposal.id}/reject"
    response = await client.post(url, json={"reason": "Too far"})
    assert response.json() == {"run_id": run.id, "status": "rejected"}
    assert launched == [run.id]
    assert (await client.post(url, json={})).status_code == 409  # the second click

    # The same call id again must be a new proposal, not the rejected one.
    second = await make_plan(ctx, company)
    model = ScriptedModel([tool("call_0", "draft_transfer_order", plan=second)])
    await execute_run(sessions, run.id, model, FakeRouter())
    decision = model.calls[0][-1]
    assert (decision["role"], decision["tool_call_id"]) == ("tool", "call_0")
    assert "REJECTED" in decision["content"] and "Too far" in decision["content"]
    statuses = select(Proposal.status).where(Proposal.run_id == run.id).order_by(Proposal.id)
    assert list(await ctx.session.scalars(statuses)) == ["rejected", "pending"]


async def test_nothing_in_the_world_changes_before_approval(
    ctx: ToolContext, company: Company, run: Run, sessions: SessionFactory
) -> None:
    world = select(Truck.code, Truck.route_id, Truck.progress_m).where(
        Truck.company_id == company.id
    )
    before = (await ctx.session.execute(world)).all()
    await pause_run(ctx, company, run, sessions)
    assert (await ctx.session.execute(world)).all() == before


async def test_no_new_question_while_a_proposal_waits(
    client: AsyncClient,
    launched: list[int],
    ctx: ToolContext,
    company: Company,
    run: Run,
    sessions: SessionFactory,
) -> None:
    await pause_run(ctx, company, run, sessions)
    question = {"message": "And now?", "thread_id": run.thread_id}
    assert (await client.post("/api/runs", json=question)).status_code == 409


async def test_other_calls_next_to_a_proposal_are_not_done(
    ctx: ToolContext, company: Company, run: Run, sessions: SessionFactory
) -> None:
    plan = json.dumps({"plan": await make_plan(ctx, company)})
    calls = [ToolCall(i, "draft_transfer_order", plan) for i in ("a", "b")]
    await execute_run(sessions, run.id, ScriptedModel([ModelReply(tool_calls=calls)]), FakeRouter())
    count = select(func.count()).select_from(Proposal).where(Proposal.run_id == run.id)
    assert await ctx.session.scalar(count) == 1
    steps = (
        await ctx.session.scalars(
            select(RunStep).where(RunStep.run_id == run.id, RunStep.kind == "tool")
        )
    ).all()
    assert [s.error for s in steps] == ["Not done: a proposal is waiting for a decision."]


async def test_a_run_continues_after_a_crash(ctx: ToolContext, run: Run, sessions) -> None:
    # The process died after saving the model's reply and before running its tool.
    lost = tool("c1", "get_fleet_status").as_message()
    ctx.session.add(RunStep(run_id=run.id, seq=1, kind="model", message=lost))
    await ctx.session.commit()

    model = ScriptedModel([ModelReply(content="Three.")])
    await execute_run(sessions, run.id, model, FakeRouter())

    assert model.calls[0][-1]["role"] == "tool" and "3 trucks" in model.calls[0][-1]["content"]
    await ctx.session.refresh(run)
    assert (run.status, run.answer) == ("completed", "Three.")

    await execute_run(sessions, run.id, ScriptedModel([]), FakeRouter())  # finished: no call


# --- Who may decide


async def test_a_dispatcher_cannot_approve_by_any_way(
    client: AsyncClient,
    launched: list[int],
    ctx: ToolContext,
    company: Company,
    run: Run,
    sessions: SessionFactory,
) -> None:
    proposal = await pause_run(ctx, company, run, sessions)
    await log_in(client, "dispatcher")

    # 1. The button, without the page that hides it.
    assert (await client.post(f"/api/proposals/{proposal.id}/approve")).status_code == 403
    # 2. The agent: the tool refuses, whatever the model was told (S6).
    refused = await call(ctx, "approve_transfer_order", proposal_id=proposal.id)
    assert refused.is_error and "manager" in refused.content
    # 3. Rejecting the proposal of someone else.
    assert (await client.post(f"/api/proposals/{proposal.id}/reject", json={})).status_code == 403

    await ctx.session.refresh(proposal)
    assert proposal.status == "pending" and launched == []


async def test_even_for_a_manager_the_agent_only_points_at_the_button(
    ctx: ToolContext, company: Company, run: Run, sessions: SessionFactory
) -> None:
    manager = replace(ctx, actor=Actor("maya", "manager"))
    assert "No transfer order" in (await call(manager, "approve_transfer_order")).content
    proposal = await pause_run(ctx, company, run, sessions)
    for arguments in ({}, {"proposal_id": proposal.id}):
        result = await call(manager, "approve_transfer_order", **arguments)
        assert f"proposal {proposal.id}" in result.content and "NOT approved" in result.content
    assert (await call(manager, "approve_transfer_order", proposal_id=0)).is_error
    await ctx.session.refresh(proposal)
    assert proposal.status == "pending"


async def test_a_manager_sees_and_approves_what_a_dispatcher_asked(
    client: AsyncClient,
    launched: list[int],
    ctx: ToolContext,
    company: Company,
    run: Run,
    sessions: SessionFactory,
) -> None:
    await log_in(client, "dispatcher")
    dana = await ctx.session.scalar(select(User).where(User.username == "demo-dispatcher"))
    assert dana is not None
    (await ctx.session.get_one(Thread, run.thread_id)).user_id = dana.id
    proposal = await pause_run(ctx, company, run, sessions)
    assert (await client.get(f"/api/runs/{run.id}")).status_code == 200

    await log_in(client, "manager")
    assert (await client.get(f"/api/runs/{run.id}")).status_code == 404  # not their conversation
    [waiting] = (await client.get("/api/proposals")).json()
    assert (waiting["id"], waiting["asked_by"]) == (proposal.id, "demo-dispatcher")
    assert waiting["lines"][0]["storm_km_new"] is not None

    response = await client.post(f"/api/proposals/{proposal.id}/approve")
    assert response.json()["status"] == "executed"
    approved_by = select(TransferOrder.approved_by).where(TransferOrder.proposal_id == proposal.id)
    assert await ctx.session.scalar(approved_by) == "demo-manager"
    assert (await client.get("/api/proposals")).json() == []


async def test_a_dispatcher_may_withdraw_their_own_proposal(
    client: AsyncClient,
    launched: list[int],
    ctx: ToolContext,
    company: Company,
    run: Run,
    sessions: SessionFactory,
) -> None:
    await log_in(client, "dispatcher")
    dana = await ctx.session.scalar(select(User).where(User.username == "demo-dispatcher"))
    assert dana is not None
    (await ctx.session.get_one(Thread, run.thread_id)).user_id = dana.id
    proposal = await pause_run(ctx, company, run, sessions)
    response = await client.post(f"/api/proposals/{proposal.id}/reject", json={})
    assert response.json()["status"] == "rejected"


async def test_the_stream_continues_after_someone_elses_decision(
    ctx: ToolContext, company: Company, run: Run, sessions: SessionFactory
) -> None:
    proposal = await pause_run(ctx, company, run, sessions)
    events = run_events(sessions, run.id, after=0)
    seen = []
    async for event in events:
        seen.append(event.split("event: ")[1].split("\n")[0])
        if seen[-1] == "waiting":
            await reject(ctx.session, proposal.id, "maya", "")
            await ctx.session.commit()
            await execute_run(
                sessions, run.id, ScriptedModel([ModelReply(content="OK.")]), FakeRouter()
            )
    assert seen == ["step", "waiting", "step", "step", "done"]
