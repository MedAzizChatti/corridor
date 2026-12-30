"""The eval cases: one YAML file per case, checked before any model is called."""

import re
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import Field, model_validator

from app.world.scenario import Spec, UtcDatetime

CASES_DIR = Path(__file__).parent / "cases"


class ExpectedArtifact(Spec):
    type: str
    codes: list[str]  # exactly these rows, in any order


class Expect(Spec):
    """The answer sheet, typed by a person. Only what is written here is checked."""

    tools: list[str] = []  # each must be called without an error; others are allowed
    artifact: ExpectedArtifact | None = None
    views: list[Literal["map", "table"]] = []
    says: list[re.Pattern[str]] = []  # every pattern must be found in the message
    never_says: list[re.Pattern[str]] = []
    language: Literal["en", "fr"] | None = None

    @model_validator(mode="after")
    def checks_something(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("a case that checks nothing would always pass")
        return self


class Case(Spec):
    id: str
    world_time: UtcDatetime
    turns: list[str] = Field(min_length=1)  # one conversation; the last answer is graded
    expect: Expect


def load_case(path: Path) -> Case:
    return Case.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def load_cases(folder: Path = CASES_DIR) -> list[Case]:
    return [load_case(path) for path in sorted(folder.glob("*.yaml"))]
