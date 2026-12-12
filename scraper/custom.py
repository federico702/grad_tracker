"""Adapters for firms with their own careers backend, or less common platforms
(Phenom, Jibe, Beesite, SuccessFactors RMK, Talentsoft) plus a few bespoke sites."""
from __future__ import annotations

import json
import re
from urllib.parse import unquote, urljoin

from bs4 import BeautifulSoup

from .adapters import adapter
from .model import Job
from .util import RobotsDisallowed, from_epoch, get_html, get_json, iso_date, post_json, robots_ok, text, uniq

JS_CITY = {"LDN": "London", "AMS": "Amsterdam", "NYC": "New York", "HKG": "Hong Kong",
           "SGP": "Singapore", "CHI": "Chicago"}


def _slug(t):
    return re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-")


# --------------------------------------------------------------------------- Jane Street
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


# --------------------------------------------------------------------------- Jibe (iCIMS career sites, e.g. SIG)
@adapter
def jibe(src, s, ctx):
    host, out, page = src["host"], {}, 1
    try:   # the site opens a visitor session before it lists jobs
        s.get(f"https://{host}/jobs", timeout=30)
        s.get(f"https://{host}/api/jasession", params={"context": "login"}, timeout=30)
    except Exception:
        pass
    while page <= 40:
        d = get_json(s, f"https://{host}/api/jobs", params={"page": page, "sortBy": "relevance",
                                                            "descending": "false", "internal": "false"})
        jobs = d.get("jobs") or []
        n_before = len(out)
        for item in jobs:
            j = item.get("data") or item
            slug = str(j.get("slug") or j.get("req_id") or "")
            if not slug or slug in out:
                continue
            locs = [j.get("full_location") or "", j.get("location_name") or "",
                    ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)]
            for extra in j.get("additional_locations") or []:
                locs.append(extra if isinstance(extra, str) else ", ".join(str(v) for v in extra.values() if v))
            cats = " / ".join(c.get("name", "") for c in j.get("categories") or [] if isinstance(c, dict))
            out[slug] = Job(title=j.get("title", ""), url=f"https://{host}/jobs/{slug}?lang=en-us", ext_id=slug,
                            locations=uniq(locs), department=cats,
                            employment=str(j.get("employment_type") or ""), posted=iso_date(j.get("posted_date")),
                            description=text(j.get("description")))
        if not jobs or len(out) == n_before:
            break
        page += 1
    return list(out.values())


# --------------------------------------------------------------------------- Phenom People sites
@adapter
def phenom(src, s, ctx):
    """Phenom 'widgets' API. src: host, refNum, lang (en_gb), country (gb), path (gb/en), search: [keywords]."""
    host, out, size = src["host"], {}, 50
    lang, cc = src.get("lang", "en_gb"), src.get("country", "gb")
    path = src.get("path", f"{cc}/{lang.split('_')[0]}")
    for kw in src.get("search") or [""]:
        start = 0
        while start < int(src.get("max", 1500)):
            body = {"lang": lang, "deviceType": "desktop", "country": cc, "pageName": "search-results",
                    "ddoKey": "refineSearch", "sortBy": "", "subsearch": "", "from": start, "jobs": True,
                    "counts": True, "all_fields": ["category", "country", "state", "city", "type"], "size": size,
                    "clearAll": False, "jdsource": "facets", "isSliderEnable": False,
                    "pageId": src.get("pageId", "page20"), "siteType": "external", "keywords": kw,
                    "global": True, "selected_fields": src.get("filters", {}), "locationData": {},
                    "refNum": src["refNum"]}
            d = post_json(s, f"https://{host}/widgets", body).get("refineSearch") or {}
            jobs = ((d.get("data") or {}).get("jobs")) or []
            for j in jobs:
                jid = str(j.get("jobId") or j.get("reqId") or j.get("jobSeqNo"))
                locs = [j.get("location") or "", ", ".join(x for x in (j.get("city"), j.get("country")) if x)]
                locs += [m.get("location", "") if isinstance(m, dict) else str(m) for m in j.get("multi_location") or []]
                out.setdefault(jid, Job(
                    title=j.get("title", ""), url=f"https://{host}/{path}/job/{jid}/{_slug(j.get('title', ''))}",
                    ext_id=jid, locations=uniq(locs), department=j.get("category") or "",
                    employment=j.get("type") or "", posted=iso_date(j.get("postedDate") or j.get("dateCreated")),
                    description=text(j.get("descriptionTeaser") or j.get("description") or "")))
            start += size
            if not jobs or start >= int(d.get("totalHits") or 0):
                break
    return list(out.values())


# --------------------------------------------------------------------------- Beesite / HR-XML search APIs (Deutsche Bank, Commerzbank)
_BEE_FIELDS = ["PositionID", "PositionTitle", "PositionURI", "PositionLocation.CountryName",
               "PositionLocation.CityName", "PublicationStartDate", "CareerLevel.Name", "JobCategory.Name",
               "PositionHiringYear", "PositionOfferingType.Name", "PositionSchedule.Name",
               "PositionFormattedDescription.Content"]


def _names(v, key="Name"):
    if isinstance(v, list):
        return " ".join(str(x.get(key, "")) if isinstance(x, dict) else str(x) for x in v)
    return str(v or "")


@adapter
def beesite(src, s, ctx):
    url, out, first, step = src["url"], {}, 1, 100
    while first <= int(src.get("max", 2000)):
        payload = {"LanguageCode": src.get("lang", "en"),
                   "SearchParameters": {"FirstItem": first, "CountItem": step, "MatchedObjectDescriptor": _BEE_FIELDS,
                                        "Sort": [{"Criterion": "PublicationStartDate", "Direction": "DESC"}]},
                   "SearchCriteria": src.get("criteria", [])}
        if src.get("method") == "post":
            d = post_json(s, url, payload)
        else:
            d = get_json(s, url, params={"data": json.dumps(payload, separators=(",", ":"))})
        res = d.get("SearchResult") or {}
        items = res.get("SearchResultItems") or []
        for it in items:
            m = it.get("MatchedObjectDescriptor") or {}
            pid = str(m.get("PositionID") or it.get("MatchedObjectId"))
            locs = [", ".join(x for x in (l.get("CityName"), l.get("CountryName")) if x)
                    for l in m.get("PositionLocation") or [] if isinstance(l, dict)]
            posted = m.get("PublicationStartDate") or ((m.get("PublicationChannel") or [{}])[0] or {}).get("StartDate")
            level = f"{_names(m.get('CareerLevel'))} {_names(m.get('PositionOfferingType'))}"
            if re.search(r"intern|praktik|werkstud|student|stage", level, re.I):
                emp = "Intern"
            elif re.search(r"graduate programme|absolvent|trainee", level, re.I) and not re.search(r"professional|erfahren|experienced", level, re.I):
                emp = "Graduate programme"
            else:
                emp = ""          # career-level labels like "career starters & professionals" are not a signal
            out.setdefault(pid, Job(
                title=m.get("PositionTitle", ""), url=m.get("PositionURI") or src.get("job_url", "").format(id=pid),
                ext_id=pid, locations=uniq(locs),
                department=f"{_names(m.get('JobCategory'))} {_names(m.get('CareerLevel'))}".strip(),
                employment=emp,
                posted=iso_date(posted),
                description=text(_names(m.get("PositionFormattedDescription"), "Content"))))
        first += step
        if not items or first > int(res.get("SearchResultCountAll") or 0):
            break
    return list(out.values())


# --------------------------------------------------------------------------- SAP SuccessFactors Recruiting Marketing (RMK) sites
@adapter
def rmk(src, s, ctx):
    base, out = src["base"].rstrip("/"), {}
    for kw in src.get("search") or [""]:
        row = 0
        while row < int(src.get("max", 500)):
            soup = BeautifulSoup(get_html(s, f"{base}/search/", params={
                "q": kw, "sortColumn": "referencedate", "sortDirection": "desc", "startrow": row}), "lxml")
            n = 0
            for a in soup.select("a.jobTitle-link, a[class*='jobTitle']"):
                href = urljoin(base + "/", a.get("href", ""))
                if href in out:
                    continue
                tr = a.find_parent("tr") or a.find_parent("li") or a.parent
                loc_el = tr.select_one(".jobLocation, [class*='jobLocation'], [class*='location']") if tr else None
                row = tr.get_text(" ", strip=True).replace(a.get_text(" ", strip=True), "")[:300] if tr else ""
                date_el = tr.select_one(".jobDate, [class*='jobDate']") if tr else None
                out[href] = Job(title=a.get_text(" ", strip=True), url=href,
                                ext_id=href.rstrip("/").split("/")[-1],
                                locations=[loc_el.get_text(" ", strip=True) if loc_el else "", row,
                                           re.sub(r"[-_/]+", " ", href.split("/job/")[-1])],
                                posted=date_el.get_text(" ", strip=True) if date_el else "")
                n += 1
            if n == 0:
                break
            row += 25
    for j in out.values():   # "12 Dec 2026" style dates -> keep only ISO
        j.posted = iso_date(j.posted)
    return list(out.values())


# --------------------------------------------------------------------------- Talentsoft career sites (CA-CIB, Amundi)
@adapter
def talentsoft(src, s, ctx):
    base, out = src["base"].rstrip("/"), {}
    r = s.get(f"{base}/handlers/offerRss.ashx", params={"LCID": src.get("lcid", 2057)}, timeout=45)
    r.raise_for_status()
    soup = BeautifulSoup(r.content, "xml")
    for it in soup.find_all("item"):
        link = it.link.get_text(strip=True) if it.link else ""
        desc = text(it.description.get_text() if it.description else "")
        cats = " ".join(c.get_text(" ", strip=True) for c in it.find_all("category"))
        out[link] = Job(title=it.title.get_text(" ", strip=True) if it.title else "", url=link, ext_id=link,
                        locations=[f"{cats} {desc[:300]}"], description=desc)
    return list(out.values())


# --------------------------------------------------------------------------- AQR (Elastic App Search behind careers.aqr.com)
@adapter
def aqr(src, s, ctx):
    s.get("https://careers.aqr.com/sanctum/csrf-cookie", timeout=30)
    tok = unquote(s.cookies.get("XSRF-TOKEN", ""))
    fields = ["title", "location", "url", "category", "country_filter", "city_filter", "job_type"]
    out, page = [], 1
    while page <= 10:
        body = {"query": "", "page": {"current": page, "size": 100},
                "result_fields": {f: {"raw": {}} for f in fields} | {"content": {"snippet": {"fallback": True}}}}
        d = post_json(s, "https://careers.aqr.com/api/appSearch", body,
                      headers={"X-XSRF-TOKEN": tok, "X-Requested-With": "XMLHttpRequest"})
        res = d.get("results") or []
        if res and out and ((res[0].get("url") or {}).get("raw") or "") == out[0].ext_id:
            break
        for r in res:
            g = lambda k: ((r.get(k) or {}).get("raw") or "")
            out.append(Job(title=g("title"), url=urljoin("https://careers.aqr.com/", g("url")), ext_id=str(g("url")),
                           locations=[f"{g('location')}, {g('country_filter')}"], department=g("category"),
                           description=((r.get("content") or {}).get("snippet") or "") + " " + g("category")))
        if page >= int(((d.get("meta") or {}).get("page") or {}).get("total_pages") or 1):
            break
        page += 1
    return out


# --------------------------------------------------------------------------- Goldman Sachs (higher.gs.com campus roles)
def _find_roles(obj):
    if isinstance(obj, dict):
        if "roleId" in obj and "jobTitle" in obj:
            yield obj
        for v in obj.values():
            yield from _find_roles(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _find_roles(v)


@adapter
def goldman(src, s, ctx):
    out: dict = {}
    for page in range(1, int(src.get("pages", 60)) + 1):
        url = f"https://higher.gs.com/campus?page={page}&sort=RELEVANCE"
        html_ = get_html(s, url)
        roles = []
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html_, re.S)
        if m:
            roles = list(_find_roles(json.loads(m.group(1))))
        if not roles and getattr(ctx, "renderer", None):
            html_ = ctx.render(url, {"wait_for": "a[href*='/roles/']", "scrolls": 2})
        new = 0
        for r in roles:
            rid = str(r["roleId"]).split("_")[0]
            if rid in out:
                continue
            locs = [", ".join(x for x in (l.get("city"), l.get("state"), l.get("country")) if x)
                    for l in r.get("locations") or [] if isinstance(l, dict)]
            parts = [p.strip() for p in r.get("jobTitle", "").split("|")]
            out[rid] = Job(title=r.get("jobTitle", ""), url=f"https://higher.gs.com/roles/{rid}", ext_id=rid,
                           locations=uniq(locs + parts[1:3]), department=r.get("division") or (parts[3] if len(parts) > 3 else ""),
                           employment=r.get("corporateTitle") or "", description=r.get("corporateTitle") or "")
            new += 1
        if not roles:
            soup = BeautifulSoup(html_, "lxml")
            for a in soup.select("a[href*='/roles/']"):
                rid = re.search(r"/roles/(\d+)", a["href"])
                if not rid or rid.group(1) in out:
                    continue
                t = a.get_text(" ", strip=True)
                t = re.sub(r"^(?:Coming \w+ \d{4}\s*)", "", t)
                parts = [p.strip() for p in t.split("|")]
                out[rid.group(1)] = Job(title=t, url=f"https://higher.gs.com/roles/{rid.group(1)}", ext_id=rid.group(1),
                                        locations=parts[1:3], department=parts[3] if len(parts) > 3 else "")
                new += 1
        if new == 0:
            break
    return list(out.values())


# --------------------------------------------------------------------------- Citadel / Citadel Securities
_NEXT_SEL = ["a.next", "button.next", "[aria-label='Next']", "[aria-label='Next page']", "[aria-label='next']",
             ".pagination__next", "li.next > a", "a[rel='next']", "button[class*='next']", "a[class*='next']"]


@adapter
def citadel(src, s, ctx):
    """Listing is filtered client-side; tick 'New Graduates' / 'Internships' and walk the pages."""
    if not robots_ok(src["url"]):
        raise RobotsDisallowed(f"robots.txt disallows {src['url']}")
    page, close = ctx.renderer.new_page()
    out: dict = {}
    try:
        for label, emp in (("New Graduates", "New Grad"), ("Internships", "Internship")):
            page.goto(src["url"], wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            ok = False
            for opener in ("Experience Level", "Experience", "Filter", "Filters"):
                try:
                    page.get_by_text(opener, exact=True).first.click(timeout=2500)
                    page.wait_for_timeout(800)
                except Exception:
                    pass
                try:
                    page.get_by_text(label, exact=True).first.click(timeout=2500, force=True)
                    page.wait_for_timeout(3000)
                    ok = True
                    break
                except Exception:
                    continue
            if not ok:
                el = page.query_selector(f"text={label}")
                ctx.warn(f"filter '{label}' not clickable; html: " + ((el.evaluate("e => e.parentElement.outerHTML") or "")[:220] if el else "absent"))
                emp = ""   # walk the unfiltered list; titles decide
            seen_page = set()
            for n in range(2, 14):
                hrefs = []
                for a in page.query_selector_all("a[href*='/careers/details/']"):
                    href = urljoin(src["url"], a.get_attribute("href") or "")
                    lines = [x.strip() for x in (a.inner_text() or "").split("\n")
                             if x.strip() and x.strip().lower() not in ("apply now", "apply")]
                    hrefs.append(href)
                    if href not in out and lines:
                        out[href] = Job(title=lines[0], url=href, ext_id=href.rstrip("/").split("/")[-1],
                                        locations=[" ".join(lines[1:3])], employment=emp)
                key = tuple(hrefs)
                if not hrefs or key in seen_page:
                    break
                seen_page.add(key)
                clicked = False
                for sel in _NEXT_SEL:
                    loc = page.locator(sel).first
                    if loc.count() and loc.is_visible():
                        loc.click()
                        clicked = True
                        break
                if not clicked:
                    num = page.get_by_role("button", name=str(n), exact=True)
                    if not num.count():
                        num = page.get_by_role("link", name=str(n), exact=True)
                    if num.count():
                        num.first.click()
                        clicked = True
                if not clicked:
                    break
                page.wait_for_timeout(2500)
        if not out:
            pag = page.query_selector("[class*='pagination'], nav[aria-label*='agination']")
            ctx.warn("no roles; pagination html: " + ((pag.inner_html()[:200]) if pag else "none"))
    finally:
        close()
    return list(out.values())
