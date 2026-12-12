"""Probe public job-board APIs for candidate account names.

For firms whose careers page hides its backend, try the usual suspects directly:
Greenhouse (US/EU), Lever (US/EU), Ashby, Workable, Recruitee, SmartRecruiters,
Personio, Pinpoint. Prints and saves every candidate that answers with jobs.

    python tools/probe.py            -> discovery/probe.json
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from scraper.util import session  # noqa: E402

CANDIDATES = {
    "Flow Traders": ["flowtraders", "flow-traders", "flowtradersnv", "flowtradersbv"],
    "Da Vinci Trading": ["davinci", "davincitrading", "davinci-trading", "davincitradingbv", "davincitradinggroup"],
    "Virtu Financial": ["virtu", "virtufinancial", "virtu-financial", "virtufinancialinc"],
    "Qube Research & Technologies": ["qube-rt", "quberesearch", "quberesearchandtechnologies", "qrt", "qubert", "qube"],
    "D. E. Shaw": ["deshaw", "deshawgroup", "thedeshawgroup"],
    "Wintermute": ["wintermute", "wintermutetrading", "wintermute-trading"],
    "Marex": ["marex", "marexgroup", "marex-group"],
    "Mako Trading": ["mako", "makotrading", "makogroup", "makoglobal", "makoglobalinvestors"],
    "GSA Capital": ["gsacapital", "gsacapitalpartners", "gsacapitalpartnersllp", "gsa"],
    "Rokos Capital": ["rokos", "rokoscapital", "rokoscapitalmanagement"],
    "Marshall Wace": ["marshallwace", "marshall-wace", "mwam"],
    "Winton": ["winton", "wintoncapital", "wintongroup"],
    "Balyasny": ["balyasny", "balyasnyassetmanagement", "bam", "bamfunds"],
    "Eisler Capital": ["eisler", "eislercapital"],
    "Algebris": ["algebris", "algebrisinvestments"],
    "Natixis CIB": ["natixis", "natixiscib"],
    "Optiver EU": ["optiver", "optivereu", "optiverglobal"],
}


def checks(t):
    return [
        ("greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{t}/jobs", lambda d: len(d.get("jobs", []))),
        ("greenhouse-eu", f"https://boards-api.eu.greenhouse.io/v1/boards/{t}/jobs", lambda d: len(d.get("jobs", []))),
        ("lever", f"https://api.lever.co/v0/postings/{t}?mode=json", lambda d: len(d) if isinstance(d, list) else 0),
        ("lever-eu", f"https://api.eu.lever.co/v0/postings/{t}?mode=json", lambda d: len(d) if isinstance(d, list) else 0),
        ("ashby", f"https://api.ashbyhq.com/posting-api/job-board/{t}", lambda d: len(d.get("jobs", []))),
        ("workable", f"https://apply.workable.com/api/v1/widget/accounts/{t}", lambda d: len(d.get("jobs", []))),
        ("recruitee", f"https://{t}.recruitee.com/api/offers/", lambda d: len(d.get("offers", []))),
        ("smartrecruiters", f"https://api.smartrecruiters.com/v1/companies/{t}/postings?limit=100",
         lambda d: int(d.get("totalFound") or 0)),
        ("pinpoint", f"https://{t}.pinpointhq.com/postings.json", lambda d: len(d.get("data", []))),
    ]


def probe_one(args):
    firm, t, name, url, count = args
    try:
        r = session().get(url, timeout=20)
        if r.status_code == 200 and "json" in r.headers.get("content-type", ""):
            n = count(r.json())
            if n:
                return {"firm": firm, "adapter": name, "token": t, "jobs": n, "url": url}
    except Exception:
        pass
    return None


def main():
    tasks = [(f, t, n, u, c) for f, ts in CANDIDATES.items() for t in ts for n, u, c in checks(t)]
    with ThreadPoolExecutor(16) as ex:
        hits = [h for h in ex.map(probe_one, tasks) if h]
    for h in hits:
        print(f"{h['firm']:<30} {h['adapter']:<16} {h['token']:<28} jobs={h['jobs']}")
    out = Path(__file__).resolve().parent.parent / "discovery"
    out.mkdir(exist_ok=True)
    (out / "probe.json").write_text(json.dumps(hits, indent=1))


if __name__ == "__main__":
    main()
