"""Entry point.

    python -m scraper.run                 # full run: scrape, classify, diff, write docs/, notify
    python -m scraper.run --only "Optiver,IMC Trading" --no-notify --no-write

Reads firms.yaml, writes docs/data.json + docs/roles.csv (served by GitHub Pages) and
data/state.json (first-seen dates, closed roles, programme-page history).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

import yaml

from . import custom  # noqa: F401  (registers custom adapters)
from . import notify
from . import watch as watchmod
from .adapters import REGISTRY
from .classify import (countries, deadline, europe_locations, functions, place_names,
                       programme_type, start_year, title_year, worth_detail)
from .render import Renderer
from .util import now_iso, session, today

ROOT = Path(__file__).resolve().parent.parent
DOCS, DATA = ROOT / "docs", ROOT / "data"
CORE = {"Trading", "Quant", "Macro & research"}
NON_EU = re.compile(r"new york|chicago|boston|san francisco|greenwich|stamford|miami|houston|dallas|toronto|montreal|"
                    r"tokyo|hong kong|singapore|sydney|melbourne|mumbai|bangalore|bengaluru|hyderabad|shanghai|"
                    r"beijing|shenzhen|seoul|dubai|abu dhabi|riyadh|doha|tel aviv|são paulo|sao paulo|mexico|"
                    r"\b(?:usa|united states|canada|india|china|japan|australia|apac|americas|amer|amrs)\b", re.I)


class Ctx:
    def __init__(self, firm, renderer=None):
        self.firm, self.renderer, self.warnings = firm, renderer, []

    def worth_detail(self, job):
        return worth_detail(job.title, self.firm.get("type", ""))

    def render(self, url, src):
        if not self.renderer:
            raise RuntimeError("render needs the main thread")
        return self.renderer.html(url, src)

    def warn(self, msg):
        if len(self.warnings) < 5:
            self.warnings.append(msg)


def run_source(firm, src, key, renderer=None):
    t0 = time.time()
    ctx = Ctx(firm, renderer)
    res = {"firm": firm["name"], "ft": firm.get("type", ""), "key": key, "adapter": src["adapter"]}
    if src.get("disabled"):              # a site that refuses automated access is not asked again
        return res | {"ok": False, "jobs": [], "error": f"disabled: {src['disabled']}", "ms": 0, "warn": []}
    try:
        jobs = REGISTRY[src["adapter"]](src, session(), ctx)
        res.update(ok=True, jobs=jobs)
    except Exception as e:  # one broken site must never sink the run
        res.update(ok=False, jobs=[], error=f"{type(e).__name__}: {str(e)[:220]}")
    res.update(ms=int((time.time() - t0) * 1000), warn=ctx.warnings)
    return res


def row_id(firm, job):
    return hashlib.sha1(f"{firm}|{job.ext_id or job.url}".encode()).hexdigest()[:12]


def to_row(firm, src, key, job):
    cs = countries(job.locations)
    if not cs and src.get("region") == "europe" and not NON_EU.search(" ".join(job.locations) + " " + job.title):
        cs = ["Europe"]
    if not cs:
        return None
    if NON_EU.search(job.title) and not countries([job.title]):
        return None          # "Graduate Researcher - New York" listed under a London office
    ptype = programme_type(job.title, job.employment, job.description)
    if not ptype:
        return None
    for rx in filter(None, [src.get("exclude"), firm.get("exclude")]):
        if re.search(rx, job.title, re.I):
            return None
    primary, tags = functions(job.title, job.department, firm.get("type", ""))
    eu = [l for l in (europe_locations(job.locations) or job.locations) if len(l) <= 60 and "|" not in l]
    if not eu:
        eu = [", ".join(place_names(job.locations)[:3])]
    return {
        "id": row_id(firm["name"], job), "firm": firm["name"], "ft": firm.get("type", ""),
        "title": " ".join(job.title.split()), "url": job.url,
        "loc": "; ".join(eu[:3]) or ", ".join(cs), "countries": cs,
        "type": ptype, "fn": primary, "tags": tags,
        "start": start_year(job.title, job.description, ptype), "ty": title_year(job.title),
        "deadline": deadline(job.description), "posted": job.posted, "src": key,
    }


def interesting(r):
    """Default view: graduate roles in trading/quant/macro whose title doesn't name another start year."""
    return r["type"] == "graduate" and r["fn"] in CORE and r.get("ty", "") in ("", "2027")


def load_json(p, default):
    try:
        return json.loads(p.read_text())
    except Exception:
        return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--no-notify", action="store_true")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--light", action="store_true",
                    help="fast run: JSON feeds only; browser-rendered sources and watch pages reuse the last full run")
    a = ap.parse_args()
    prev_out = load_json(DOCS / "data.json", {})

    cfg = yaml.safe_load((ROOT / "firms.yaml").read_text())
    firms = cfg["firms"]
    all_firms = {f["name"] for f in firms}
    if a.only:
        want = {x.strip().lower() for x in a.only.split(",")}
        firms = [f for f in firms if f["name"].lower() in want]

    plain, rendered, skipped = [], [], set()
    for f in firms:
        for i, src in enumerate(f.get("sources") or []):
            key = f"{f['name']}#{i}"
            if a.light and src.get("render"):
                skipped.add(key)
                continue
            (rendered if src.get("render") else plain).append((f, src, key))

    results = []
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(run_source, f, src, key) for f, src, key in plain]
        for fut in as_completed(futs):
            results.append(fut.result())
    renderer = Renderer()
    try:
        for f, src, key in rendered:
            results.append(run_source(f, src, key, renderer))

        state = load_json(DATA / "state.json", {"jobs": {}, "watch": {}})
        first_run = not state["jobs"]
        baseline = state.get("baseline") or (min((p.get("first_seen", today()) for p in state["jobs"].values()), default=today()))
        prev_watch = state.get("watch", {})
        watch_rows = list(prev_out.get("watch", [])) if a.light else []
        for f in ([] if a.light else firms):
            for w in f.get("watch") or []:
                w = w if isinstance(w, dict) else {"url": w}
                base = {"firm": f["name"], "ft": f.get("type", ""), "url": w["url"],
                        "label": w.get("label") or "Programme page", "checked": today()}
                p = prev_watch.get(w["url"], {})
                try:
                    r = watchmod.check(w["url"], session(), renderer.html if w.get("render") else None,
                                       w.get("selector"))
                    base.update(r, ok=True,
                                changed=p.get("changed") if p.get("hash") == r["hash"] else today(),
                                status_since=p.get("status_since") if p.get("status") == r["status"] else today(),
                                prev_status=p.get("status", ""))
                except Exception as e:
                    base.update({k: p.get(k) for k in ("status", "snippet", "changed", "status_since", "hash", "years")},
                                ok=False, error=f"{type(e).__name__}: {str(e)[:160]}")
                watch_rows.append(base)
    finally:
        renderer.close()

    # ---------------------------------------------------------------- classify
    by_firm = {f["name"]: f for f in firms}
    rows, health = {}, []
    for res in sorted(results, key=lambda r: r["key"]):
        f = by_firm[res["firm"]]
        src = f["sources"][int(res["key"].rsplit("#", 1)[1])]
        kept = 0
        for job in res["jobs"]:
            if not job.title or not job.url:
                continue
            r = to_row(f, src, res["key"], job)
            if r and r["id"] not in rows:
                rows[r["id"]] = r
                kept += 1
        health.append({k: res.get(k) for k in ("firm", "ft", "key", "adapter", "ok", "error", "ms", "warn")}
                      | {"found": len(res["jobs"]), "kept": kept, "checked": now_iso()})
    health += [h for h in prev_out.get("sources", []) if h.get("key") in skipped]

    # ---------------------------------------------------------------- diff against state
    t = today()
    ok_keys = {r["key"] for r in results if r["ok"]}
    prev = state["jobs"]
    for rid_, r in rows.items():
        p = prev.get(rid_)
        r["first_seen"] = p["first_seen"] if (p and not p.get("closed")) else t
        r["last_seen"] = t
    stale_cut = (date.today() - timedelta(days=14)).isoformat()
    for rid_, p in prev.items():
        if rid_ in rows or p.get("closed") or p.get("firm") not in all_firms:
            continue
        if p.get("firm") not in by_firm or p.get("src") in skipped:   # not part of this run: keep untouched
            rows[rid_] = p
        elif p.get("src") not in ok_keys and p.get("last_seen", t) >= stale_cut:
            rows[rid_] = p | {"stale": True}       # its source failed today: keep it listed
    closed = {rid_: p | {"closed": p.get("closed") or t} for rid_, p in prev.items()
              if rid_ not in rows and p.get("firm") in all_firms}
    cutoff = (date.today() - timedelta(days=45)).isoformat()
    closed = {k: v for k, v in closed.items() if v["closed"] >= cutoff}

    new_rows = [r for k, r in rows.items() if k not in prev or prev[k].get("closed")]
    opened = [] if a.light else [w for w in watch_rows if w.get("ok") and w.get("status") == "open" and w.get("prev_status") not in ("open", None, "")]
    week_ago = max((date.today() - timedelta(days=7)).isoformat(), (date.fromisoformat(baseline) + timedelta(days=1)).isoformat())
    jobs = sorted(rows.values(), key=lambda r: (r["first_seen"], r["firm"]), reverse=True)

    out = {
        "generated": now_iso(), "baseline": baseline,
        "stats": {"open": len(jobs), "focus": sum(interesting(r) for r in jobs),
                  "new7": sum(r["first_seen"] >= week_ago and interesting(r) for r in jobs),
                  "firms": sum(bool(f.get("sources") or f.get("watch")) for f in firms), "sources_ok": sum(h["ok"] for h in health), "sources": len(health)},
        "jobs": jobs,
        "closed": sorted(closed.values(), key=lambda r: r["closed"], reverse=True),
        "watch": watch_rows,
        "sources": sorted(health, key=lambda h: (h["ok"], h["firm"])),
        "firms": [{"name": f["name"], "type": f.get("type", ""), "careers": f.get("careers", "")}
                  for f in firms if f.get("sources") or f.get("watch")],
    }
    print(json.dumps(out["stats"]), f"| new: {len(new_rows)}")
    for h in out["sources"]:
        print(("OK  " if h["ok"] else "ERR ") + f"{h['firm']:<32} {h['adapter']:<15} found={h['found']:<5} kept={h['kept']:<4} "
              + (h.get("error") or "") + (" | " + "; ".join(h["warn"]) if h.get("warn") else ""))
    if a.no_write:
        for r in jobs[:400]:
            print(f"  {r['firm']:<28} {r['type']:<10} {r['fn']:<16} {r['start'] or '-':<5} {r['loc'][:30]:<30} {r['title'][:90]}")
        return

    DOCS.mkdir(exist_ok=True)
    DATA.mkdir(exist_ok=True)
    (DOCS / "data.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    with open(DOCS / "roles.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["first_seen", "firm", "firm_type", "title", "type", "function", "start", "location", "deadline", "url"])
        for r in jobs:
            w.writerow([r["first_seen"], r["firm"], r["ft"], r["title"], r["type"], r["fn"], r["start"], r["loc"], r["deadline"], r["url"]])
    state = {"baseline": baseline, "jobs": {k: v for k, v in rows.items()} | closed,
             "watch": {w["url"]: {k: w.get(k) for k in ("hash", "status", "changed", "status_since")} for w in watch_rows}}
    (DATA / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=0))

    if not a.no_notify and not first_run:
        focus_new = [r for r in new_rows if interesting(r)]
        if focus_new or opened:
            title, body = notify.digest(focus_new, opened)
            notify.github_issue(title, body)
            try:
                notify.email(title, body)
            except Exception as e:
                print("email failed:", e)


if __name__ == "__main__":
    main()
