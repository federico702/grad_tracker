"""Turn raw postings into tracker rows.

Decides, per posting:
  * is it in Europe?                       -> countries()
  * is it an early-careers role, and which kind (graduate / internship / insight)?
  * what function (Trading, Quant, Macro & research, Tech, Other)?
  * start year (2027 ...) and application deadline, when the text says so.
"""
from __future__ import annotations

import re
from datetime import date

# ----------------------------------------------------------------------------- locations
_EU = {
    "United Kingdom": r"london|city of london|canary wharf|edinburgh|glasgow|manchester|birmingham|leeds|bristol|"
                      r"belfast|cardiff|cambridge|oxford|reading|bournemouth|northampton|knutsford|sheffield|"
                      r"nottingham|liverpool|newcastle|leicester|brighton|milton keynes|swindon|guildford|"
                      r"winchester|aberdeen|halifax|peterborough|poole|ipswich|coventry|chester|"
                      r"united kingdom|great britain|england|scotland|wales|uk|gb|gbr|ldn",
    "Ireland": r"dublin|cork|galway|limerick|kilkenny|waterford|ireland|irl",
    "Netherlands": r"amsterdam|rotterdam|utrecht|the hague|den haag|eindhoven|amstelveen|schiphol|netherlands|holland|nld",
    "Belgium": r"brussels|bruxelles|antwerp|ghent|belgium",
    "Luxembourg": r"luxembourg",
    "Germany": r"frankfurt|munich|münchen|munchen|berlin|hamburg|düsseldorf|dusseldorf|duesseldorf|cologne|köln|"
               r"stuttgart|germany|deutschland|deu",
    "France": r"paris|la défense|la defense|lyon|marseille|sophia antipolis|toulouse|lille|bordeaux|france|fra",
    "Switzerland": r"zurich|zürich|zuerich|zug|geneva|genève|geneve|lugano|basel|bern|lausanne|switzerland|schweiz|suisse|che",
    "Italy": r"milan|milano|rome|roma|turin|torino|bologna|florence|firenze|naples|napoli|padova|padua|verona|genoa|"
             r"genova|bergamo|italy|italia|ita",
    "Spain": r"madrid|barcelona|valencia|seville|sevilla|málaga|malaga|bilbao|spain|españa|esp",
    "Portugal": r"lisbon|lisboa|porto|portugal",
    "Austria": r"vienna|wien|austria",
    "Sweden": r"stockholm|gothenburg|göteborg|malmö|malmo|sweden",
    "Denmark": r"copenhagen|københavn|aarhus|denmark",
    "Norway": r"oslo|norway",
    "Finland": r"helsinki|espoo|finland",
    "Poland": r"warsaw|warszawa|kraków|krakow|cracow|wrocław|wroclaw|gdańsk|gdansk|poznań|poznan|łódź|lodz|katowice|poland",
    "Czechia": r"prague|praha|brno|czech republic|czechia",
    "Hungary": r"budapest|hungary",
    "Romania": r"bucharest|cluj|romania",
    "Bulgaria": r"sofia|bulgaria",
    "Greece": r"athens|thessaloniki|greece",
    "Cyprus": r"limassol|nicosia|larnaca|cyprus",
    "Malta": r"malta|valletta|sliema|st julian",
    "Baltics": r"tallinn|estonia|riga|latvia|vilnius|lithuania",
    "Slovakia": r"bratislava|slovakia",
    "Slovenia": r"ljubljana|slovenia",
    "Croatia": r"zagreb|croatia",
    "Serbia": r"belgrade|serbia",
    "Channel Islands": r"jersey|st\.? helier|guernsey|st\.? peter port",
    "Isle of Man": r"isle of man",
    "Monaco": r"monaco|monte carlo",
    "Gibraltar": r"gibraltar",
    "Liechtenstein": r"liechtenstein|vaduz",
}
_LOC = [(c, re.compile(r"\b(?:" + p + r")\b", re.I)) for c, p in _EU.items()]
_GENERIC_EU = re.compile(r"\b(?:europe|emea|european union)\b", re.I)
# Places that share a name with a European one.
_NOT_EU = re.compile(
    r"new jersey|jersey city|new york|new south wales|new england|new hampshire|"
    r"london,?\s*(?:on|ontario|ky|kentucky)\b|cambridge,?\s*(?:ma|massachusetts)\b|"
    r"birmingham,?\s*(?:al|alabama)\b|manchester,?\s*(?:nh|ct)\b|dublin,?\s*(?:oh|ohio|ca|california)\b|"
    r"paris,?\s*(?:tx|texas)\b|athens,?\s*(?:ga|georgia)\b|naples,?\s*(?:fl|florida)\b|reading,?\s*pa\b", re.I)


def countries(locations) -> list[str]:
    found: list[str] = []
    for loc in locations or []:
        loc = _NOT_EU.sub(" ", str(loc or ""))
        hit = [c for c, rx in _LOC if rx.search(loc)]
        if not hit and _GENERIC_EU.search(loc):
            hit = ["Europe"]
        found += [c for c in hit if c not in found]
    return found


def place_names(locations) -> list[str]:
    """Matched European place words, e.g. ['London', 'Amsterdam'] - for noisy location strings."""
    out = []
    for loc in locations or []:
        loc = _NOT_EU.sub(" ", str(loc or ""))
        for _, rx in _LOC:
            for m in rx.finditer(loc):
                w = m.group(0)
                w = w.upper() if len(w) <= 3 else w.title()
                if w not in out and w not in ("UK", "GB", "GBR", "LDN", "ITA", "FRA", "ESP", "DEU", "CHE", "NLD", "IRL"):
                    out.append(w)
    return out


def europe_locations(locations) -> list[str]:
    return [l for l in locations or [] if countries([l])]


# ----------------------------------------------------------------------------- seniority / programme type
T_INTERN = re.compile(r"\bintern(?:ship)?s?\b|traineeships?|summer (?:analyst|associate|programme|program|internship|research)|"
                      r"\bplacements?\b|off[- ]cycle|work experience|vacation scheme|summer 20\d\d|"
                      r"\bstage\b|stagiaire|praktik|tirocinio|stagista", re.I)
T_INSIGHT = re.compile(r"spring (?:week|insight|programme|program)|insight (?:week|day|programme|program|event)|"
                       r"discovery (?:day|week|programme|program)|open day|first[- ]year|taster|"
                       r"\bsophomore|freshman|tomorrow'?s talent", re.I)
T_PHD = re.compile(r"\bph\.?d\.?s?\b|doctora(?:te|l)|post[- ]?doc", re.I)
T_APPRENTICE = re.compile(r"apprentice|apprendistato|ausbildung|duales studium|dual(?:es)? student|school leaver|"
                          r"degree apprenticeship|\bazubi", re.I)
T_GRAD = re.compile(r"\bgraduates?\b|\bgrads?\b|new[- ]grads?|new analyst|\bcampus\b|analyst (?:programme|program|class)|"
                    r"graduate (?:programme|program|scheme)|class of 20\d\d|20\d\d (?:start|intake)|"
                    r"entry[- ]level|\btrainee\b|early careers?|rotational|\bfellowship\b|"
                    r"\bVIE\b|\bv\.i\.e\b|full[- ]time analyst|absolvent|berufseinsteiger|neolaureat", re.I)
T_GRAD_WEAK = re.compile(r"\bjunior\b|\buniversity\b|\bstudents?\b", re.I)
T_SENIOR = re.compile(r"\bsenior\b|\bsr\.?\b|\blead\b|\bhead\b|\bprincipal\b|\bdirector\b|vice president|"
                      r"\bvp\b|\bavp\b|\bmanager\b|\bexperienced\b|\bexecutive\b|\bpartner\b|\bchief\b|"
                      r"\bstaff\b|managing director|\bexpert\b|\b(?:[3-9]|1\d)\+?\s*(?:years|yrs)|"
                      r"\bassociate\b(?! programme| program)|\bpost[- ]?doc|\bphd\b|\bspecialist\b", re.I)
D_EARLY = re.compile(
    r"recent graduates?|graduat(?:ing|ed|e)\s+(?:in|by|between|from)\s+(?:\w+\s+)?20(?:2[5-8])|final[- ]year|"
    r"expected (?:graduation|to graduate)|class of 20(?:2[6-8])|new grads?\b|graduate (?:programme|program|scheme)|"
    r"no (?:prior |previous )?(?:professional |industry |work )?experience (?:is )?(?:required|necessary|needed)|"
    r"0\s*[-–]\s*[12] years|entry[- ]level|starting (?:in |date:? )?(?:summer|autumn|fall|september|july|august) 20(?:27|28)|"
    r"penultimate|bachelor'?s? or master'?s? (?:students|graduates|degree candidates)|university graduates", re.I)
D_EXPERIENCED = re.compile(r"\b(?:[3-9]|1\d)\+?\s*(?:years|yrs)(?:'|’)?\s*(?:of\s*)?(?:relevant |professional |industry |work )?experience", re.I)


T_NOT_ROLE = re.compile(r"recruit(?:er|ers|ment|ing)\b|talent acquisition|campus (?:relations|events?|engagement)|"
                        r"\bcoordinator\b|people partner|human resources|\bhr\b|employer brand", re.I)
T_STUDENT_JOB = re.compile(r"working student|werkstudent|part[- ]time student|student assistant", re.I)


def programme_type(title: str, employment: str, desc: str) -> str | None:
    emp = employment or ""
    if T_NOT_ROLE.search(title):
        return None
    if T_APPRENTICE.search(title):
        return "apprenticeship"
    if T_PHD.search(title) and not re.search(r"\bgrads\b|bachelor|master", title, re.I):
        return "phd"
    if T_INSIGHT.search(title):
        return "insight"
    if T_STUDENT_JOB.search(title):
        return "internship"
    intern = T_INTERN.search(title)
    grad = T_GRAD.search(title)
    if T_SENIOR.search(title) and not (grad or intern):
        return None                      # "(Senior) ...", "Junior PM - AVP" ...
    if re.search(r"experienced", emp, re.I) and not (grad or intern):
        return None
    intern = intern or re.search(r"\bintern", emp, re.I)
    grad = grad or T_GRAD_WEAK.search(title) or re.search(r"new grad|graduate|campus|entry", emp, re.I)
    if intern and not re.search(r"graduate (?:programme|program|scheme)|full[- ]time|new grad", title, re.I):
        return "internship"
    if grad:
        return "graduate"
    if D_EARLY.search(desc or "") and not D_EXPERIENCED.search(desc or ""):
        return "graduate"
    return None


# ----------------------------------------------------------------------------- function
FUNCS = [
    ("Trading", re.compile(r"trad(?:er|ers|ing)|market[- ]?mak|sales (?:&|and) trading|\bs&t\b|global markets|"
                           r"\bmarkets?\b(?! risk)|execution|\bdesk\b|\bficc\b|\brates\b|\bfx\b|foreign exchange|"
                           r"commodit|derivativ|structur|equities|delta[- ]one|xva", re.I)),
    ("Quant", re.compile(r"\bquant|quantitative|\bstrats?\b|data scien|machine learning|\bml\b|statistic|mathemat|"
                         r"\balgo|systematic|model(?:l)?ing|researcher|research scientist|\bqr\b|\bqt\b", re.I)),
    ("Macro & research", re.compile(r"\bmacro|econom|research analyst|global research|investment (?:analyst|research|management)|"
                                    r"portfolio|fixed income|\bcredit\b|\bdebt\b|strategist|central bank|monetary|"
                                    r"policy|asset management|\binvestments?\b|\bresearch\b|emerging markets", re.I)),
    ("Tech", re.compile(r"software|developer|engineer|technolog|\bswe\b|infrastructure|devops|\bsre\b|platform|cyber|"
                        r"security|\bit\b|systems|network|cloud|hardware|fpga", re.I)),
]
_TECH_TITLE = re.compile(r"software|developer|engineer|\bswe\b|fpga|hardware|devops|\bsre\b|technolog|cyber", re.I)
_CORE_TITLE = re.compile(r"trad|quant|(?<!capital )markets?\b|macro|research|strats?\b|econom|portfolio|"
                         r"investment(?! bank)|fixed income|emerging", re.I)
_OTHER_HAY = re.compile(r"investment bank|\bib\b|m&a|corporate finance|coverage|\becm\b|\bdcm\b|capital markets|"
                        r"leveraged finance|"
                        r"operations|compliance|audit|legal|\bhr\b|human resources|\brisk\b|finance|accounting|"
                        r"\btax\b|wealth|private bank|retail|marketing|sales\b(?! (?:&|and) trading)", re.I)


_POOL = re.compile(r"talent (?:community|pool|network)|general application|expression of interest|"
                   r"register (?:your )?interest|campus programme\b", re.I)
_ORDER = ("Trading", "Quant", "Macro & research", "Tech")


def functions(title: str, department: str, firm_type: str = "") -> tuple[str, list[str]]:
    t_tags = [name for name, rx in FUNCS if rx.search(title)]
    d_tags = [name for name, rx in FUNCS if rx.search(department or "")]
    tags = list(dict.fromkeys(t_tags + d_tags)) or ["Other"]
    core_in_title = _CORE_TITLE.search(title)
    if _TECH_TITLE.search(title) and not re.search(r"\btraders?\b|quant(?:itative)? research|researcher|algorithm", title, re.I):
        primary = "Tech"
    elif _OTHER_HAY.search(title) and not core_in_title:
        primary = "Other"
    elif t_tags:   # the title decides first: "Quantitative Researcher" is Quant even on a Trading team
        primary = next((t for t in _ORDER if t in t_tags), "Other")
    elif _OTHER_HAY.search(department or "") and "Trading" not in d_tags:
        primary = "Other"
    else:
        primary = next((t for t in _ORDER if t in d_tags), "Other")
    if primary == "Other" and _POOL.search(title) and firm_type in ("prop", "hedge fund"):
        primary, tags = "Trading", tags + ["Application pool"]
    return primary, tags


def worth_detail(title: str, firm_type: str) -> bool:
    """Cheap pre-check before fetching a detail page (Workday): could this be an early-careers role?"""
    if T_GRAD.search(title) or T_INTERN.search(title):
        return True
    if firm_type in ("prop", "hedge fund") and not T_SENIOR.search(title):
        return bool(re.search(r"trad|quant|research|analyst|strat|macro", title, re.I))
    return False


# ----------------------------------------------------------------------------- dates
_MON = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_DL_KEY = r"(?:deadline|closing date|close[sd]? on|applications? (?:will )?close|apply by|submit (?:your )?applications? by|no later than)"
_DL1 = re.compile(_DL_KEY + r"\D{0,30}?(\d{1,2})(?:st|nd|rd|th)?\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(20\d\d)", re.I)
_DL2 = re.compile(_DL_KEY + r"\D{0,30}?(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)", re.I)
_DL3 = re.compile(_DL_KEY + r"\D{0,30}?(\d{1,2})[/.](\d{1,2})[/.](20\d\d)", re.I)
_ROLLING = re.compile(r"rolling basis|on a rolling|reviewed on a rolling", re.I)


def deadline(desc: str) -> str:
    d = desc or ""
    try:
        if m := _DL1.search(d):
            return date(int(m[3]), _MON[m[2][:3].lower()], int(m[1])).isoformat()
        if m := _DL2.search(d):
            return date(int(m[3]), _MON[m[1][:3].lower()], int(m[2])).isoformat()
        if m := _DL3.search(d):
            return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
    except ValueError:
        pass
    return "rolling" if _ROLLING.search(d) else ""


_YEAR = re.compile(r"\b20(2[5-9])\b")
_START = re.compile(r"(?:start(?:ing|s)?|commenc\w+|join(?:ing)? us|intake)\D{0,40}?\b(20(?:2[6-9]))\b", re.I)
_CLASS = re.compile(r"(?:class of|graduat(?:ing|e|ed)\s+(?:in|by|between)\s+(?:\w+\s+)?)(20(?:2[6-9]))", re.I)


def title_year(title: str) -> str:
    ys = _YEAR.findall(title or "")
    return "20" + max(ys) if ys else ""


def start_year(title: str, desc: str, ptype: str) -> str:
    if ty := title_year(title):
        return ty
    if m := _START.search(desc or ""):
        return m.group(1)
    if ptype == "graduate":
        cl = _CLASS.findall(desc or "")
        if cl:
            return max(cl)
    return ""
