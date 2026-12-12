"""Programme-page monitor.

Many graduate schemes (central banks, some banks and funds) never appear in a job feed
until the day they open, or only live on a static "programme" page. For those we fetch
the page, read its status from the wording, and remember when the text last changed.
"""
from __future__ import annotations

import hashlib
import re

from bs4 import BeautifulSoup

from .util import get_html

OPEN = re.compile(r"applications? (?:are |is )?(?:now )?open\b|apply now|now accepting applications|"
                  r"open for applications|accepting applications|applications? (?:are )?being accepted|"
                  r"submit your application|start your application", re.I)
CLOSED = re.compile(r"applications? (?:are |have |has )?(?:now )?closed|no longer accepting|closed for applications|"
                    r"currently closed|not currently accepting|recruitment (?:is )?closed|"
                    r"applications? for (?:the )?20\d\d \w+ (?:are|have) closed", re.I)
SOON = re.compile(r"applications? (?:will|are expected to) (?:re)?open|opening (?:soon|in)|register (?:your )?interest|"
                  r"sign up (?:for|to) (?:job )?alerts|coming soon|next (?:intake|recruitment) (?:will|opens)|"
                  r"applications open in", re.I)
_SENT = re.compile(r"[^.!?]*\b(?:appl(?:y|ication)s?|deadline|open|clos\w+)\b[^.!?]*[.!?]", re.I)


def check(url: str, s, render=None, selector: str | None = None) -> dict:
    page = render(url, {}) if render else get_html(s, url)
    soup = BeautifulSoup(page, "lxml")
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "svg", "form"]):
        t.decompose()
    for t in soup.select("[class*='cookie'], [id*='cookie'], [class*='consent'], [id*='onetrust']"):
        t.decompose()
    main = (soup.select_one(selector) if selector else None) or soup.find("main") or soup.body or soup
    txt = re.sub(r"\s+", " ", main.get_text(" ", strip=True))
    if CLOSED.search(txt):
        status = "closed"
    elif OPEN.search(txt):
        status = "open"
    elif SOON.search(txt):
        status = "soon"
    else:
        status = "unknown"
    sents = [m.group(0).strip() for m in _SENT.finditer(txt[:20000])]
    key = [x for x in sents if re.search(r"20(?:2[6-9])|deadline|open|clos", x, re.I)]
    snippet = (key or sents or [txt[:200]])[0][:260]
    return {"status": status, "hash": hashlib.sha1(txt.encode()).hexdigest()[:12],
            "years": sorted(set(re.findall(r"\b(20(?:2[6-9]))\b", txt))), "snippet": snippet,
            "chars": len(txt)}
