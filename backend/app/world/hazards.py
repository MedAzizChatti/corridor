"""Weather grid -> hazard area: every cell that passes the threshold, merged into one shape."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from shapely import MultiPolygon, Polygon, box, unary_union

from app.world.weather import GridPoint, Recording


@dataclass(frozen=True)
class HazardArea:
    shape: MultiPolygon
    peak: float  # the worst value inside the area: m/s for wind, mm per hour for rain


def hazard_area(
    recording: Recording, kind: str, threshold: float, start: datetime, end: datetime
) -> HazardArea:
    """The area where `kind` reaches the threshold in any hour from start up to, not including, end.

    start and end are times in the recording (2012 for Sandy), not in the simulated world.
    """

    def worst(point: GridPoint) -> float:
        values = point.gust_mps if kind == "wind" else point.rain_mm
        hour = timedelta(hours=1)
        return max(values[(start - recording.start) // hour : (end - recording.start) // hour])

    half = recording.step_deg / 2
    hit = [(p, worst(p)) for p in recording.points if worst(p) >= threshold]
    if not hit:
        raise ValueError(f"no {kind} >= {threshold} between {start} and {end}")
    merged = unary_union(
        [box(p.lon - half, p.lat - half, p.lon + half, p.lat + half) for p, _ in hit]
    )
    shape = MultiPolygon([merged]) if isinstance(merged, Polygon) else merged
    assert isinstance(shape, MultiPolygon)
    return HazardArea(shape=shape, peak=max(value for _, value in hit))
