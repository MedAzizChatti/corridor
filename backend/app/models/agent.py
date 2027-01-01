"""Conversations and agent runs. A run is a state machine; its steps are never changed."""

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

# Real time, for debugging only. World logic uses sim_time.
REAL_NOW = text("now()")


class Thread(Base):
    __tablename__ = "threads"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))
    # The agent works with this person's rights (ADR 0014). None = a thread without a person
    # (evals, old data): it gets the lowest rights.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))


class Run(Base):
    """One user message and everything the agent did to answer it."""

    __tablename__ = "runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'awaiting_approval', 'completed', 'failed', 'cancelled')",
            name="status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(default="running")
    user_message: Mapped[str]
    answer: Mapped[str | None]
    views: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB(none_as_null=True))
    error: Mapped[str | None]  # why it failed
    sim_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=REAL_NOW)


class RunStep(Base):
    """One model call or one tool call. The log is both the run's memory and its trace."""

    __tablename__ = "run_steps"
    __table_args__ = (
        UniqueConstraint("run_id", "seq"),
        CheckConstraint("kind IN ('model', 'tool', 'approval', 'error', 'retry')", name="kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    seq: Mapped[int]  # 1, 2, 3... inside the run
    kind: Mapped[str]
    # The exact chat message this step added. Reading them in order rebuilds the history.
    message: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    model: Mapped[str | None]
    prompt_tokens: Mapped[int | None]
    completion_tokens: Mapped[int | None]
    latency_ms: Mapped[int | None]
    tool_name: Mapped[str | None]
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=REAL_NOW)


class Artifact(Base):
    """A tool result, kept for the page. The model only sees its id and summary (ADR 0009)."""

    __tablename__ = "artifacts"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    type: Mapped[str]  # hazards, shipments, trucks, warehouses
    summary: Mapped[str]
    data: Mapped[dict[str, Any]] = mapped_column(JSONB)
    sim_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    @property
    def ref(self) -> str:
        """The name the model uses. The prefix makes an invented number easy to spot."""
        return f"a_{self.id}"
