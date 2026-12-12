"""Source adapters.

Each adapter takes the source block from firms.yaml, a requests session and a context
object, and returns a list of Job. Adapters fetch everything a board exposes (or a
keyword-searched subset on very large bank boards); the Europe / graduate / function
filtering happens afterwards in classify.py, so an adapter never has to guess.

Context (ctx) provides:
  ctx.worth_detail(job) -> bool   cheap title check used before fetching detail pages
  ctx.render(url, src) -> str     HTML after JavaScript ran (headless Chromium)
  ctx.warn(msg)                   non-fatal problems, shown in the sources table
"""
from __future__ import annotations

import re
import threading
import time
from collections import defaultdict
from urllib.parse import quote, urljoin

from bs4 import BeautifulSoup

from .model import Job
from .util import (from_epoch, get_html, get_json, iso_date, post_json, text, uniq,
                   workday_posted)

REGISTRY: dict = {}


def adapter(fn):
    REGISTRY[fn.__name__] = fn
    return fn


def _join(*parts, sep=" / "):
    return sep.join(p for p in parts if p)


# --------------------------------------------------------------------------- Greenhouse
@adapter
def greenhouse(src, s, ctx):
    host = "boards-api.eu.greenhouse.io" if src.get("eu") else "boards-api.greenhouse.io"
    d, err = None, None
    for token in src.get("tokens") or [src["token"]]:   # `tokens`: candidates, first live board wins
        try:
            d = get_json(s, f"https://{host}/v1/boards/{token}/jobs", params={"content": "true"})
            break
        except Exception as e:
            err = e
    if d is None:
        raise err
    out = []
    for j in d.get("jobs", []):
        locs = [(j.get("location") or {}).get("name", "")]
        for o in j.get("offices") or []:
            locs += [o.get("name", ""), o.get("location") or ""]
        meta = " ".join(str(m.get("value")) for m in (j.get("metadata") or []) if m.get("value"))
        out.append(Job(
            title=j.get("title", ""), url=j.get("absolute_url", ""), ext_id=str(j.get("id", "")),
            locations=uniq(locs),
            department=", ".join(x.get("name", "") for x in (j.get("departments") or []) if x.get("name")),
            posted=iso_date(j.get("first_published") or j.get("updated_at")),
            description=(meta + " " + text(j.get("content"))).strip()))
    return out


# --------------------------------------------------------------------------- Lever
@adapter
def lever(src, s, ctx):
    host = "api.eu.lever.co" if src.get("eu") else "api.lever.co"
    d = get_json(s, f"https://{host}/v0/postings/{src['token']}", params={"mode": "json"})
    out = []
    for p in d:
        c = p.get("categories") or {}
        lists = " ".join(f"{x.get('text', '')} {text(x.get('content'))}" for x in p.get("lists") or [])
        out.append(Job(
            title=p.get("text", ""), url=p.get("hostedUrl", ""), ext_id=p.get("id", ""),
            locations=uniq(c.get("allLocations") or [c.get("location", "")]),
            department=_join(c.get("department"), c.get("team")),
            employment=c.get("commitment") or "", posted=from_epoch(p.get("createdAt")),
            description=f"{p.get('descriptionPlain') or ''} {lists} {p.get('additionalPlain') or ''}"[:6000]))
    return out


# --------------------------------------------------------------------------- Ashby
@adapter
def ashby(src, s, ctx):
    d = get_json(s, f"https://api.ashbyhq.com/posting-api/job-board/{src['token']}",
                 params={"includeCompensation": "false"})
    out = []
    for j in d.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location", "")] + [(x or {}).get("location", "") for x in j.get("secondaryLocations") or []]
        out.append(Job(
            title=j.get("title", ""), url=j.get("jobUrl") or j.get("applyUrl", ""), ext_id=j.get("id", ""),
            locations=uniq(locs), department=_join(j.get("department"), j.get("team")),
            employment=j.get("employmentType") or "", posted=iso_date(j.get("publishedAt")),
            description=(j.get("descriptionPlain") or "")[:6000]))
    return out


# --------------------------------------------------------------------------- Workday
def _wd_parts(src):
    if src.get("url"):
        m = re.match(r"https?://([\w.-]+\.myworkdayjobs\.com)/(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)", src["url"])
        if not m:
            raise ValueError(f"bad workday url {src['url']}")
        host, site = m.group(1), m.group(2)
        return host, src.get("tenant") or host.split(".")[0], site
    return src["host"], src["tenant"], src["site"]


_WD_LOCK = threading.Lock()             # one Workday request at a time, across all tenants
_WD_REFUSALS = [0]                      # circuit breaker: once Workday refuses this network, stop asking today


class WorkdayRefused(Exception):
    pass


def _wd_call(s, method, url, body=None):
    if _WD_REFUSALS[0] >= 2:
        raise WorkdayRefused("skipped: Workday refused automated access from this network earlier in the run")
    try:
        return _wd_try(s, method, url, body)
    except WorkdayRefused:
        _WD_REFUSALS[0] += 1
        raise


def _wd_try(s, method, url, body=None):
    for attempt in range(2):
        with _WD_LOCK:
            time.sleep(2.0)
            r = s.post(url, json=body, headers={"Content-Type": "application/json", "Accept": "application/json"},
                       timeout=45) if method == "POST" else s.get(url, headers={"Accept": "application/json"}, timeout=45)
        if r.status_code == 429:
            time.sleep(min(30, float(r.headers.get("Retry-After") or 0) or 20))
            continue
        r.raise_for_status()
        if "json" not in r.headers.get("content-type", ""):
            raise WorkdayRefused("Workday returned a non-JSON page (automated access refused from this network)")
        return r.json()
    raise WorkdayRefused("Workday rate limit (HTTP 429) persisted")


@adapter
def workday(src, s, ctx):
    """Workday CXS JSON API (used by many banks and funds)."""
    host, tenant, site = _wd_parts(src)
    base = f"https://{host}/wday/cxs/{tenant}/{site}"
    cap = int(src.get("max", 400))
    posts: dict = {}
    for q in src.get("search") or [""]:
        offset, total = 0, None
        while True:
            d = _wd_call(s, "POST", f"{base}/jobs", {"appliedFacets": src.get("facets", {}), "limit": 20,
                                                     "offset": offset, "searchText": q})
            batch = d.get("jobPostings") or []
            if total is None:
                total = int(d.get("total") or 0)
            for p in batch:
                if p.get("externalPath"):
                    posts.setdefault(p["externalPath"], p)
            offset += 20
            if not batch or offset >= total or offset >= cap:
                break
    out = []
    for path, p in posts.items():
        job = Job(title=p.get("title", ""), url=f"https://{host}/en-US/{site}{path}",
                  ext_id=(p.get("bulletFields") or [path])[0], locations=[p.get("locationsText", "")],
                  posted=workday_posted(p.get("postedOn", "")))
        if ctx.worth_detail(job):
            try:
                info = _wd_call(s, "GET", f"{base}{path}").get("jobPostingInfo", {})
                job.description = text(info.get("jobDescription"))
                job.locations = uniq([info.get("location", "")] + list(info.get("additionalLocations") or [])
                                     + [(info.get("country") or {}).get("descriptor", "")])
                job.employment = info.get("timeType") or ""
                job.posted = iso_date(info.get("startDate")) or job.posted
                job.url = info.get("externalUrl") or job.url
            except Exception as e:  # keep the summary row
                ctx.warn(f"detail failed: {str(e)[:80]}")
        out.append(job)
    return out


# --------------------------------------------------------------------------- SmartRecruiters
@adapter
def smartrecruiters(src, s, ctx):
    cid, out, offset = src["token"], [], 0
    while True:
        params = {"limit": 100, "offset": offset}
        if src.get("q"):
            params["q"] = src["q"]
        d = get_json(s, f"https://api.smartrecruiters.com/v1/companies/{cid}/postings", params=params)
        content = d.get("content") or []
        for p in content:
            loc = p.get("location") or {}
            labels = " ".join((p.get(k) or {}).get("label") or "" for k in ("experienceLevel", "function"))
            out.append(Job(
                title=p.get("name", ""), url=f"https://jobs.smartrecruiters.com/{cid}/{p.get('id')}",
                ext_id=str(p.get("id", "")),
                locations=[_join(loc.get("city"), loc.get("region"), (loc.get("country") or "").upper(), sep=", ")],
                department=(p.get("department") or {}).get("label") or "",
                employment=(p.get("typeOfEmployment") or {}).get("label") or "",
                posted=iso_date(p.get("releasedDate")), description=labels))
        offset += 100
        if not content or offset >= int(d.get("totalFound") or 0) or offset >= 3000:
            break
    return out


# --------------------------------------------------------------------------- Recruitee / Workable / Pinpoint / Personio
@adapter
def recruitee(src, s, ctx):
    d = get_json(s, f"https://{src['token']}.recruitee.com/api/offers/")
    out = []
    for o in d.get("offers", []):
        locs = [_join(o.get("city"), o.get("country"), sep=", ")]
        locs += [_join(x.get("city"), x.get("country"), sep=", ") for x in o.get("locations") or []]
        out.append(Job(
            title=o.get("title", ""), url=o.get("careers_url", ""), ext_id=str(o.get("id", "")),
            locations=uniq(locs), department=o.get("department") or "",
            employment=f"{o.get('employment_type_code') or ''} {o.get('experience_code') or ''}",
            posted=iso_date(o.get("published_at") or o.get("created_at")),
            description=text(f"{o.get('description') or ''} {o.get('requirements') or ''}")))
    return out


@adapter
def workable(src, s, ctx):
    d = get_json(s, f"https://apply.workable.com/api/v1/widget/accounts/{src['token']}",
                 params={"details": "true"})
    out = []
    for j in d.get("jobs", []):
        locs = [_join(x.get("city"), x.get("country"), sep=", ") for x in j.get("locations") or []]
        locs = locs or [_join(j.get("city"), j.get("country"), sep=", ")]
        out.append(Job(
            title=j.get("title", ""), url=j.get("url") or j.get("shortlink", ""), ext_id=j.get("shortcode", ""),
            locations=uniq(locs), department=j.get("department") or "",
            employment=f"{j.get('employment_type') or ''} {j.get('experience') or ''}",
            posted=iso_date(j.get("published_on") or j.get("created_at")),
            description=text(j.get("description"))))
    return out


@adapter
def pinpoint(src, s, ctx):
    d = get_json(s, f"https://{src['token']}.pinpointhq.com/postings.json")
    out = []
    for p in d.get("data", []):
        loc = p.get("location") or {}
        dept = p.get("department")
        out.append(Job(
            title=p.get("title", ""), url=p.get("url", ""), ext_id=str(p.get("id", "")),
            locations=uniq([loc.get("name", ""), loc.get("city", "")]),
            department=(dept or {}).get("name", "") if isinstance(dept, dict) else (dept or ""),
            employment=p.get("employment_type_text") or p.get("employment_type") or "",
            description=text(p.get("description"))))
    return out


@adapter
def personio(src, s, ctx):
    r = s.get(f"https://{src['token']}.jobs.personio.de/xml", params={"language": "en"}, timeout=45)
    r.raise_for_status()
    soup = BeautifulSoup(r.content, "xml")
    out = []
    for p in soup.find_all("position"):
        def g(tag):
            el = p.find(tag)
            return el.get_text(" ", strip=True) if el else ""
        pid = g("id")
        offices = [g("office")] + [o.get_text(strip=True) for o in p.find_all("additionalOffice")]
        out.append(Job(
            title=g("name"), url=f"https://{src['token']}.jobs.personio.de/job/{pid}", ext_id=pid,
            locations=uniq(offices), department=g("department"),
            employment=f"{g('employmentType')} {g('seniority')}", posted=iso_date(g("createdAt")),
            description=text(str(p.find("jobDescriptions") or ""))))
    return out


# --------------------------------------------------------------------------- Eightfold
@adapter
def eightfold(src, s, ctx):
    host, domain = src["host"], src["domain"]
    out: dict = {}
    for q in src.get("search") or ["graduate", "analyst", "intern"]:
        start = 0
        while True:
            d = get_json(s, f"https://{host}/api/apply/v2/jobs",
                         params={"domain": domain, "start": start, "num": 10, "query": q,
                                 "sort_by": "relevance", **src.get("params", {})})
            ps = d.get("positions") or []
            for p in ps:
                pid = str(p.get("id"))
                out.setdefault(pid, Job(
                    title=p.get("name", ""),
                    url=p.get("canonicalPositionUrl") or f"https://{host}/careers/job/{pid}",
                    ext_id=str(p.get("display_job_id") or p.get("ats_job_id") or pid),
                    locations=uniq(p.get("locations") or [p.get("location", "")]),
                    department=p.get("department") or "", posted=from_epoch(p.get("t_create")),
                    description=text(p.get("job_description") or "")))
            start += 10
            if not ps or start >= min(int(d.get("count") or 0), int(src.get("max", 300))):
                break
    return list(out.values())


# --------------------------------------------------------------------------- Oracle Recruiting Cloud
@adapter
def oracle(src, s, ctx):
    """Oracle HCM candidate-experience API (JPMorgan and others)."""
    host, site = src["host"], src["site"]
    out: dict = {}
    for kw in src.get("search") or ["graduate", "analyst", "intern"]:
        offset = 0
        while True:
            finder = (f"findReqs;siteNumber={site},facetsList=LOCATIONS;WORK_LOCATIONS;WORKPLACE_TYPES;"
                      f"TITLES;CATEGORIES;ORGANIZATIONS;POSTING_DATES;FLEX_FIELDS,limit=25,"
                      f'keyword="{kw}",sortBy=POSTING_DATES_DESC,offset={offset}')
            for k, v in (src.get("finder") or {}).items():
                finder += f",{k}={v}"
            url = (f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
                   f"&expand=requisitionList.secondaryLocations,flexFieldsFacet.values"
                   f"&finder={quote(finder, safe=';,=')}")
            items = get_json(s, url).get("items") or []
            if not items:
                break
            reqs = items[0].get("requisitionList") or []
            for q in reqs:
                rid = str(q.get("Id"))
                locs = [q.get("PrimaryLocation", "")] + [x.get("Name", "") for x in q.get("secondaryLocations") or []]
                out.setdefault(rid, Job(
                    title=q.get("Title", ""),
                    url=src.get("job_url", "https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{id}")
                    .format(host=host, site=site, id=rid),
                    ext_id=rid, locations=uniq(locs + [q.get("PrimaryLocationCountry", "")]),
                    department=q.get("JobFamily") or q.get("Organization") or "",
                    posted=iso_date(q.get("PostedDate")),
                    description=f"{q.get('ShortDescriptionStr') or ''} {q.get('ExternalQualificationsStr') or ''}"))
            offset += 25
            if not reqs or offset >= int(items[0].get("TotalJobsCount") or 0) or offset >= int(src.get("max", 400)):
                break
    return list(out.values())


# --------------------------------------------------------------------------- Radancy (TalentBrew) sites
def _loc_from_path(href):
    parts = href.split("/job/")[-1].split("/")
    return parts[0].replace("-", " ").title() if len(parts) > 2 else ""


@adapter
def radancy(src, s, ctx):
    host = src["host"]
    base = (src.get("base") or f"https://{host}").rstrip("/")
    out: dict = {}
    for kw in src.get("search") or ["graduate", "analyst", "intern"]:
        page, pages = 1, 1
        while page <= min(pages, 15):
            params = {"ActiveFacetID": 0, "CurrentPage": page, "RecordsPerPage": 100, "Distance": 50,
                      "RadiusUnitType": 0, "Keywords": kw, "Location": src.get("location", ""),
                      "ShowRadius": "False", "IsPagination": "False" if page == 1 else "True",
                      "FacetType": 0, "SearchResultsModuleName": "Search Results",
                      "SearchFiltersModuleName": "Search Filters", "SortCriteria": 0,
                      "SortDirection": 0, "SearchType": 5}
            d = get_json(s, f"{base}/search-jobs/results", params=params,
                         headers={"X-Requested-With": "XMLHttpRequest"})
            soup = BeautifulSoup(d.get("results") or "", "lxml")
            sec = soup.select_one("[data-total-pages]")
            if sec and str(sec.get("data-total-pages") or "").isdigit():
                pages = int(sec["data-total-pages"])
            n = 0
            for a in soup.select("a[href*='/job/']"):
                href = urljoin(f"https://{host}", a.get("href"))
                if href in out:
                    continue
                h = a.find(["h2", "h3"])
                box = a.find_parent("li") or a.parent
                loc_el = box.select_one("[class*='location']") if box else None
                out[href] = Job(title=(h or a).get_text(" ", strip=True), url=href,
                                ext_id=href.rstrip("/").split("/")[-1],
                                locations=[loc_el.get_text(" ", strip=True) if loc_el else _loc_from_path(href)])
                n += 1
            if n == 0:
                break
            page += 1
    return list(out.values())


# --------------------------------------------------------------------------- Oleeo (tal.net) grad-scheme boards
@adapter
def oleeo(src, s, ctx):
    out: dict = {}
    for url in src.get("urls") or [src["url"]]:
        soup = BeautifulSoup(get_html(s, url), "lxml")
        for a in soup.select("a[href*='/opp/']"):
            href = urljoin(url, a["href"]).split("?")[0]
            title = a.get_text(" ", strip=True)
            if len(title) < 4 or href in out:
                continue
            row = a.find_parent("tr") or a.find_parent("li") or a.parent
            rowtext = row.get_text(" | ", strip=True) if row else ""
            m = re.search(r"/opp/(\d+)", href)
            out[href] = Job(title=title, url=href, ext_id=m.group(1) if m else href,
                            locations=[rowtext.replace(title, "")[:300] or src.get("default_location", "")],
                            description=rowtext)
    return list(out.values())


# --------------------------------------------------------------------------- Avature career sites
@adapter
def avature(src, s, ctx):
    base, out, offset = src["url"], {}, 0
    step = int(src.get("page_size", 50))
    while offset < int(src.get("max", 800)):
        params = {"jobRecordsPerPage": step, "jobOffset": offset, **src.get("params", {})}
        soup = BeautifulSoup(get_html(s, base, params=params), "lxml")
        n = 0
        for a in soup.select("a[href*='JobDetail']"):
            href = urljoin(base, a["href"]).split("?")[0]
            title = a.get_text(" ", strip=True)
            if len(title) < 4 or href in out:
                continue
            box = a.find_parent(["article", "li"]) or a.parent
            loc_el = box.select_one("[class*='ocation']") if box else None
            slug = href.split("JobDetail/")[-1].rsplit("/", 1)[0].replace("-", " ") if "JobDetail/" in href else ""
            out[href] = Job(title=title, url=href, ext_id=href.rstrip("/").split("/")[-1].split("=")[-1],
                            locations=[src.get("loc") or (loc_el.get_text(" ", strip=True) if loc_el else slug)],
                            description=box.get_text(" ", strip=True)[:600] if box else "")
            n += 1
        if n == 0:
            break
        offset += n
    return list(out.values())


# --------------------------------------------------------------------------- generic listing pages
@adapter
def links(src, s, ctx):
    """Any listing page: collect anchors whose href matches `pattern`.

    Options: url / urls, pattern (regex on href), render (run JavaScript first),
    title_sel, loc_sel, loc (fixed location if the page is region-specific),
    exclude (regex on title)."""
    pat = re.compile(src.get("pattern", r"/(?:jobs?|careers?|positions?|openings?|vacanc\w*|opportunit\w*)/"), re.I)
    excl = re.compile(src["exclude"], re.I) if src.get("exclude") else None
    out: dict = {}
    for u in src.get("urls") or [src["url"]]:
        page = ctx.render(u, src) if src.get("render") else get_html(s, u)
        soup = BeautifulSoup(page, "lxml")
        for a in soup.find_all("a", href=True):
            href = urljoin(u, a["href"]).split("#")[0]
            if not pat.search(href) or href.rstrip("/") == u.rstrip("/") or href in out:
                continue
            t_el = a.select_one(src["title_sel"]) if src.get("title_sel") else None
            lines = [x.strip() for x in a.get_text("\n", strip=True).split("\n")
                     if x.strip() and not re.fullmatch(r"(?i)apply( now)?|learn more|view( job)?|read more|see more", x.strip())]
            title = (t_el or a.find(["h2", "h3", "h4"])).get_text(" ", strip=True) if (t_el or a.find(["h2", "h3", "h4"])) \
                else (lines[0] if lines else "")
            if not (6 <= len(title) <= 200) or (excl and excl.search(title)):
                continue
            box = a.find_parent(["li", "article", "tr"]) or a.parent
            loc = src.get("loc", "") or " ".join(lines[1:3])
            if not loc and src.get("loc_sel") and box:
                el = box.select_one(src["loc_sel"])
                loc = el.get_text(" ", strip=True) if el else ""
            if not loc and box:
                loc = box.get_text(" ", strip=True)[:300]
            slug = re.sub(r"[-_/]+", " ", href.split("://")[-1].split("/", 1)[-1])
            out[href] = Job(title=title, url=href, ext_id=href, locations=[loc, slug],
                            description=box.get_text(" ", strip=True)[:800] if box else "")
    return list(out.values())
