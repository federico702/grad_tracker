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
    # firms not (yet) in firms.yaml: prop shops, hedge funds, macro/quant managers with European offices
    "Chicago Trading Company": ["chicagotradingcampus", "ctccampusboard", "chicagotradingcompany"],
    "Akuna Capital": ["akunacapital"], "Old Mission": ["oldmissioncapital", "oldmission"],
    "Eagle Seven": ["eagleseven"], "Liquid Capital": ["liquidcapital", "liquidcapitalgroup"],
    "Belvedere Trading": ["belvederetrading"], "Peak6": ["peak6"], "Geneva Trading": ["genevatrading"],
    "Headlands Technologies": ["headlandstech", "headlands"], "Vatic Labs": ["vaticlabs", "vatic"],
    "Radix Trading": ["radixtrading"], "Sun Trading": ["suntrading"], "Volant Trading": ["volanttrading"],
    "Wolverine Trading": ["wolverinetrading"], "Simplex": ["simplextrading"], "Hudson Bay Capital": ["hudsonbaycapital"],
    "Optiver EU": ["optiver", "optivereu"], "All Options": ["alloptions"], "Saen Options": ["saenoptions"],
    "Nikko Asset Management": ["nikkoam"], "Kepos Capital": ["keposcapital"], "Arrowstreet": ["arrowstreetcapital", "arrowstreet"],
    "Verition": ["verition", "veritionfund"], "Davidson Kempner": ["davidsonkempner"], "Sculptor": ["sculptor"],
    "Elliott": ["elliottmanagement"], "BlueCrest": ["bluecrest", "bluecrestcapital"], "LMR Partners": ["lmrpartners"],
    "Alphadyne": ["alphadyne"], "Eisler Capital": ["eislercapital", "eisler"], "Florin Court": ["florincourt"],
    "Fulcrum": ["fulcrumassetmanagement", "fulcrum"], "Cheyne Capital": ["cheynecapital"], "Aspect Capital": ["aspectcapital"],
    "Lynx Asset Management": ["lynxam", "lynx"], "Garda Capital": ["gardacp", "gardacapital"], "Pharo": ["pharo"],
    "Kirkoswald": ["kirkoswald"], "Trium Capital": ["trium", "triumcapital"], "Rokos Capital": ["rokos", "rokoscapital"],
    "Marshall Wace": ["marshallwace", "mwam"], "Balyasny": ["balyasny", "balyasnyassetmanagement", "bamfunds"],
    "D. E. Shaw": ["deshaw", "deshawgroup"], "Da Vinci Trading": ["davinci", "davincitrading", "davinci-trading"],
    "Marex": ["marex", "marexgroup"], "TP ICAP": ["tpicap"], "Tradeweb": ["tradeweb"], "MarketAxess": ["marketaxess"],
    "Euronext": ["euronext"], "LSEG": ["lseg"], "Bloomberg": ["bloomberg"], "Hudson River Trading": ["wehrtyou"],
    "Tower Research": ["towerresearchcapital"], "Qube RT": ["quberesearchandtechnologies"], "Millennium": ["mlp", "millennium"],
    "Citadel": ["citadel", "citadelsecurities"], "Two Sigma": ["twosigma"], "Jane Street": ["janestreet"],
    "Man Group": ["mangroup"], "Winton": ["winton"], "Capstone": ["capstoneinvestmentadvisors", "capstone"],
    "Systematica": ["systematica"], "Quantlab": ["quantlab"], "Graviton": ["gravitonresearchcapital"],
    "Jump Trading": ["jumptrading"], "Maven": ["mavensecuritiesholdingltd"], "Mako": ["mako"],
    "Wintermute": ["wintermute-trading"], "GSR": ["gsr", "gsrmarkets"], "Keyrock": ["keyrock"], "B2C2": ["b2c2"],
    "Flow Traders": ["flowtraders"], "Virtu": ["virtu"], "Hutchin Hill": ["hutchinhill"], "Brevan Howard": ["brevanhoward"],
    "Ruffer": ["ruffer"], "Pictet": ["pictet"], "Lombard Odier": ["lombardodier"], "Algebris": ["algebris"],
    "Pimco": ["pimco"], "Robeco": ["robeco"], "Allianz Global Investors": ["allianzgi"], "Nordea": ["nordea"],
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


def known_boards():
    """(adapter-family, token) pairs already configured in firms.yaml."""
    import yaml
    cfg = yaml.safe_load((Path(__file__).resolve().parent.parent / "firms.yaml").read_text())
    out = set()
    for f in cfg["firms"]:
        for src in f.get("sources") or []:
            for t in src.get("tokens") or [src.get("token")]:
                if t:
                    out.add((src["adapter"], t))
    return out


def main():
    tasks = [(f, t, n, u, c) for f, ts in CANDIDATES.items() for t in ts for n, u, c in checks(t)]
    with ThreadPoolExecutor(16) as ex:
        hits = [h for h in ex.map(probe_one, tasks) if h]
    for h in hits:
        print(f"{h['firm']:<30} {h['adapter']:<16} {h['token']:<28} jobs={h['jobs']}")
    out = Path(__file__).resolve().parent.parent / "discovery"
    out.mkdir(exist_ok=True)
    (out / "probe.json").write_text(json.dumps(hits, indent=1))
    known = known_boards()
    new = [h for h in hits if (h["adapter"].replace("-eu", ""), h["token"]) not in known]
    (out / "new_boards.json").write_text(json.dumps(new, indent=1))
    if new and "--issue" in sys.argv:
        import os, requests
        repo, tok = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
        if repo and tok:
            body = "Job boards found that firms.yaml doesn't track yet. Check each one, then add it as a source:\n\n" + \
                "\n".join(f"- **{h['firm']}**: `{{adapter: {h['adapter'].replace('-eu', '')}, token: {h['token']}}}` ({h['jobs']} jobs)" for h in new)
            requests.post(f"https://api.github.com/repos/{repo}/issues", timeout=30,
                          headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"},
                          json={"title": f"{len(new)} new job boards to review", "body": body, "labels": ["new-firms"]})


if __name__ == "__main__":
    main()
