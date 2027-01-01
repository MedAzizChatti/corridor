import json
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import func, select

from app.models import (
    Company,
    Hazard,
    Proposal,
    ProposalLine,
    Route,
    Shipment,
    SimState,
    Truck,
    Warehouse,
)
from app.routers.sim import Db, Slug, company_id_of
from app.world.queries import active_hazards

router = APIRouter()

# About 50 m. Invisible on the map, and the browser downloads far fewer points.
DISPLAY_TOLERANCE_DEG = 0.0005


def feature_collection(rows: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "geometry": json.loads(geometry), "properties": properties}
            for geometry, properties in rows
        ],
    }


@router.get("/world")
async def read_world(db: Db, slug: Slug) -> dict[str, Any]:
    """The parts of the map that do not move. Moving trucks come from /sim/stream."""
    area = Company.operating_area
    company = (
        await db.execute(
            select(
                Company.id,
                Company.slug,
                Company.name,
                Company.timezone,
                Company.display_units,
                func.ST_XMin(area).label("x1"),
                func.ST_YMin(area).label("y1"),
                func.ST_XMax(area).label("x2"),
                func.ST_YMax(area).label("y2"),
            ).where(Company.slug == slug)
        )
    ).one_or_none()
    if company is None:
        raise HTTPException(404, f"no world '{slug}': build it first")

    warehouses = await db.execute(
        select(func.ST_AsGeoJSON(Warehouse.geom), Warehouse.code, Warehouse.name)
        .where(Warehouse.company_id == company.id)
        .order_by(Warehouse.code)
    )
    line = func.ST_SimplifyPreserveTopology(Route.geom, DISPLAY_TOLERANCE_DEG)
    routes = await db.execute(
        select(func.ST_AsGeoJSON(line, 5), Route.id, Route.length_m).where(
            Route.id.in_(select(Shipment.route_id).where(Shipment.company_id == company.id))
            | Route.id.in_(select(Truck.route_id).where(Truck.company_id == company.id))
            | Route.id.in_(
                select(ProposalLine.to_route_id)
                .join(Proposal, Proposal.id == ProposalLine.proposal_id)
                .where(Proposal.company_id == company.id, Proposal.status == "pending")
            )
        )
    )
    return {
        "company": {
            "slug": company.slug,
            "name": company.name,
            "timezone": company.timezone,
            "display_units": company.display_units,
            "bbox": [company.x1, company.y1, company.x2, company.y2],
        },
        "warehouses": feature_collection(
            [(geom, {"code": code, "name": name}) for geom, code, name in warehouses]
        ),
        "routes": feature_collection(
            [(geom, {"route_id": id_, "length_m": length}) for geom, id_, length in routes]
        ),
    }


@router.get("/hazards")
async def read_hazards(db: Db, slug: Slug) -> dict[str, Any]:
    """The hazards that exist at the current simulated time."""
    rows = await db.execute(
        select(func.ST_AsGeoJSON(Hazard.geom), Hazard)
        .join(SimState, SimState.company_id == Hazard.company_id)
        .where(active_hazards(company_id_of(slug), SimState.sim_time))
        .order_by(Hazard.code)
    )
    return feature_collection(
        [
            (
                geom,
                {
                    "code": h.code,
                    "name": h.name,
                    "kind": h.kind,
                    "threshold": h.threshold,
                    "peak": h.peak,
                    "issued_at": h.issued_at,
                    "ends_at": h.ends_at,
                },
            )
            for geom, h in rows
        ]
    )
