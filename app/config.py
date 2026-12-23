from datetime import date
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]
RAW_SCHEMA_SQL = ROOT / "db" / "raw_schema.sql"
TRANSFORM_SQL = ROOT / "db" / "transform.sql"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    database_url: str = "postgresql+psycopg://copilot:copilot@127.0.0.1:5433/copilot"
    test_database_url: str = (
        "postgresql+psycopg://copilot:copilot@127.0.0.1:5433/copilot_test"
    )
    readonly_database_url: str = (
        "postgresql+psycopg://copilot_ro:copilot_ro@127.0.0.1:5433/copilot"
    )
    test_readonly_database_url: str = (
        "postgresql+psycopg://copilot_ro:copilot_ro@127.0.0.1:5433/copilot_test"
    )
    as_of_date: date = date(2011, 12, 9)
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"
    query_row_limit: int = 200
    query_timeout_ms: int = 10000
    query_max_cost: float = 5_000_000.0


settings = Settings()
