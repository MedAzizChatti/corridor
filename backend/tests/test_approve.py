"""Approval under real concurrency (ADR 0010, 0031). The race lab, on the real tables.

These tests commit: two transactions can only race when they see each other. So each test
builds its own world and deletes it.
"""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agent.approve import approve
from app.agent.decisions import AlreadyDecided
from app.agent.registry import ToolContext
from app.agent.reroute import DraftArgs, PlanArgs, draft_transfer_order, plan_reroute
from app.models import (
    Company,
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
    Warehouse,
)
from app.settings import get_settings
from app.sim.leader import step
from app.world.builder import build_world
from app.world.routing import FakeRouter
from tests.factories import DISPATCHER, long_trips, trip_to_change


@dataclass
class World:
    sessions: async_sessionmaker[AsyncSession]
    company_id: int
    slug: str
    router: FakeRouter

    async def propose(self, shipment: str, destination: str) -> int:
        """What the agent does: plan, draft, and wait."""
        async with self.sessions() as session:
            state = await session.get_one(SimState, self.company_id)
            thread = Thread(company_id=self.company_id)
            session.add(thread)
            await session.flush()
            run = Run(thread_id=thread.id, user_message="?", sim_time=state.sim_time)
            run.status = "awaiting_approval"
            session.add(run)
            await session.flush()
            ctx = ToolContext(
                session, self.company_id, run.id, state.sim_time, self.router, DISPATCHER, "1:c1"
            )
            plan = await plan_reroute(
                ctx, PlanArgs(shipment_codes=[shipment], destination=destination)
            )
            assert plan.startswith("Saved as"), plan
            drafted = await draft_transfer_order(ctx, DraftArgs(plan=plan.split()[2]))
            await session.commit()
            return drafted.proposal_id

    async def click(self, proposal_id: int) -> str:
        """One HTTP request: its own session, one commit."""
        async with self.sessions() as session:
            try:
                await approve(session, proposal_id, "alice")
            except AlreadyDecided:
                return "already decided"
            await session.commit()
            return (await session.get_one(Proposal, proposal_id, populate_existing=True)).status

    async def scalar(self, query):
        async with self.sessions() as session:
            return await session.scalar(query)

    async def change(self, statement) -> None:
        async with self.sessions() as session:
            await session.execute(statement.execution_options(synchronize_session=False))
            await session.commit()

    async def trucks(self) -> list[tuple[int, int | None]]:
        async with self.sessions() as session:
            query = select(Truck.id, Truck.route_id).where(Truck.company_id == self.company_id)
            return [(id_, route) for id_, route in await session.execute(query.order_by(Truck.id))]

    async def reserved(self, code: str) -> int | None:
        return await self.scalar(
            select(Warehouse.reserved_pallets).where(
                Warehouse.company_id == self.company_id, Warehouse.code == code
            )
        )


@pytest.fixture
async def world() -> AsyncIterator[World]:
    engine = create_async_engine(get_settings().database_url, pool_size=20)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    slug = f"race-{uuid4()}"
    router = FakeRouter()
    router.provider = slug  # its roads must not stay in the shared cache
    try:
        async with sessions() as session:
            company = await build_world(session, long_trips(slug), router)
            for _ in range(20):
                await step(session, slug)
            await session.commit()
        yield World(sessions, company.id, slug, router)
    finally:
        async with sessions() as session:
            await session.execute(delete(Company).where(Company.slug == slug))
            await session.execute(delete(Route).where(Route.provider == slug))
            await session.commit()
        await engine.dispose()


async def trips(world: World) -> dict[str, str]:
    """Shipment code -> where it goes."""
    async with world.sessions() as session:
        rows = await session.execute(
            select(Shipment.code, Warehouse.code)
            .join(Warehouse, Warehouse.id == Shipment.destination_warehouse_id)
            .where(Shipment.company_id == world.company_id)
        )
        return {shipment: warehouse for shipment, warehouse in rows}


async def a_trip_to_change(world: World) -> tuple[str, str]:
    async with world.sessions() as session:
        return await trip_to_change(session, world.company_id)


async def decision_told_to_the_agent(world: World, proposal_id: int) -> str:
    message = await world.scalar(
        select(RunStep.message)
        .join(Proposal, Proposal.run_id == RunStep.run_id)
        .where(Proposal.id == proposal_id, RunStep.kind == "approval")
    )
    assert message is not None
    return message["content"]


async def run_status(world: World, proposal_id: int) -> str | None:
    return await world.scalar(
        select(Run.status)
        .join(Proposal, Proposal.run_id == Run.id)
        .where(Proposal.id == proposal_id)
    )


async def test_approve_turns_the_truck_and_wakes_the_agent(world: World) -> None:
    shipment, destination = await a_trip_to_change(world)
    proposal_id = await world.propose(shipment, destination)

    assert await world.click(proposal_id) == "executed"

    line = select(ProposalLine).where(ProposalLine.proposal_id == proposal_id)
    async with world.sessions() as session:
        change = (await session.scalars(line)).one()
        truck = await session.get_one(Truck, change.truck_id)
        proposal = await session.get_one(Proposal, proposal_id)
    assert truck.route_id == change.to_route_id
    assert (proposal.decided_by, proposal.decided_at is not None) == ("alice", True)
    assert await world.reserved(destination) == 6
    assert await run_status(world, proposal_id) == "running"
    assert "APPROVED" in await decision_told_to_the_agent(world, proposal_id)


async def test_twenty_clicks_give_one_transfer_order(world: World) -> None:
    shipment, destination = await a_trip_to_change(world)
    proposal_id = await world.propose(shipment, destination)

    results = await asyncio.gather(*(world.click(proposal_id) for _ in range(20)))

    assert sorted(results) == ["already decided"] * 19 + ["executed"]
    orders = select(func.count()).where(TransferOrder.proposal_id == proposal_id)
    assert await world.scalar(orders) == 1
    assert await world.reserved(destination) == 6


async def test_two_proposals_never_overbook_a_warehouse(world: World) -> None:
    # Room for 10, and each proposal brings 6. Which one wins does not matter.
    where = await trips(world)
    to = next(w for w in "ABC" if sum(going != w for going in where.values()) >= 2)
    first, second = [code for code, going in sorted(where.items()) if going != to][:2]
    proposals = [await world.propose(first, to), await world.propose(second, to)]

    results = await asyncio.gather(*(world.click(p) for p in proposals))

    assert sorted(results) == ["executed", "stale"]
    assert await world.reserved(to) == 6


@pytest.mark.parametrize("what_happened", ["passed the exit", "on another road", "arrived"])
async def test_an_impossible_plan_is_stale_and_changes_nothing(
    world: World, what_happened: str
) -> None:
    shipment, destination = await a_trip_to_change(world)
    proposal_id = await world.propose(shipment, destination)
    line = select(ProposalLine).where(ProposalLine.proposal_id == proposal_id).subquery()
    change = {
        "passed the exit": {"progress_m": select(line.c.exit_progress_m + 1).scalar_subquery()},
        "on another road": {"route_id": select(line.c.to_route_id).scalar_subquery()},
        "arrived": {"status": "arrived"},
    }[what_happened]
    truck = select(line.c.truck_id).scalar_subquery()
    await world.change(update(Truck).where(Truck.id == truck).values(**change))
    before = await world.trucks()

    assert await world.click(proposal_id) == "stale"

    assert await world.trucks() == before
    assert await world.reserved(destination) == 0
    assert (
        await world.scalar(select(func.count()).where(TransferOrder.proposal_id == proposal_id))
        == 0
    )
    assert await run_status(world, proposal_id) == "running"  # so that the agent plans again
    assert "STALE" in await decision_told_to_the_agent(world, proposal_id)


async def test_an_old_proposal_expires(world: World) -> None:
    shipment, destination = await a_trip_to_change(world)
    proposal_id = await world.propose(shipment, destination)
    now = select(SimState.sim_time).where(SimState.company_id == world.company_id)
    await world.change(
        update(Proposal).where(Proposal.id == proposal_id).values(expires_at=now.scalar_subquery())
    )
    assert await world.click(proposal_id) == "expired"
    assert await world.reserved(destination) == 0


async def test_a_truck_that_moves_during_the_click(world: World) -> None:
    """The simulator is moving the truck past its exit, and has not committed yet.

    An approval that only reads the truck sees the old place and says yes. It must wait.
    """
    shipment, destination = await a_trip_to_change(world)
    proposal_id = await world.propose(shipment, destination)
    line = select(ProposalLine).where(ProposalLine.proposal_id == proposal_id).subquery()
    async with world.sessions() as simulator:
        await simulator.execute(
            update(Truck)
            .where(Truck.id == select(line.c.truck_id).scalar_subquery())
            .values(progress_m=select(line.c.exit_progress_m + 1).scalar_subquery())
            .execution_options(synchronize_session=False)
        )
        click = asyncio.create_task(world.click(proposal_id))
        await asyncio.sleep(0.5)  # enough for the approval to reach the truck
        await simulator.commit()
    assert await click == "stale"
    assert await world.reserved(destination) == 0


async def test_a_tick_locks_the_trucks_in_the_same_order_as_an_approval(world: World) -> None:
    """Otherwise each could hold a truck that the other one waits for: a deadlock."""
    ids = [id_ for id_, _ in await world.trucks()]
    # Make the order of the codes (an index) the opposite of the ids: no order is right by luck.
    for id_ in ids:
        await world.change(update(Truck).where(Truck.id == id_).values(code=f"Z{10**9 - id_}"))

    async def one_tick() -> None:
        async with world.sessions() as simulator:
            await step(simulator, world.slug)
            await simulator.commit()

    # While the tick waits for one truck, it must not hold any truck with a higher id.
    for held in ids[:-1]:
        async with world.sessions() as approving, world.sessions() as third:
            await approving.execute(select(Truck.id).where(Truck.id == held).with_for_update())
            ticking = asyncio.create_task(one_tick())
            await asyncio.sleep(0.3)
            try:
                assert not ticking.done()
                free = select(Truck.id).where(Truck.id.in_(ids), Truck.id > held)
                found = await third.scalars(free.with_for_update(skip_locked=True))
                assert sorted(found) == [id_ for id_ in ids if id_ > held]
            finally:
                await third.rollback()
                await approving.rollback()
                await asyncio.wait_for(ticking, 10)
