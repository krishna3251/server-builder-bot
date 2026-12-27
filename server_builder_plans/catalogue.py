"""Versioned, offline catalog of bundled layouts. No network or dynamic paths."""
from importlib.resources import files

from .schema import parse_plan

TITLES = {
    "minimal": "Minimal starter", "creator": "Thumbnail & video creators",
    "community": "Community", "gaming": "Gaming", "business": "Business team",
    "study": "Study group", "esports": "Esports tournament", "anime": "Anime club",
}


def catalog_plan(key: str) -> dict:
    if key not in TITLES:
        raise ValueError("Unknown catalog layout.")
    data = files("server_builder_plans").joinpath("catalog", f"{key}-server.json")
    return parse_plan(data.read_text(encoding="utf-8"))
