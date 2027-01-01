"""From the model's last text to an answer the page can show (ADR 0009).

The model picks the views, but it can only point at saved artifacts. If anything in its
choice is wrong, we use default views: the user never sees an error or made-up data.
"""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Artifact, Run

# Which artifact types each view can show (ADR 0009).
PLACES = {"hazards", "shipments", "trucks", "warehouses", "reroute_plan"}
POSSIBLE = {
    "map": PLACES,
    "table": PLACES | {"schedule", "metrics", "orders"},
    "chart": {"metrics"},
    "gantt": {"schedule"},
}
# The view of a result when the model chooses nothing valid. Hazards are only on the map.
DEFAULT_VIEW: dict[str, Literal["table", "chart", "gantt"]] = {
    "shipments": "table",
    "trucks": "table",
    "warehouses": "table",
    "reroute_plan": "table",
    "orders": "table",
    "metrics": "chart",
    "schedule": "gantt",
}


class View(BaseModel):
    type: Literal["map", "table", "chart", "gantt"]
    artifacts: list[str] = Field(min_length=1)


class ModelAnswer(BaseModel):
    """What we ask the model to write. `views` is checked later, against real artifacts."""

    message: str = Field(min_length=1)
    views: list[Any] | None = None


@dataclass(frozen=True)
class Answer:
    message: str
    views: list[dict[str, Any]]


def parse_answer(text: str) -> ModelAnswer:
    """Weak models wrap JSON in prose or code fences, or forget it. All of these must work."""
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        try:
            return ModelAnswer.model_validate_json(text[start : end + 1])
        except ValidationError:
            pass
    return ModelAnswer(message=text)


def choose_views(wanted: list[Any] | None, known: dict[str, str], new: list[str]) -> list[View]:
    """`known`: id -> type for the whole conversation. `new`: ids made by this run."""
    if wanted is not None:
        try:
            views = TypeAdapter(list[View]).validate_python(wanted)
        except ValidationError:
            views = None
        if views is not None and all(_is_possible(view, known) for view in views):
            pictures = [_as_picture(view, known) for view in views]
            once = [view for i, view in enumerate(pictures) if view not in pictures[:i]]
            return _with_map(once, known)
    if not new:
        return []
    places = [ref for ref in new if known[ref] in PLACES]
    return [
        *([View(type="map", artifacts=places)] if places else []),
        *(
            View(type=DEFAULT_VIEW[known[ref]], artifacts=[ref])
            for ref in new
            if known[ref] in DEFAULT_VIEW
        ),
    ]


def _as_picture(view: View, known: dict[str, str]) -> View:
    """The model often asks for a table of numbers. The page can turn every picture into one."""
    best = DEFAULT_VIEW.get(known[view.artifacts[0]])
    if view.type == "table" and best is not None and best != "table":
        return View(type=best, artifacts=view.artifacts)
    return view


def _with_map(views: list[View], known: dict[str, str]) -> list[View]:
    """The model often forgets the map. When a table has places, show them too."""
    on_map = {ref for view in views if view.type == "map" for ref in view.artifacts}
    missing = [
        ref
        for view in views
        if view.type == "table"
        for ref in view.artifacts
        if known[ref] in PLACES and ref not in on_map
    ]
    return [View(type="map", artifacts=missing), *views] if missing else views


def _is_possible(view: View, known: dict[str, str]) -> bool:
    enough = view.type == "map" or len(view.artifacts) == 1
    return enough and all(known.get(ref) in POSSIBLE[view.type] for ref in view.artifacts)


async def present(session: AsyncSession, run_id: int, text: str) -> Answer:
    thread_id = select(Run.thread_id).where(Run.id == run_id).scalar_subquery()
    artifacts = (
        await session.scalars(
            select(Artifact)
            .join(Run, Run.id == Artifact.run_id)
            .where(Run.thread_id == thread_id)
            .order_by(Artifact.id)
        )
    ).all()
    parsed = parse_answer(text)
    views = choose_views(
        parsed.views,
        known={a.ref: a.type for a in artifacts},
        new=[a.ref for a in artifacts if a.run_id == run_id],
    )
    return Answer(parsed.message, [view.model_dump() for view in views])
