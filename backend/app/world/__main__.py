"""Build a world: uv run python -m app.world scenarios/us_east.yaml [--fake-router]"""

import argparse
import asyncio
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.db import SessionLocal, engine
from app.models import Hazard, Order, Shipment, Truck, Warehouse
from app.settings import get_settings
from app.world.builder import build_world
from app.world.routing import FakeRouter, OsrmRouter
from app.world.scenario import load_scenario


async def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.world")
    parser.add_argument("scenario", type=Path)
    parser.add_argument("--fake-router", action="store_true", help="straight lines, no network")
    args = parser.parse_args()

    scenario = load_scenario(args.scenario)
    async with httpx.AsyncClient() as client, SessionLocal() as session:
        router = FakeRouter() if args.fake_router else OsrmRouter(client, get_settings().osrm_url)
        company = await build_world(session, scenario, router)
        for model in (Warehouse, Truck, Shipment, Order, Hazard):
            count = select(func.count()).select_from(model).where(model.company_id == company.id)
            print(f"{model.__tablename__}: {await session.scalar(count)}")
        await session.commit()
    await engine.dispose()
    print(f"World '{scenario.slug}' is ready.")


if __name__ == "__main__":
    asyncio.run(main())
