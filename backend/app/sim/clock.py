from dataclasses import dataclass
from datetime import datetime, timedelta

TICK_S = 60  # one tick is always 60 simulated seconds


@dataclass
class SimClock:
    """Simulated time. It moves only when advance() is called, never with the wall clock.

    That makes the world a pure function of (seed, scenario, tick): a slow computer gives
    a slower film, not a different one.
    """

    tick: int
    sim_time: datetime
    speed: int  # 0 = paused, 1 = one tick per real second, 10 = ten

    def now(self) -> datetime:
        return self.sim_time

    def advance(self) -> None:
        self.tick += 1
        self.sim_time += timedelta(seconds=TICK_S)

    def real_interval_s(self) -> float | None:
        """Real seconds between two ticks. None when paused."""
        return None if self.speed == 0 else 1 / self.speed
