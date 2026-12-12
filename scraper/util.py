"""Shared helpers: HTTP session with retries, HTML -> text, date parsing."""
from __future__ import annotations

import html as _html
import re
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# Identify honestly as a bot: sites can see who is reading and block it if they wish.
UA = "Mozilla/5.0 (compatible; grad-tracker/1.0; +https://github.com/federico702/grad_tracker)"


def session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=3, connect=3, read=2, backoff_factor=1.5,
                  status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=frozenset({"GET", "POST"}), raise_on_status=False)
    ad = HTTPAdapter(max_retries=retry, pool_maxsize=10)
    s.mount("https://", ad)
    s.mount("http://", ad)
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-GB,en;q=0.9",
                      "Accept": "application/json, text/html;q=0.9, */*;q=0.8"})
    return s


def get_json(s, url, **kw):
    kw.setdefault("timeout", 45)
    r = s.get(url, **kw)
    r.raise_for_status()
    return r.json()


def post_json(s, url, body, **kw):
    kw.setdefault("timeout", 45)
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    headers.update(kw.pop("headers", {}) or {})
    r = s.post(url, json=body, headers=headers, **kw)
    r.raise_for_status()
    return r.json()


_ROBOTS: dict = {}
_ROBOTS_LOCK = threading.Lock()


def robots_ok(url: str) -> bool:
    """Respect robots.txt for HTML pages we scrape (public job-board JSON APIs are meant to be read)."""
    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}"
    with _ROBOTS_LOCK:
        rp = _ROBOTS.get(root)
        if rp is None:
            rp = RobotFileParser()
            try:
                r = requests.get(root + "/robots.txt", headers={"User-Agent": UA}, timeout=15)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except Exception:
                rp.parse([])
            _ROBOTS[root] = rp
    return rp.can_fetch("*", url)


class RobotsDisallowed(Exception):
    pass


def get_html(s, url, **kw) -> str:
    if not robots_ok(url):
        raise RobotsDisallowed(f"robots.txt disallows {url}")
    kw.setdefault("timeout", 45)
    headers = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
    headers.update(kw.pop("headers", {}) or {})
    r = s.get(url, headers=headers, **kw)
    r.raise_for_status()
    return r.text


def text(html_str, limit: int = 6000) -> str:
    """HTML (possibly entity-escaped, as Greenhouse returns it) -> collapsed plain text."""
    if not html_str:
        return ""
    html_str = str(html_str)
    if "&lt;" in html_str[:800]:
        html_str = _html.unescape(html_str)
    if "<" not in html_str:
        return re.sub(r"\s+", " ", html_str).strip()[:limit]
    t = BeautifulSoup(html_str, "lxml").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", t)[:limit]


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def from_epoch(v) -> str:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return ""
    if v > 1e11:  # milliseconds
        v /= 1000
    return datetime.fromtimestamp(v, timezone.utc).date().isoformat()


def iso_date(v) -> str:
    m = re.match(r"(\d{4}-\d{2}-\d{2})", str(v or ""))
    return m.group(1) if m else ""


def workday_posted(s: str) -> str:
    """'Posted Today' / 'Posted 3 Days Ago' / 'Posted 30+ Days Ago' -> approximate ISO date."""
    s = (s or "").lower()
    d = datetime.now(timezone.utc).date()
    if "today" in s:
        return d.isoformat()
    if "yesterday" in s:
        return (d - timedelta(days=1)).isoformat()
    m = re.search(r"(\d+)\+?\s*day", s)
    return (d - timedelta(days=int(m.group(1)))).isoformat() if m else ""


def uniq(seq) -> list[str]:
    seen, out = set(), []
    for x in seq or []:
        x = re.sub(r"\s+", " ", str(x or "")).strip(" ,;|")
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    return out
