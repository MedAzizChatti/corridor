"""Questions about the world that the API, the live stream and the agent all ask."""

from sqlalchemy import and_

from app.models import Hazard


def active_hazards(company_id, sim_time):
    """The condition for "this hazard exists now". A future one stays hidden."""
    return and_(
        Hazard.company_id == company_id,
        Hazard.issued_at <= sim_time,
        Hazard.ends_at > sim_time,
    )
