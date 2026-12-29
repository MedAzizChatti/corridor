"""The scenario file: everything that defines a world, checked before anything is built."""

from datetime import UTC
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo in the YAML is an error, not ignored


class CompanySpec(Spec):
    name: str
    timezone: str
    display_units: Literal["metric", "imperial"]
    operating_area: tuple[float, float, float, float]  # min_lon, min_lat, max_lon, max_lat


class WarehouseSpec(Spec):
    code: str
    name: str
    lon: float
    lat: float
    capacity_pallets: int = Field(ge=0)


class FleetSpec(Spec):
    trucks_per_warehouse: int = Field(ge=1)
    speed_mps: tuple[float, float]


class ShipmentSpec(Spec):
    departure_window_s: tuple[int, int]
    orders_per_shipment: tuple[int, int]
    pallets: tuple[int, int]
    due_slack_s: tuple[int, int]
    customers: list[str] = Field(min_length=1)


class Scenario(Spec):
    slug: str
    seed: int
    start_time: AwareDatetime
    company: CompanySpec
    warehouses: list[WarehouseSpec] = Field(min_length=2)
    fleet: FleetSpec
    shipments: ShipmentSpec

    @field_validator("start_time")
    @classmethod
    def to_utc(cls, value: AwareDatetime) -> AwareDatetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def warehouses_are_inside_the_area(self) -> Self:
        min_lon, min_lat, max_lon, max_lat = self.company.operating_area
        for w in self.warehouses:
            if not (min_lon <= w.lon <= max_lon and min_lat <= w.lat <= max_lat):
                raise ValueError(
                    f"warehouse {w.code} ({w.lon}, {w.lat}) is outside the operating area: "
                    "check (lon, lat) order"
                )
        return self


def load_scenario(path: Path) -> Scenario:
    return Scenario.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
