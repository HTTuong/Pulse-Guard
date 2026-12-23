"""Settings read from environment variables prefixed with PULSEGUARD_."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PULSEGUARD_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://pulseguard:pulseguard@localhost:5434/pulseguard"
    # Seconds the health check waits for the database before it reports it unreachable.
    db_check_timeout: int = 2
    # Signs staff tokens. No default: the backend refuses to start without one (create_app).
    jwt_secret: str | None = None
    token_hours: int = 8
    # Seconds between two rounds of the watchdog that raises technical alarms (REQ-ALM-05,
    # d254). 0 turns it off; tests that drive the clock call alarms.watchdog.sweep themselves.
    watchdog_seconds: float = 1.0

    # Requests in flight per class before the backend answers 503 OVERLOADED (F-24, ADR-006).
    # They add up to the 40 request threads of db.py. 0 turns a class's limit off.
    max_in_flight_ingest: int = 30
    max_in_flight_reads: int = 6
    max_in_flight_writes: int = 4
