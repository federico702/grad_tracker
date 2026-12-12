"""Adapters for firms that run their own careers backend instead of a standard ATS."""
from __future__ import annotations

from .adapters import adapter
from .model import Job
from .util import get_json, text

JS_CITY = {"LDN": "London", "AMS": "Amsterdam", "NYC": "New York", "HKG": "Hong Kong",
           "SGP": "Singapore", "CHI": "Chicago"}


@adapter
def janestreet(src, s, ctx):
    """Jane Street publishes every opening in one JSON file."""
    out = []
    for j in get_json(s, "https://www.janestreet.com/jobs/main.json"):
        out.append(Job(
            title=j.get("position", ""),
            url=f"https://www.janestreet.com/join-jane-street/position/{j.get('id')}/",
            ext_id=str(j.get("id", "")),
            locations=[JS_CITY.get(j.get("city", ""), j.get("city", ""))],
            department=" / ".join(x for x in (j.get("category"), j.get("team")) if x),
            employment=j.get("availability") or "",
            description=f"{j.get('availability') or ''} {j.get('duration') or ''} {text(j.get('overview'))}"))
    return out
