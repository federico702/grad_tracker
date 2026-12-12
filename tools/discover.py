"""ATS fingerprinting.

Opens each firm's careers page in headless Chromium, records every network request and
link (following up to two "open roles / students / graduates" links), and reports which
job-board backend the firm runs: Greenhouse, Lever, Workday, Oracle, Eightfold, Avature,
Oleeo, Radancy, SmartRecruiters... plus any JSON API calls that look like job searches.

    python tools/discover.py                 # every firm in firms.yaml with a careers URL
    python tools/discover.py "Citadel,Optiver"
Writes discovery/report.json
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

import yaml
from playwright.async_api import async_playwright

ROOT = Path(__file__).resolve().parent.parent
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

PATTERNS = {
    "greenhouse": r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=|v1/boards/)?[\w-]+|boards-api(?:\.eu)?\.greenhouse\.io/v1/boards/[\w-]+|greenhouse\.io/embed/job_app\?for=[\w-]+",
    "lever": r"(?:jobs|api)(?:\.eu)?\.lever\.co/(?:v0/postings/)?[\w.-]+",
    "ashby": r"jobs\.ashbyhq\.com/[\w.%-]+|api\.ashbyhq\.com/posting-api/job-board/[\w.-]+",
    "workday": r"[\w-]+\.wd\d+\.myworkdayjobs\.com/(?:wday/cxs/[\w-]+/)?(?:[a-z]{2}-[A-Z]{2}/)?[\w-]+",
    "smartrecruiters": r"(?:jobs|careers)\.smartrecruiters\.com/[\w-]+|api\.smartrecruiters\.com/v1/companies/[\w-]+",
    "workable": r"apply\.workable\.com/(?:api/v\d/(?:widget/)?accounts/)?[\w-]+",
    "recruitee": r"[\w-]+\.recruitee\.com",
    "pinpoint": r"[\w-]+\.pinpointhq\.com",
    "personio": r"[\w-]+\.jobs\.personio\.(?:de|com)",
    "teamtailor": r"[\w-]+\.teamtailor\.com",
    "eightfold": r"[\w-]+\.eightfold\.ai(?:/api/apply/v2/jobs[^\s\"']*)?",
    "oracle": r"[\w-]+\.fa\.[\w.-]+\.oraclecloud\.com/(?:hcmUI/CandidateExperience/[a-z]{2}/sites/[\w-]+|hcmRestApi/resources/[\w.-]+/recruitingCEJobRequisitions[^\s\"']*)",
    "avature": r"[\w.-]+\.avature\.net[^\s\"']*|/careers/(?:SearchJobs|JobDetail)[^\s\"']*",
    "oleeo": r"[\w-]+\.tal\.net/[^\s\"']*",
    "successfactors": r"career\d*\.successfactors\.(?:eu|com)/[^\s\"']*|[\w.-]*jobs\.[\w.-]+/search/\?[^\s\"']*|rmkcdn\.successfactors\.com",
    "phenom": r"cdn\.phenompeople\.com|[\w.-]+/widgets\b|phenom",
    "radancy": r"/search-jobs/results[^\s\"']*|tbcdn\.talentbrew\.com|radancy",
    "icims": r"[\w-]+\.icims\.com",
    "taleo": r"[\w-]+\.taleo\.net[^\s\"']*",
    "jobvite": r"jobs\.jobvite\.com/[\w-]+",
    "bamboohr": r"[\w-]+\.bamboohr\.com",
    "breezy": r"[\w-]+\.breezy\.hr",
    "beamery": r"[\w.-]*beamery\.com[^\s\"']*",
    "graphql": r"[\w./-]*graphql[^\s\"']*",
}
RX = {k: re.compile(v, re.I) for k, v in PATTERNS.items()}
JOBISH = re.compile(r"job|career|position|vacanc|opening|requisition|posting|opportunit|graphql|search|roles?\b", re.I)
NOISE = re.compile(r"google|doubleclick|facebook|linkedin\.com/(?:li|px)|hotjar|onetrust|cookielaw|analytics|"
                   r"segment\.|optimizely|newrelic|sentry|clarity\.ms|fonts\.|gstatic|\.css|\.png|\.jpg|\.svg|"
                   r"\.woff|youtube|vimeo|cdn-cgi|recaptcha|bing\.com|twitter|tiktok|adsrvr|demdex|qualtrics", re.I)
FOLLOW = re.compile(r"open (?:roles|positions|opportunities|vacancies)|search (?:jobs|roles|opportunities)|"
                    r"view (?:all )?(?:jobs|roles|opportunities|openings)|current (?:vacancies|openings|opportunities)|"
                    r"job (?:openings|search|board)|all jobs|see (?:all )?(?:jobs|roles|openings)|students|graduates?|"
                    r"early careers?|campus|university|programmes?|programs?|internships?|explore (?:roles|jobs|opportunities)|"
                    r"apply|join us", re.I)
JOBLINK = re.compile(r"/(?:jobs?|careers?/(?:details?|job|position)|positions?|openings?|vacanc\w*|opportunit\w*|"
                     r"roles?|requisition|opp)/|gh_jid=|JobDetail|/job/", re.I)


async def probe(browser, firm, sem):
    async with sem:
        ctx = await browser.new_context(user_agent=UA, locale="en-GB", viewport={"width": 1366, "height": 900})
        page = await ctx.new_page()
        reqs, bodies, tasks = [], {}, []

        def on_req(r):
            reqs.append({"m": r.method, "u": r.url, "p": (r.post_data or "")[:3000], "t": r.resource_type})

        async def grab(resp):
            try:
                ct = (resp.headers or {}).get("content-type", "")
                if resp.request.resource_type in ("xhr", "fetch") and "json" in ct and JOBISH.search(resp.url) \
                        and not NOISE.search(resp.url):
                    b = await resp.text()
                    bodies[resp.url] = {"status": resp.status, "len": len(b), "snippet": b[:700]}
            except Exception:
                pass

        page.on("request", on_req)
        page.on("response", lambda r: tasks.append(asyncio.ensure_future(grab(r))))
        visited, links, err = [], [], ""

        async def visit(url):
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                await page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            for txt in ("Accept all", "Accept All", "Accept", "I agree", "Allow all", "OK"):
                try:
                    b = page.get_by_role("button", name=txt, exact=True)
                    if await b.count():
                        await b.first.click(timeout=1500)
                        break
                except Exception:
                    pass
            for _ in range(3):
                await page.mouse.wheel(0, 15000)
                await page.wait_for_timeout(700)
            visited.append(page.url)
            return await page.eval_on_selector_all(
                "a[href]", "els => els.map(e => [e.href, (e.innerText || e.getAttribute('aria-label') || '').trim().slice(0, 90)])")

        try:
            links = await visit(firm["careers"])
            hosts_ats = re.compile("|".join(PATTERNS[k] for k in ("greenhouse", "lever", "ashby", "workday", "oracle",
                                                                    "eightfold", "oleeo", "avature", "smartrecruiters")), re.I)
            follow = []
            for h, t in links:
                if h in follow or not h.startswith("http") or h.rstrip("/") == firm["careers"].rstrip("/"):
                    continue
                if hosts_ats.search(h) or FOLLOW.search(t or ""):
                    follow.append(h)
            for h in follow[:2]:
                try:
                    links += await visit(h)
                except Exception as e:
                    err += f" follow {h[:60]}: {str(e)[:80]}"
        except Exception as e:
            err = str(e)[:240]
        await asyncio.sleep(1.0)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await ctx.close()

        hay = [r["u"] for r in reqs] + [h for h, _ in links]
        found = {}
        for name, rx in RX.items():
            hits = sorted({m.group(0)[:160] for u in hay for m in [rx.search(u)] if m})
            if hits:
                found[name] = hits[:6]
        apis = []
        for r in reqs:
            if r["t"] in ("xhr", "fetch", "document") and JOBISH.search(r["u"]) and not NOISE.search(r["u"]):
                key = (r["m"], r["u"][:300])
                if key not in {(x["m"], x["u"]) for x in apis}:
                    apis.append({"m": r["m"], "u": r["u"][:1500], "p": r["p"][:3000], "t": r["t"]})
        joblinks = []
        for h, t in links:
            if JOBLINK.search(h) and h not in [x[0] for x in joblinks]:
                joblinks.append([h[:200], t[:80]])
        print(f"{firm['name']:<32} {', '.join(found) or '-':<40} {err[:60]}", flush=True)
        return {"firm": firm["name"], "careers": firm["careers"], "visited": visited, "ats": found,
                "apis": apis[:60], "json": dict(list(bodies.items())[:15]), "joblinks": joblinks[:30],
                "n_requests": len(reqs), "error": err}


async def main():
    cfg = yaml.safe_load((ROOT / "firms.yaml").read_text())
    firms = [f for f in cfg["firms"] if f.get("careers")]
    if len(sys.argv) > 1 and sys.argv[1].strip():
        want = {x.strip().lower() for x in sys.argv[1].split(",")}
        firms = [f for f in firms if f["name"].lower() in want]
    sem = asyncio.Semaphore(6)
    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--disable-blink-features=AutomationControlled", "--disable-http2"])
        report = await asyncio.gather(*(probe(browser, f, sem) for f in firms))
        await browser.close()
    out = ROOT / "discovery"
    out.mkdir(exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
