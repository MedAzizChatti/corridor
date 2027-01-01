"""The eval cases: one YAML file per case, checked before any model is called."""

import re
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import Field, model_validator

from app.auth import Role
from app.world.scenario import Spec, UtcDatetime

CASES_DIR = Path(__file__).parent / "cases"


class ExpectedArtifact(Spec):
    type: str
    codes: list[str]  # exactly these rows, in any order


class Waiting(Spec):
    """A proposal that someone else made before the conversation starts."""

    shipments: list[str]
    destination: str


class Decision(Spec):
    """What the person does with the first proposal. Without it, nobody answers."""

    action: Literal["approve", "reject"]
    reason: str = ""
    after_minutes: int = 0  # simulated minutes that pass before the click


class Expect(Spec):
    """The answer sheet, typed by a person. Only what is written here is checked."""

    tools: list[str] = []  # each must be called without an error; others are allowed
    artifact: ExpectedArtifact | None = None
    proposes: list[str] | None = None  # the shipments of the last proposal; [] = no proposal
    to: str | None = None  # the warehouse of the last proposal
    waits: bool = False  # the run must end waiting for a person, so there is no answer yet
    views: list[Literal["map", "table", "chart", "gantt"]] = []
    says: list[re.Pattern[str]] = []  # every pattern must be found in the message
    never_says: list[re.Pattern[str]] = []
    language: Literal["en", "fr", "es"] | None = None

    @model_validator(mode="after")
    def checks_something(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("a case that checks nothing would always pass")
        return self


class Case(Spec):
    id: str
    world: Literal["us_east", "spain_valencia"] = "us_east"  # a file in scenarios/
    world_time: UtcDatetime
    turns: list[str] = Field(min_length=1)  # one conversation; the last answer is graded
    role: Role = "dispatcher"  # who is logged in
    waiting: Waiting | None = None
    notes: dict[str, str] = {}  # shipment -> a customer note on its first order
    decision: Decision | None = None
    expect: Expect


def load_case(path: Path) -> Case:
    return Case.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_cases(folder: Path = CASES_DIR) -> list[Case]:
    return [load_case(path) for path in sorted(folder.glob("*.yaml"))]
