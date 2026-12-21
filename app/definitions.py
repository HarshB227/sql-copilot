from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel

from app.config import ROOT

DEFINITIONS_PATH = ROOT / "docs" / "definitions.yaml"


class Metric(BaseModel):
    label: str
    definition: str
    sql: str


class Definitions(BaseModel):
    as_of_date: date
    region_means: str
    date_field: str
    metrics: dict[str, Metric]
    relative_periods: dict[str, str]


def load_definitions(path: Path = DEFINITIONS_PATH) -> Definitions:
    return Definitions.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
