"""What the agent wants to do, and what a person decided about it (ADR 0010, 0031)."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base
from app.models.world import company_fk


class Proposal(Base):
    """A transfer order that waits for a decision. Nothing in the world has changed yet."""

    __tablename__ = "proposals"
    __table_args__ = (
        # The same tool call replayed after a crash must not create a second proposal.
        UniqueConstraint("run_id", "tool_call_id"),
        CheckConstraint(
            "status IN ('pending', 'executed', 'rejected', 'stale', 'expired')", name="status"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    tool_call_id: Mapped[str]
    status: Mapped[str] = mapped_column(default="pending")
    destination_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    pallets: Mapped[int]  # the sum of its lines
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # simulated time
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[str | None]
    reason: Mapped[str | None]  # why it was rejected or is stale


class ProposalLine(Base):
    """One truck: leave `from_route` at `exit_progress_m` and continue on `to_route`.

    The three facts to check again at approval are here: still driving, still on
    `from_route_id`, and not past `exit_progress_m`.
    """

    __tablename__ = "proposal_lines"

    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("proposals.id", ondelete="CASCADE"), primary_key=True
    )
    truck_id: Mapped[int] = mapped_column(
        ForeignKey("trucks.id", ondelete="CASCADE"), primary_key=True
    )
    shipment_id: Mapped[int] = mapped_column(ForeignKey("shipments.id", ondelete="CASCADE"))
    from_route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"))
    to_route_id: Mapped[int] = mapped_column(ForeignKey("routes.id"))
    exit_progress_m: Mapped[float]
    pallets: Mapped[int]
    # What the person sees before deciding: kilometres in the storm, old road and new road.
    storm_km_old: Mapped[int | None]
    storm_km_new: Mapped[int | None]


class TransferOrder(Base):
    """The document of an executed proposal. UNIQUE: one proposal can never give two."""

    __tablename__ = "transfer_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = company_fk()
    proposal_id: Mapped[int] = mapped_column(
        ForeignKey("proposals.id", ondelete="CASCADE"), unique=True
    )
    approved_by: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # simulated time

    @property
    def code(self) -> str:
        return f"TO-{self.id}"
