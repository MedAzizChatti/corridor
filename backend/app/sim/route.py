"""Where a truck is on its road."""

from geoalchemy2 import Geography, Geometry
from sqlalchemy import cast, func


def point_at(road, fraction):
    """The SQL for the point at `fraction` of a road. On geography, so it counts metres."""
    point = func.ST_LineInterpolatePoint(cast(road, Geography), fraction)
    return cast(point, Geometry("POINT", srid=4326))
