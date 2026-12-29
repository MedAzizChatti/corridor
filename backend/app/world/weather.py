"""Hourly weather on a grid, recorded once from Open-Meteo and replayed from a file.

Record: uv run python -m app.world.weather OUT.json MIN_LON MIN_LAT MAX_LON MAX_LAT START END
"""

import asyncio
import sys
from datetime import datetime, timedelta
from pathlib import Path

import httpx
from pydantic import AwareDatetime, BaseModel

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
STEP_DEG = 0.25  # about the resolution of the archive itself
BATCH = 100  # points per request, to keep the URL short


class GridPoint(BaseModel):
    lon: float
    lat: float
    gust_mps: list[float]  # one value per hour
    rain_mm: list[float]


class Recording(BaseModel):
    source: str
    step_deg: float
    start: AwareDatetime  # the hour of index 0
    points: list[GridPoint]


def grid(area: tuple[float, float, float, float], step: float) -> list[tuple[float, float]]:
    min_lon, min_lat, max_lon, max_lat = area
    columns = round((max_lon - min_lon) / step) + 1
    rows = round((max_lat - min_lat) / step) + 1
    return [(min_lon + c * step, min_lat + r * step) for r in range(rows) for c in range(columns)]


async def fetch_recording(
    client: httpx.AsyncClient,
    area: tuple[float, float, float, float],
    start: datetime,
    end: datetime,
    pause_s: float = 0,
) -> Recording:
    """Fetch the hours start..end (inclusive, UTC) for every grid point."""
    points: list[GridPoint] = []
    todo = grid(area, STEP_DEG)
    for i in range(0, len(todo), BATCH):
        if i:
            await asyncio.sleep(pause_s)  # the free API limits calls per minute
        batch = todo[i : i + BATCH]
        response = await client.get(
            ARCHIVE_URL,
            params={
                "longitude": ",".join(f"{lon:.2f}" for lon, _ in batch),
                "latitude": ",".join(f"{lat:.2f}" for _, lat in batch),
                "start_hour": f"{start:%Y-%m-%dT%H:%M}",
                "end_hour": f"{end:%Y-%m-%dT%H:%M}",
                "hourly": "wind_gusts_10m,precipitation",
                "wind_speed_unit": "ms",
                "timezone": "UTC",
            },
            timeout=60,
        )
        response.raise_for_status()
        body = response.json()
        answers = body if isinstance(body, list) else [body]  # one point gives a bare object
        for (lon, lat), answer in zip(batch, answers, strict=True):
            hourly = answer["hourly"]
            points.append(
                GridPoint(
                    lon=lon,
                    lat=lat,
                    gust_mps=hourly["wind_gusts_10m"],
                    rain_mm=hourly["precipitation"],
                )
            )
    return Recording(source="open-meteo archive", step_deg=STEP_DEG, start=start, points=points)


def load_recording(path: Path) -> Recording:
    return Recording.model_validate_json(path.read_text(encoding="utf-8"))


async def record(box: list[str], start: str, end: str) -> Recording:
    min_lon, min_lat, max_lon, max_lat = map(float, box)
    async with httpx.AsyncClient() as client:
        return await fetch_recording(
            client,
            (min_lon, min_lat, max_lon, max_lat),
            datetime.fromisoformat(start),
            datetime.fromisoformat(end),
            pause_s=12,
        )


def main(out: str, *args: str) -> None:
    *box, start, end = args
    recording = asyncio.run(record(box, start, end))
    Path(out).write_text(recording.model_dump_json() + "\n", encoding="utf-8")
    hours = len(recording.points[0].gust_mps)
    last = recording.start + timedelta(hours=hours - 1)
    print(f"{len(recording.points)} points, {hours} hours, until {last}")


if __name__ == "__main__":
    main(*sys.argv[1:])
