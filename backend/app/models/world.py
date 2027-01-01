"""The simulated world: a company, its warehouses and trucks, and what they carry.

Units are SI and named in the column (length_m, speed_mps). Times are UTC (ADR 0004).
Geometry is SRID 4326, (lon, lat) order (ADR 0019).
"""

from datetime import datetime

from geoalchemy2 import Geometry, WKBElement, WKTElement
from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base

# What we may assign (WKT) or get back from the database (WKB).
Geom = WKBElement | WKTElement


def company_fk() -> Mapped[int]:
    # Deleting a company deletes its whole world; the world builder relies on this.
    return mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        CheckConstraint("display_units IN ('metric', 'imperial')", name="display_units"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    timezone: Mapped[str]  # IANA name, for display only
    display_units: Mapped[str]
    operating_area: Mapped[Geom] = mapped_column(Geometry("POLYGON", srid=4326))


class Warehouse(Base):
    __tablename__ = "warehouses"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("capacity_pallets >= 0", name="capacity_pallets"),
        # The last line of defence: whatever the code does, a warehouse is never overbooked.
        CheckConstraint("reserved_pallets BETWEEN 0 AND capacity_pallets", name="reserved_pallets"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    code: Mapped[str]
    name: Mapped[str]
    capacity_pallets: Mapped[int]  # room kept for diverted loads
    reserved_pallets: Mapped[int] = mapped_column(default=0, server_default="0")
    geom: Mapped[Geom] = mapped_column(Geometry("POINT", srid=4326))


class Route(Base):
    """A road path between two points. A shared cache, so it belongs to no company."""

    __tablename__ = "routes"

    id: Mapped[int] = mapped_column(primary_key=True)
    cache_key: Mapped[str] = mapped_column(unique=True)
    provider: Mapped[str]
    geom: Mapped[Geom] = mapped_column(Geometry("LINESTRING", srid=4326))
    length_m: Mapped[float]
    duration_s: Mapped[float]


class Truck(Base):
    """Where a truck is now. The simulator tick updates these rows."""

    __tablename__ = "trucks"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("status IN ('idle', 'in_transit', 'arrived')", name="status"),
        CheckConstraint("speed_mps > 0", name="speed_mps"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    code: Mapped[str]
    home_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(default="idle")
    speed_mps: Mapped[float]
    route_id: Mapped[int | None] = mapped_column(ForeignKey("routes.id"))
    progress_m: Mapped[float] = mapped_column(default=0.0)
    position: Mapped[Geom] = mapped_column(Geometry("POINT", srid=4326))

    home_warehouse: Mapped[Warehouse] = relationship(lazy="raise")


class Shipment(Base):
    """The original plan for one trip. A reroute changes the truck, not this plan."""

    __tablename__ = "shipments"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("status IN ('planned', 'in_transit', 'delivered')", name="status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    code: Mapped[str]
    truck_id: Mapped[int] = mapped_column(ForeignKey("trucks.id"))
    route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"))
    origin_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    destination_warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    diverted_to_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(default="planned")
    planned_departure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    planned_arrival_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    departed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("pallets > 0", name="pallets"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    code: Mapped[str]
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id"))
    customer: Mapped[str]
    pallets: Mapped[int]
    note: Mapped[str | None]  # written by the customer: never trust it (ADR 0025)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PastDelivery(Base):
    """A finished delivery of an earlier day, kept only for the on-time numbers."""

    __tablename__ = "past_deliveries"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    planned_arrival_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SimState(Base):
    """The simulator's clock, saved so that a restart continues where it stopped."""

    __tablename__ = "sim_state"
    __table_args__ = (CheckConstraint("speed IN (0, 1, 10)", name="speed"),)

    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    tick: Mapped[int] = mapped_column(default=0)
    sim_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    speed: Mapped[int] = mapped_column(default=1)


class Hazard(Base):
    """A dangerous area. It exists for the world from issued_at until ends_at (simulated time)."""

    __tablename__ = "hazards"
    __table_args__ = (
        UniqueConstraint("company_id", "code"),
        CheckConstraint("kind IN ('wind', 'rain')", name="kind"),
        CheckConstraint("ends_at > issued_at", name="ends_after_issued"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    code: Mapped[str]
    name: Mapped[str]
    kind: Mapped[str]
    threshold: Mapped[float]  # wind: gust in m/s; rain: mm per hour
    peak: Mapped[float]  # the worst value inside the area, same unit
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    geom: Mapped[Geom] = mapped_column(Geometry("MULTIPOLYGON", srid=4326))
