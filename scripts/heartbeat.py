import logging
from datetime import datetime

from app.clock import Clock, SystemClock

logger = logging.getLogger("app.scheduler.heartbeat")


def record_heartbeat(clock: Clock | None = None) -> datetime:
    """Log one heartbeat line at info level and return the recorded UTC timestamp."""
    resolved_clock = clock or SystemClock()
    timestamp = resolved_clock.now()
    logger.info("scheduler heartbeat ok at %s", timestamp.isoformat())
    return timestamp


def main() -> int:
    """Configure logging and emit a single scheduler heartbeat."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    record_heartbeat()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
