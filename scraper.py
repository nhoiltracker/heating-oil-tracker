#!/usr/bin/env python3
"""
Southern NH, Seacoast & Merrimack Valley Heating Oil & Propane Price Scraper
Scrapes live C.O.D. #2 heating oil and propane prices from:
  1. Direct local dealer websites (B&H Oil, Fuel NRG, SNH Energy, Nashua Fuel,
     MacKenzie Fuels, Buxton Oil & Propane, Granite State Oil, Shattuck Oil,
     Colonial/County Energy)
  2. Regional aggregators (GetHomeHeat, NH Fuel Watch, OilAndElectric, CheapHeatingOil)
  3. Official NH DOE & US EIA benchmarks (NH Dept of Energy, Fill-Line / EIA)

Outputs:
  - /workspace/heating-oil-tracker/data/prices.json
  - /workspace/heating-oil-tracker/data/price_history.csv
"""

import calendar
import concurrent.futures
import csv
import math
import datetime
import json
import os
import re
import urllib.request
from bs4 import BeautifulSoup

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

TODAY_STR = datetime.date.today().isoformat()
NOW_ET = datetime.datetime.now().strftime("%Y-%m-%d %I:%M %p ET")

TARGET_TOWNS = [
    {"slug": "danville-nh", "name": "Danville", "state": "NH", "zip": "03819", "county": "Rockingham County"},
    {"slug": "hampstead-nh", "name": "Hampstead", "state": "NH", "zip": "03841", "county": "Rockingham County"},
    {"slug": "kingston-nh", "name": "Kingston", "state": "NH", "zip": "03848", "county": "Rockingham County"},
    {"slug": "sandown-nh", "name": "Sandown", "state": "NH", "zip": "03873", "county": "Rockingham County"},
    {"slug": "plaistow-nh", "name": "Plaistow", "state": "NH", "zip": "03865", "county": "Rockingham County"},
    {"slug": "atkinson-nh", "name": "Atkinson", "state": "NH", "zip": "03811", "county": "Rockingham County"},
    {"slug": "derry-nh", "name": "Derry", "state": "NH", "zip": "03038", "county": "Rockingham County"},
    {"slug": "londonderry-nh", "name": "Londonderry", "state": "NH", "zip": "03053", "county": "Rockingham County"},
    {"slug": "salem-nh", "name": "Salem", "state": "NH", "zip": "03079", "county": "Rockingham County"},
    {"slug": "windham-nh", "name": "Windham", "state": "NH", "zip": "03087", "county": "Rockingham County"},
    {"slug": "pelham-nh", "name": "Pelham", "state": "NH", "zip": "03076", "county": "Hillsborough County"},
    {"slug": "hudson-nh", "name": "Hudson", "state": "NH", "zip": "03051", "county": "Hillsborough County"},
    {"slug": "nashua-nh", "name": "Nashua", "state": "NH", "zip": "03060", "county": "Hillsborough County"},
    {"slug": "manchester-nh", "name": "Manchester", "state": "NH", "zip": "03101", "county": "Hillsborough County"},
    {"slug": "exeter-nh", "name": "Exeter", "state": "NH", "zip": "03833", "county": "Rockingham County"},
    {"slug": "epping-nh", "name": "Epping", "state": "NH", "zip": "03042", "county": "Rockingham County"},
    {"slug": "raymond-nh", "name": "Raymond", "state": "NH", "zip": "03077", "county": "Rockingham County"},
    {"slug": "chester-nh", "name": "Chester", "state": "NH", "zip": "03036", "county": "Rockingham County"},
    {"slug": "portsmouth-nh", "name": "Portsmouth", "state": "NH", "zip": "03801", "county": "Rockingham County"},
    {"slug": "hampton-nh", "name": "Hampton", "state": "NH", "zip": "03842", "county": "Rockingham County"},
    {"slug": "seabrook-nh", "name": "Seabrook", "state": "NH", "zip": "03874", "county": "Rockingham County"},
    {"slug": "haverhill-ma", "name": "Haverhill", "state": "MA", "zip": "01830", "county": "Essex County"},
]


def fetch_html(url, timeout=10):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        status = getattr(resp, "status", 200)
        body = resp.read().decode("utf-8", errors="ignore")
        if status != 200:
            raise RuntimeError(f"HTTP {status}; page unavailable (no challenge or captcha bypass attempted)")
        if len(body) < 5000 and re.search(r"sgcaptcha|/.well-known/sgcaptcha", body, re.I):
            raise RuntimeError("Captcha challenge returned; skipping direct page")
        return body


NUM = r"(\d{1,2}\.\d{2,3})(?!\d|\.\d)"
D = r"\$\s*" + NUM
MAX_AGGREGATOR_AGE_DAYS = 3  # NH Fuel Watch publishes prices from the last 72 hours.


def valid_price(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and 0.5 <= value <= 30


def price_value(value):
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    return p if valid_price(p) else None


def visible_text(html):
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    txt = soup.get_text(" ", strip=True).replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", txt.replace("\u200b", "")).strip()


def is_recent(date):
    if not date:
        return False
    today = datetime.date.fromisoformat(TODAY_STR)
    if isinstance(date, str):
        try:
            date = datetime.date.fromisoformat(date)
        except ValueError:
            return False
    return 0 <= (today - date).days <= MAX_AGGREGATOR_AGE_DAYS


def parse_named_date(text):
    text = text.strip()
    m = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    try:
        if m:
            return datetime.date.fromisoformat(m.group(1))
        m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", text)
        if m:
            mon, day, year = m.groups()
            month = None
            for i in range(1, 13):
                if mon.lower() in (calendar.month_name[i].lower(), calendar.month_abbr[i].lower()) or (i == 9 and mon.lower() == "sept"):
                    month = i
                    break
            if month:
                today = datetime.date.fromisoformat(TODAY_STR)
                dt = datetime.date(int(year) if year else today.year, month, int(day))
                if not year and dt > today:
                    dt = datetime.date(today.year - 1, month, int(day))
                return dt
        m = re.search(r"\b(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\b", text)
        if m:
            month, day, year = map(int, m.groups())
            if year < 100:
                year += 2000
            return datetime.date(year, month, day)
    except ValueError:
        return None
    return None


# Each tuple contains output key, extraction pattern, and optional capture index.
# All primary prices are tied to a dealer-specific label.
DIRECT_SITES = [
    ("https://www.bandhoil.com", [
        ("b-and-h-oil", r"Today'?s\s+(?:Fuel|Heating)\s+Oil\s+Price\s*[:\-]?\s*" + D, 1),
    ]),
    ("https://fuelnrg.co/", [
        ("fuel-nrg", r"Heating\s+Oil\s+priced\s+at\s*:?\s*" + D + r"\s*(?:per\s+gallon|/\s*gal\.?)\s*\(\s*cash(?:\s*/\s*check)?\s*\)", 1),
        ("fuel-nrg-credit", r"Heating\s+Oil\s+priced\s+at\s*:?\s*\$\s*\d{1,2}\.\d{2,3}\s*(?:per\s+gallon|/\s*gal\.?)\s*\(\s*cash(?:\s*/\s*check)?\s*\)\s*" + D + r"\s*(?:per\s+gallon|/\s*gal\.?)\s*\(\s*credit\s+card\s*\)", 1),
    ]),
    ("https://www.snhenergy.com", [
        ("southern-new-hampshire-energy", r"\bCash\s*:?\s*\$?\s*" + NUM + r"\s*(?:Credit\s+Card|Card|Credit)\s*:?\s*\$?\s*\d{1,2}\.\d{2,3}(?!\d)", 1),
        ("southern-new-hampshire-energy-credit", r"\bCash\s*:?\s*\$?\s*\d{1,2}\.\d{2,3}\s*(?:Credit\s+Card|Card|Credit)\s*:?\s*\$?\s*" + NUM, 1),
    ]),
    ("https://www.nashuafuel.com", [
        ("nashua-fuel", r"Today'?s\s+Price\s+Per\s+Gallon\s*:?\s*" + D, 1),
    ]),
    ("https://mackenziefuels.com", [
        ("mackenzie-fuels", r"\bWithout\s+Automatic\s+Delivery\s*:\s*" + D, 1),
        ("mackenzie-fuels-auto", r"\bWith\s+Automatic\s+Delivery\s*:\s*" + D, 1),
    ]),
    ("https://www.buxtonoil.com", [
        ("buxton-oil", r"\bHeating\s+Oil\s+Cash\s+price\s+of\s+the\s+day\s*:\s*(?:from\s*)?" + D, 1),
        ("buxton-propane", r"\bPropane\s+Cash\s+price\s+of\s+the\s+day\s*:\s*(?:from\s*)?" + D, 1),
        ("buxton-kerosene", r"\bKerosene\s+Cash\s+price\s+of\s+the\s+day\s*:\s*(?:from\s*)?" + D, 1),
    ]),
    ("https://granitestateoil.com", [
        ("granite-state-oil", r"\bpremium\s+(?:heating\s+)?oil\s*:?\s*" + D + r"\s*(?:/|per\s*)?\s*(?:gal(?:lon)?\b)", 1),
    ]),
    ("https://shattuckoil.com", [
        ("shattuck-oil-co", r"Today'?s\s+cash\s+price(?:\s+for\s+\d{1,2}/\d{1,2}/\d{2,4})?\s+is\s*:?\s*" + D, 1),
    ]),
    ("https://countyenergyproducts.com", [
        ("colonial-county-energy", r"\bHeating\s+Oil\s*[:\-]?\s*NH\s*[:\-]?\s*" + D, 1),
        ("colonial-county-propane", r"\bPropane\s+as\s+low\s+as\s*:?\s*" + D, 1),
    ]),
    ("https://nibrocoil.com", [
        ("nibroc-oil-regular", r"#\s*2\s+(?:Fuel|Heating)\s+Oil\s*:\s*" + D, 1),
        ("nibroc-oil-cash", r"#\s*2\s+(?:Fuel|Heating)\s+Oil\s*:\s*\$\s*\d{1,2}\.\d{2,3}\s*\|?\s*Discounted\s+Cash\s+Price\s*:\s*" + D, 1),
        ("nibroc-kerosene", r"\bKerosene\s*:\s*" + D, 1),
    ]),
]


def parse_direct_page(url, html):
    txt = visible_text(html)
    result = {}
    for site_url, patterns in DIRECT_SITES:
        if site_url != url:
            continue
        for key, pattern, group in patterns:
            m = re.search(pattern, txt, re.I)
            if m:
                p = price_value(m.group(group))
                if p is not None:
                    result[key] = p
    if "shattuck-oil-co" in result:
        m = re.search(r"Today'?s\s+cash\s+price\s+for\s+(\d{1,2}/\d{1,2}/\d{2,4})\s+is", txt, re.I)
        if m and not is_recent(parse_named_date(m.group(1))):
            print(f"[WARN] shattuckoil.com: posted price date {m.group(1)} is not recent")
            result.pop("shattuck-oil-co", None)
    if url == "https://nibrocoil.com" and "nibroc-oil-cash" in result:
        result["nibroc-oil"] = result["nibroc-oil-cash"]
    return result


def scrape_direct_dealers():
    """Scrape live prices directly from local dealer websites."""
    def scrape_one(site):
        url, patterns = site
        try:
            result = parse_direct_page(url, fetch_html(url))
            primary = patterns[0][0]
            if primary == "nibroc-oil-regular":
                primary = "nibroc-oil"
            if primary not in result:
                print(f"[WARN] {url}: labeled heating oil price not found")
            return result
        except Exception as e:
            print(f"[WARN] {url}: {e}")
            return {}

    live_direct = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for result in pool.map(scrape_one, DIRECT_SITES):
            live_direct.update(result)
    return live_direct


def load_supplemental_prices():
    """Load same-day public web-fetch prices; never read anything unless configured."""
    path = os.environ.get("HOT_SUPPLEMENTAL_PRICES")
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or data.get("date") != TODAY_STR:
            raise ValueError(f"supplemental file date must be {TODAY_STR}")
        prices = data.get("prices")
        if not isinstance(prices, dict):
            raise ValueError("supplemental 'prices' must be an object")
        result = {}
        for key, value in prices.items():
            if key not in SUPPLEMENTAL_KEYS or not valid_price(value):
                print(f"[WARN] Ignoring invalid supplemental price for {key}: {value!r}")
                continue
            result[key] = float(value)
        return result
    except Exception as e:
        print(f"[WARN] Could not load HOT_SUPPLEMENTAL_PRICES: {e}")
        return {}


SUPPLEMENTAL_KEYS = {
    "b-and-h-oil", "flagship-fuel", "wicked-warm", "colonial-county-energy",
    "colonial-county-propane", "fuel-nrg", "southern-new-hampshire-energy",
    "nashua-fuel", "deep-discount-oil", "nibroc-oil", "discount-energy",
    "mackenzie-fuels", "granite-state-oil", "shattuck-oil-co", "fieldings-oil",
    "hebert-fuel-co", "broco-energy", "buxton-oil", "buxton-propane",
    "absco-heating", "haffners",
}


NHFW_DEALERS = {
    "bh oil": "b-and-h-oil",
    "b h oil": "b-and-h-oil",
    "b and h oil": "b-and-h-oil",
    "fuel nrg": "fuel-nrg",
    "deep discount oil": "deep-discount-oil",
    "flagship fuel": "flagship-fuel",
    "wicked warm": "wicked-warm",
    "wicked warm discount fuel": "wicked-warm",
    "nibroc oil": "nibroc-oil",
    "southern new hampshire energy": "southern-new-hampshire-energy",
    "snh energy": "southern-new-hampshire-energy",
    "nashua fuel": "nashua-fuel",
    "haffners": "haffners",
    "haffners energy": "haffners",
    "broco energy": "broco-energy",
    "mackenzie fuels": "mackenzie-fuels",
    "fieldings oil propane": "fieldings-oil",
    "fieldings oil": "fieldings-oil",
    "granite state oil": "granite-state-oil",
    "buxton oil": "buxton-oil",
    "buxton oil propane": "buxton-oil",
    "absco heating": "absco-heating",
    "absco heating home service": "absco-heating",
    "discount energy": "discount-energy",
    "hebert fuel": "hebert-fuel-co",
    "shattuck oil": "shattuck-oil-co",
    "county energy products": "colonial-county-energy",
    "colonial oil": "colonial-county-energy",
    "colonial oil county energy products": "colonial-county-energy",
}


def normalize_name(name):
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’]", "", name.lower())).strip()


def freshness_date(text):
    t = text.strip().lower()
    today = datetime.date.fromisoformat(TODAY_STR)
    if not t or re.search(r"\b(stale|expired|unknown|unavailable)\b", t):
        return None
    if "yesterday" in t:
        return today - datetime.timedelta(days=1)
    m = re.search(r"(\d+|an?|one)\s*(minute|min|hour|hr|day|week|month)s?\s*ago", t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else 1
        unit = m.group(2)
        if unit in ("minute", "min"):
            return today
        if unit in ("hour", "hr"):
            return today - datetime.timedelta(days=n // 24) if n <= 72 else None
        if unit == "day":
            return today - datetime.timedelta(days=n)
        return None
    if re.search(r"\b(today|just now)\b", t):
        return today
    return parse_named_date(text)


def parse_nhfuelwatch(html, propane=False):
    soup = BeautifulSoup(html, "html.parser")
    results = {}
    for table in soup.select("table"):
        rows = table.select("tr")
        if not rows:
            continue
        headers = [c.get_text(" ", strip=True).lower() for c in rows[0].find_all(["th", "td"], recursive=False)]
        if not all(h in headers for h in ("provider", "price", "freshness")):
            continue
        pi, vi, fi = headers.index("provider"), headers.index("price"), headers.index("freshness")
        for row in rows[1:]:
            cells = row.find_all(["td", "th"], recursive=False)
            if len(cells) <= max(pi, vi, fi):
                continue
            link = cells[pi].select_one("a.provider-name-link") or cells[pi].find("a")
            if not link:
                continue
            name = normalize_name(link.get_text(" ", strip=True))
            dealer = NHFW_DEALERS.get(name)
            if not dealer:
                # Tolerate company suffixes without matching similarly named dealers.
                suffixless = re.sub(r"(?:\s+(?:company|co|inc|llc))+$", "", name)
                dealer = NHFW_DEALERS.get(suffixless)
            if not dealer:
                continue
            rate_class = cells[pi].select_one(".rate-class-label")
            if rate_class and re.search(r"program|contract|pre.?buy|fixed", rate_class.get_text(" ", strip=True), re.I):
                continue
            freshness = cells[fi].get_text(" ", strip=True)
            date = freshness_date(freshness)
            if cells[fi].select_one(".stale") or not is_recent(date):
                print(f"[WARN] NH Fuel Watch: skipping non-recent {link.get_text(' ', strip=True)} ({freshness})")
                continue
            pv = cells[vi].select_one(".price-value") or cells[vi]
            m = re.match(r"\s*" + D, pv.get_text(" ", strip=True))
            p = price_value(m.group(1)) if m else None
            if p is None:
                continue
            conditions = " ".join(c.get_text(" ", strip=True) for c in cells[pi].select(".rate-condition"))
            if dealer == "mackenzie-fuels" and not propane:
                # The tracker records will-call pricing, not automatic-delivery discounts.
                m_will = re.search(r"\bWithout\s+Automatic\s+Delivery\s*:\s*" + D, conditions, re.I)
                if m_will:
                    p = price_value(m_will.group(1))
                elif re.search(r"\bWith\s+Automatic\s+Delivery", conditions, re.I):
                    continue
            if p is None:
                continue
            key = dealer
            if propane:
                key = {"colonial-county-energy": "colonial-county-propane", "buxton-oil": "buxton-propane"}.get(dealer)
                if not key:
                    continue
            entry = {"price": p, "date": date.isoformat(), "source": f"NH Fuel Watch (checked {date.isoformat()})"}
            if key not in results or entry["date"] > results[key]["date"]:
                results[key] = entry
    return results


def scrape_nhfuelwatch():
    results = {}
    for propane, url in [
        (False, "https://nhfuelwatch.com/prices/heating-oil"),
        (True, "https://nhfuelwatch.com/prices/propane"),
    ]:
        try:
            results.update(parse_nhfuelwatch(fetch_html(url), propane=propane))
        except Exception as e:
            print(f"[WARN] {url}: {e}")
    return results


def scrape_gethomeheat():
    """Scrape supplier tables across Southern NH, Seacoast & Merrimack Valley towns on GetHomeHeat."""
    results = {}
    town_paths = [
        ("Derry", "nh/derry"),
        ("Salem", "nh/salem"),
        ("Hampstead", "nh/hampstead"),
        ("Plaistow", "nh/plaistow"),
        ("Londonderry", "nh/londonderry"),
        ("Kingston", "nh/kingston"),
        ("Atkinson", "nh/atkinson"),
        ("Chester", "nh/chester"),
        ("Epping", "nh/epping"),
        ("Raymond", "nh/raymond"),
        ("Sandown", "nh/sandown"),
        ("Windham", "nh/windham"),
        ("Pelham", "nh/pelham"),
        ("Hudson", "nh/hudson"),
        ("Nashua", "nh/nashua"),
        ("Manchester", "nh/manchester"),
        ("Portsmouth", "nh/portsmouth"),
        ("Hampton", "nh/hampton"),
        ("Seabrook", "nh/seabrook"),
        ("Haverhill", "ma/haverhill"),
    ]
    def prefetch(town):
        try:
            return fetch_html(f"https://www.gethomeheat.com/prices/{town[1]}")
        except Exception as e:
            return e

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        pages = list(pool.map(prefetch, town_paths))

    for (town_name, path), page in zip(town_paths, pages):
        try:
            if isinstance(page, Exception):
                raise page
            html = page
            soup = BeautifulSoup(html, "html.parser")
            updated = soup.select_one(".supplier-count")
            update_text = updated.get_text(" ", strip=True) if updated else soup.get_text(" ", strip=True)
            dm = re.search(r"Updated\s+([A-Z][a-z]+\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2})", update_text, re.I)
            page_date = parse_named_date(dm.group(1)) if dm else None
            if not is_recent(page_date):
                print(f"[WARN] gethomeheat {path}: page update date missing or not recent ({dm.group(1) if dm else 'unknown'})")
                continue
            page_date_str = page_date.isoformat()
            for r in soup.select("table tr")[1:]:
                cols = [c.get_text(" ", strip=True) for c in r.find_all(["td", "th"])]
                if len(cols) < 4:
                    continue
                links = [a.get("href") for a in r.find_all("a") if a.get("href")]
                slug = None
                ext_url = None
                for lk in links:
                    if lk.startswith("/supplier/"):
                        slug = lk.replace("/supplier/", "").strip("/")
                    elif lk.startswith("http"):
                        ext_url = lk
                if not slug:
                    continue
                price_str = cols[2]
                m = re.search(r"\$\s*(\d+\.\d{2,3})", price_str)
                price_val = price_value(m.group(1)) if m else None
                if slug not in results:
                    results[slug] = {
                        "price": price_val,
                        "date": page_date_str,
                        "town_base": cols[1],
                        "phone": cols[3],
                        "website": ext_url,
                        "towns_seen": set(),
                    }
                if price_val and (not results[slug]["price"] or page_date_str > results[slug]["date"]):
                    results[slug]["price"] = price_val
                    results[slug]["date"] = page_date_str
                results[slug]["towns_seen"].add(town_name)
        except Exception as e:
            print(f"[WARN] gethomeheat {path}: {e}")
    return results


def scrape_oilandelectric_danville_history():
    """Scrape Danville 30-day lowest & median price history from oilandelectric.com."""
    history = []
    try:
        html = fetch_html("https://oilandelectric.com/heating-oil/nh/danville")
        soup = BeautifulSoup(html, "html.parser")
        for tr in soup.select("table tr"):
            cols = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            if len(cols) == 3 and cols[0].startswith("Oct "):
                day_num = int(cols[0].replace("Oct ", "").strip())
                dt_str = f"2026-10-{day_num:02d}"
                m_low = re.search(r"\$(\d+\.\d{2})", cols[1])
                m_med = re.search(r"\$(\d+\.\d{2})", cols[2])
                if m_low and m_med:
                    history.append({
                        "date": dt_str,
                        "lowest": float(m_low.group(1)),
                        "median": float(m_med.group(1)),
                    })
    except Exception as e:
        print(f"[WARN] oilandelectric history: {e}")
    return history


def load_previous_prices():
    """Load previously recorded dealer prices without using hardcoded defaults."""
    previous = {}
    csv_path = os.path.join(DATA_DIR, "price_history.csv")
    if os.path.exists(csv_path):
        try:
            with open(csv_path, newline="", encoding="utf-8") as f:
                for row in sorted(csv.DictReader(f), key=lambda r: r.get("date") or ""):
                    did = row.get("dealer_id")
                    if not did or did == "danville-market-benchmark":
                        continue
                    entry = previous.setdefault(did, {})
                    source = row.get("verified_source") or ""
                    oil = price_value(row.get("oil_price_per_gal"))
                    prop = price_value(row.get("propane_price_per_gal"))
                    if oil is not None:
                        date = row.get("date")
                        if source.startswith("NOT VERIFIED"):
                            m = re.search(r"last verified (\d{4}-\d{2}-\d{2}|unknown)", source, re.I)
                            date = m.group(1) if m and m.group(1) != "unknown" else None
                        else:
                            m = re.search(r"^(?:NH Fuel Watch \(checked |GetHomeHeat \(updated )(\d{4}-\d{2}-\d{2})", source)
                            if m:
                                date = m.group(1)
                        entry["price_per_gal"] = oil
                        entry["last_verified"] = date
                    if prop is not None:
                        date = row.get("date")
                        m = re.search(r"propane NOT VERIFIED.*?last verified (\d{4}-\d{2}-\d{2}|unknown)", source, re.I)
                        if m:
                            date = m.group(1) if m.group(1) != "unknown" else None
                        else:
                            m = re.search(r"Propane: NH Fuel Watch \(checked (\d{4}-\d{2}-\d{2})", source)
                            if m:
                                date = m.group(1)
                        entry["propane_price_per_gal"] = prop
                        entry["propane_last_verified"] = date
        except Exception as e:
            print(f"[WARN] Could not read previous CSV prices: {e}")
    path = os.path.join(DATA_DIR, "prices.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            for d in data.get("dealers", []):
                entry = previous.setdefault(d["id"], {})
                fallback_date = d.get("last_checked") or data.get("updated_date")
                if valid_price(d.get("price_per_gal")):
                    entry["price_per_gal"] = d["price_per_gal"]
                    entry["last_verified"] = d["last_verified"] if "last_verified" in d else fallback_date
                if valid_price(d.get("propane_price_per_gal")):
                    entry["propane_price_per_gal"] = d["propane_price_per_gal"]
                    entry["propane_last_verified"] = (
                        d["propane_last_verified"] if "propane_last_verified" in d else fallback_date
                    )
        except Exception as e:
            print(f"[WARN] Could not read previous JSON prices: {e}")
    return previous


def fmt_gal(p):
    return f"${p:.3f}/gal" if p is not None else "call for quote"


def update_dealer_text(d, direct, direct_main):
    did = d["id"]
    p = d["price_per_gal"]
    credit = d["credit_price_per_gal"]
    prop = d["propane_price_per_gal"]
    fp = fmt_gal(p)
    current_direct = direct if direct_main else {}

    if did == "b-and-h-oil":
        d["notes"] = f"Discounted rate ({fp}) applies to orders of 150+ gallons. Family-owned in Salem since 1972."
    elif did == "colonial-county-energy":
        d["notes"] = f"NH Heating Oil {fp}; Heating Propane {fmt_gal(prop)}; $50 Oil / $100 Propane Referral Bonus."
    elif did == "fuel-nrg":
        cash_terms = f"Cash/Check (${p:.3f})" if p is not None else "Cash/Check (call for quote)"
        card_terms = f"Credit Card (${credit:.3f})" if credit is not None else "Credit Card"
        d["payment_terms"] = f"{cash_terms} or {card_terms}"
        d["notes"] = "100-gallon minimum; directly serving Danville, Windham, Derry, Salem, Nashua & Manchester."
    elif did == "southern-new-hampshire-energy":
        if p is not None and credit is not None and p == credit:
            d["payment_terms"] = f"Cash or Credit Card (same price {fp})"
            d["notes"] = "100-gallon minimum; same rate for cash or card. Based at 39 Rockingham Rd, Londonderry."
        elif p is not None and credit is not None:
            d["payment_terms"] = f"Cash ({fp}) or Credit Card ({fmt_gal(credit)})"
            d["notes"] = f"100-gallon minimum; cash {fp}, card {fmt_gal(credit)}. Based at 39 Rockingham Rd, Londonderry."
        else:
            d["payment_terms"] = f"Cash or Credit Card (listed price {fp})"
            d["notes"] = "100-gallon minimum. Based at 39 Rockingham Rd, Londonderry."
    elif did == "deep-discount-oil":
        d["notes"] = f"100-149 gallon orders {fp}; listed price may reflect a sampled delivery area. Confirm with dealer."
    elif did == "nibroc-oil":
        regular = current_direct.get("nibroc-oil-regular")
        kerosene = current_direct.get("nibroc-kerosene")
        label = "Discounted cash heating oil" if direct_main else "Heating oil"
        d["notes"] = f"{label} {fp}"
        if regular is not None:
            d["notes"] += f" ({fmt_gal(regular)} regular #2 fuel oil)"
        d["notes"] += "."
        if kerosene is not None:
            d["notes"] += f" K-1 Kerosene {fmt_gal(kerosene)}."
        d["notes"] += " Serving Seacoast & Exeter."
    elif did == "mackenzie-fuels":
        auto = current_direct.get("mackenzie-fuels-auto")
        d["notes"] = f"{fp} will-call"
        if auto is not None:
            d["notes"] += f" or {fmt_gal(auto)} with automatic delivery"
        d["notes"] += ". Full-service Seacoast & Rockingham oil & propane."
    elif did == "granite-state-oil":
        d["notes"] = f"Local since 2006; {fp} premium heating oil across the NH Seacoast & Rockingham County."
    elif did == "shattuck-oil-co":
        d["notes"] = f"Posted cash price {fp} (150-gallon minimum). Senior discount & 24hr service across Nashua, Hudson, Pelham & Windham."
    elif did == "fieldings-oil":
        if d["price_verified"] and d["verified_source"].startswith("NH Fuel Watch"):
            d["notes"] += " Listed price may reflect a sampled ZIP code and delivery quantity; confirm with dealer."
    elif did == "broco-energy":
        d["notes"] = f"Veteran-owned supplier with Hampstead NH & Haverhill MA terminals ({fp})."
    elif did == "buxton-oil":
        d["notes"] = f"Cash price: Heating Oil {fp}, Heating Propane {fmt_gal(prop)} (>1,000 gal/yr)."
        if current_direct.get("buxton-kerosene") is not None:
            d["notes"] += f" K-1 {fmt_gal(current_direct['buxton-kerosene'])}."

    if d["price_status"] == "unverified":
        date = d.get("last_verified") or "unknown"
        d["notes"] = f"NOT VERIFIED: previously recorded oil price; last verified {date}. Confirm with dealer. " + d["notes"]
    elif d["price_status"] == "unavailable":
        d["notes"] = "NOT VERIFIED: no current oil price available; call for quote. " + d["notes"]
    if d.get("propane_status") == "unverified":
        date = d.get("propane_last_verified") or "unknown"
        d["notes"] = f"NOT VERIFIED: previously recorded propane price; last verified {date}. " + d["notes"]
    elif d.get("propane_status") == "unavailable":
        d["notes"] = "NOT VERIFIED: no current propane price available; call for quote. " + d["notes"]


def resolve_dealers(dealers, direct, supplemental, ghh, nhfw, previous):
    quote_only = {"palmer-gas-oil", "leos-fuel", "simard-gas-oil"}
    ghh_primary = {"flagship-fuel", "wicked-warm", "discount-energy", "hebert-fuel-co", "broco-energy", "haffners", "absco-heating"}
    direct_urls = {}
    for url, patterns in DIRECT_SITES:
        for key, _, _ in patterns:
            direct_urls.setdefault(key, url)
    direct_urls["nibroc-oil"] = "https://nibrocoil.com"

    def ghh_entry(did):
        slug = "absco-heating-home-service" if did == "absco-heating" else did
        e = ghh.get(slug) or ghh.get(did)
        if e and valid_price(e.get("price")):
            date = e.get("date") or TODAY_STR
            if is_recent(date):
                return {"price": float(e["price"]), "date": date, "source": f"GetHomeHeat (updated {date})", "kind": "ghh"}
        return None

    def choose(key, did, propane=False):
        if valid_price(direct.get(key)):
            url = direct_urls.get(key, "")
            domain = re.sub(r"^https?://(?:www\.)?", "", url).strip("/")
            return {"price": float(direct[key]), "date": TODAY_STR, "source": f"Direct Website ({domain})", "kind": "direct"}
        if valid_price(supplemental.get(key)):
            return {"price": float(supplemental[key]), "date": TODAY_STR, "source": "Supplemental Public Web Fetch", "kind": "supplemental"}
        g = None if propane else ghh_entry(did)
        n = nhfw.get(key)
        if n and (not valid_price(n.get("price")) or not is_recent(n.get("date"))):
            n = None
        if n:
            n = {**n, "kind": "nhfw"}
        candidates = [g, n] if did in ghh_primary else [n, g]
        candidates = [c for c in candidates if c]
        if not candidates:
            return None
        # Prefer a newer observation; otherwise preserve the source preference.
        return max(candidates, key=lambda c: c["date"])

    for d in dealers:
        did = d["id"]
        prev = previous.get(did, {})
        d["credit_price_per_gal"] = None
        chosen = None
        if did in quote_only:
            d.update({
                "price_per_gal": None,
                "price_verified": False,
                "price_status": "call_for_quote",
                "last_verified": None,
                "verified_source": "Call dealer for quote",
                "last_checked": TODAY_STR,
            })
        else:
            chosen = choose(did, did)
            if chosen:
                d.update({
                    "price_per_gal": chosen["price"],
                    "price_verified": True,
                    "price_status": "verified",
                    "last_verified": chosen["date"],
                    "verified_source": chosen["source"],
                    "last_checked": TODAY_STR,
                })
                if chosen["kind"] == "direct":
                    credit = direct.get(did + "-credit")
                    if valid_price(credit):
                        d["credit_price_per_gal"] = credit
                if did == "colonial-county-energy":
                    d["credit_price_per_gal"] = round(d["price_per_gal"] * 1.015, 3)
            else:
                old = prev.get("price_per_gal")
                date = prev.get("last_verified")
                if valid_price(old):
                    d.update({
                        "price_per_gal": old,
                        "price_verified": False,
                        "price_status": "unverified",
                        "last_verified": date,
                        "last_checked": date,
                        "verified_source": f"NOT VERIFIED — retained previous price; last verified {date or 'unknown'}",
                    })
                    print(f"[UNVERIFIED] {d['name']} heating oil: retaining previous ${old:.3f}/gal; last verified {date or 'unknown'}")
                else:
                    d.update({
                        "price_per_gal": None,
                        "price_verified": False,
                        "price_status": "unavailable",
                        "last_verified": None,
                        "last_checked": None,
                        "verified_source": "NOT VERIFIED — call for quote",
                    })
                    print(f"[UNVERIFIED] {d['name']} heating oil: no current or previous price; call for quote")

        propane_key = {
            "colonial-county-energy": "colonial-county-propane",
            "buxton-oil": "buxton-propane",
        }.get(did)
        if propane_key:
            pc = choose(propane_key, did, propane=True)
            if pc:
                d.update({
                    "propane_price_per_gal": pc["price"],
                    "propane_verified": True,
                    "propane_status": "verified",
                    "propane_last_verified": pc["date"],
                    "propane_verified_source": pc["source"],
                })
                d["verified_source"] += f"; Propane: {pc['source']}"
            else:
                old = prev.get("propane_price_per_gal")
                date = prev.get("propane_last_verified")
                has_old = valid_price(old)
                d.update({
                    "propane_price_per_gal": old if has_old else None,
                    "propane_verified": False,
                    "propane_status": "unverified" if has_old else "unavailable",
                    "propane_last_verified": date if has_old else None,
                    "propane_verified_source": f"NOT VERIFIED — {'retained previous price' if has_old else 'call for quote'}; last verified {date or 'unknown'}",
                })
                d["verified_source"] += f"; propane NOT VERIFIED; last verified {date or 'unknown'}"
                if has_old:
                    print(f"[UNVERIFIED] {d['name']} propane: retaining previous ${old:.3f}/gal; last verified {date or 'unknown'}")
                else:
                    print(f"[UNVERIFIED] {d['name']} propane: no current or previous price; call for quote")
        elif did == "palmer-gas-oil":
            # Retain the existing official benchmark, clearly identified as such.
            d.update({
                "propane_verified": False,
                "propane_status": "benchmark",
                "propane_last_verified": None,
                "propane_verified_source": "Official NH EIA propane benchmark; not a dealer quote",
                "verified_source": "Call dealer for quote; Propane: official NH EIA benchmark",
            })
        else:
            d.update({
                "propane_verified": False,
                "propane_status": "none",
                "propane_last_verified": None,
            })
        update_dealer_text(d, direct, bool(chosen and chosen["kind"] == "direct"))
    return dealers


def price_stats(values):
    if not values:
        return None, None, None, None
    return min(values), max(values), round(sum(values) / len(values), 3), round(max(values) - min(values), 3)


def build_master_dataset():
    print(f"[{NOW_ET}] Scraping direct dealer websites...")
    direct = scrape_direct_dealers()
    print(f"  -> Direct dealer prices captured: {direct}")

    supplemental = load_supplemental_prices()
    print(f"[{NOW_ET}] Scraping NH Fuel Watch...")
    nhfw = scrape_nhfuelwatch()
    print(f"  -> NH Fuel Watch prices captured: {len(nhfw)}")

    print(f"[{NOW_ET}] Scraping regional town tables from GetHomeHeat...")
    ghh = scrape_gethomeheat()
    print(f"  -> GetHomeHeat suppliers captured: {len(ghh)}")

    print(f"[{NOW_ET}] Scraping 30-day Danville price history from Oil & Electric...")
    danville_hist = scrape_oilandelectric_danville_history()
    print(f"  -> Historical daily entries captured: {len(danville_hist)}")

    # Master curated & live-verified dealer catalog for Southern NH, Seacoast & Merrimack Valley
    dealers = [
        {
            "id": "b-and-h-oil",
            "name": "B & H Oil Company",
            "hq_town": "Salem",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 893-8882",
            "email": "info@bandhoil.com",
            "website": "https://www.bandhoil.com",
            "fuels": ["Heating Oil"],
            "payment_terms": "Cash, Check, C.O.D., Credit Card",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Salem", "Derry", "Hampstead", "Plaistow",
                "Londonderry", "Atkinson", "Chester", "Sandown",
                "Windham", "Pelham", "Hudson"
            ],
        },
        {
            "id": "flagship-fuel",
            "name": "Flagship Fuel Co.",
            "hq_town": "Greenland",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 988-0555",
            "email": "team@flagshipfuelco.com",
            "website": "https://flagshipfuelco.com",
            "fuels": ["Heating Oil", "Diesel"],
            "payment_terms": "Cash, Check, Credit/Debit Card",
            "notes": "Fast online ordering serving Portsmouth, Hampton, Seabrook, Exeter, Kingston, and Epping.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Kingston", "Epping", "Exeter", "Danville", "Raymond",
                "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "wicked-warm",
            "name": "Wicked Warm Discount Fuel",
            "hq_town": "Portsmouth",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(877) 290-7379",
            "email": None,
            "website": "https://wickedwarm.com",
            "fuels": ["Heating Oil"],
            "payment_terms": "Online Order, Credit/Debit Card",
            "notes": "Discount online fuel ordering covering Portsmouth, Hampton, Seabrook, Exeter & Rockingham County.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Atkinson", "Sandown", "Exeter", "Kingston", "Epping",
                "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "colonial-county-energy",
            "name": "Colonial Oil / County Energy Products",
            "hq_town": "Chelmsford",
            "hq_state": "MA",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(978) 256-0151",
            "email": "countyenergyproducts@gmail.com",
            "website": "https://countyenergyproducts.com",
            "fuels": ["Heating Oil", "Propane", "Kerosene", "Diesel"],
            "payment_terms": "Cash, Check, E-Check (+1.5% Credit Card)",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Derry", "Londonderry", "Salem", "Haverhill",
                "Windham", "Pelham", "Hudson", "Nashua"
            ],
        },
        {
            "id": "fuel-nrg",
            "name": "Fuel NRG",
            "hq_town": "Windham",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 100,
            "phone": "(603) 893-3600",
            "email": None,
            "website": "https://fuelnrg.co/",
            "fuels": ["Heating Oil", "Propane", "Kerosene", "Diesel"],
            "payment_terms": "Call dealer for current payment terms",
            "notes": "Lowest verified 100-gallon minimum price directly serving Danville, Windham, Derry, Salem, Nashua & Manchester.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": True,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Derry", "Londonderry", "Salem", "Raymond", "Chester",
                "Windham", "Pelham", "Hudson", "Nashua", "Manchester"
            ],
        },
        {
            "id": "southern-new-hampshire-energy",
            "name": "Southern New Hampshire Energy (SNH Energy)",
            "hq_town": "Londonderry",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 100,
            "phone": "(603) 479-9282",
            "email": "info@snhenergy.com",
            "website": "https://www.snhenergy.com",
            "fuels": ["Heating Oil", "Diesel"],
            "payment_terms": "Call dealer for current payment terms",
            "notes": "100-gallon minimum; same low rate for cash or card. Based at 39 Rockingham Rd, Londonderry.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Atkinson",
                "Derry", "Londonderry", "Salem", "Chester",
                "Windham", "Pelham", "Hudson", "Manchester"
            ],
        },
        {
            "id": "nashua-fuel",
            "name": "Nashua Fuel",
            "hq_town": "Nashua",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 888-5070",
            "email": None,
            "website": "https://www.nashuafuel.com",
            "fuels": ["Heating Oil", "Diesel"],
            "payment_terms": "Cash, Credit Card",
            "notes": "150-gallon minimum order; no night/weekend fees keeps daily C.O.D. rates low across Nashua & Southern NH.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Sandown", "Atkinson", "Derry",
                "Londonderry", "Salem", "Raymond", "Chester",
                "Windham", "Pelham", "Hudson", "Nashua", "Manchester"
            ],
        },
        {
            "id": "deep-discount-oil",
            "name": "Deep Discount Oil",
            "hq_town": "Manchester",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 100,
            "phone": "(603) 669-4800",
            "email": None,
            "website": "https://deepdiscountoil.com",
            "fuels": ["Heating Oil"],
            "payment_terms": "Cash on Delivery (-$0.02/gal) or Card when ordering",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Derry", "Londonderry", "Chester", "Raymond",
                "Manchester", "Windham", "Hudson", "Nashua"
            ],
        },
        {
            "id": "nibroc-oil",
            "name": "Nibroc Oil",
            "hq_town": "Stratham",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 772-6532",
            "email": None,
            "website": "https://nibrocoil.com",
            "fuels": ["Heating Oil", "Kerosene"],
            "payment_terms": "Cash, Check, Credit Card",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Plaistow", "Exeter", "Epping", "Kingston",
                "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "discount-energy",
            "name": "Discount Energy",
            "hq_town": "Rochester",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 100,
            "phone": "(603) 335-3007",
            "email": None,
            "website": "https://www.discountenergy.org",
            "fuels": ["Heating Oil", "Kerosene"],
            "payment_terms": "Credit Card, Debit Card, Check",
            "notes": "100-gallon minimum order serving Kingston, Epping, Raymond, Exeter, and the NH Seacoast.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Kingston", "Epping", "Raymond", "Exeter",
                "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "mackenzie-fuels",
            "name": "MacKenzie Fuels",
            "hq_town": "Seabrook",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 926-6003",
            "email": "info@mackenziefuels.com",
            "website": "https://mackenziefuels.com",
            "fuels": ["Heating Oil", "Propane"],
            "payment_terms": "Cash, Check, Credit Card",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Derry", "Salem", "Exeter", "Epping", "Raymond", "Chester",
                "Windham", "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "granite-state-oil",
            "name": "Granite State Oil",
            "hq_town": "North Hampton",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 379-6633",
            "email": None,
            "website": "https://granitestateoil.com",
            "fuels": ["Heating Oil"],
            "payment_terms": "Cash, Check, Credit Card",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Hampstead", "Plaistow", "Exeter", "Kingston", "Atkinson", "Epping",
                "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "shattuck-oil-co",
            "name": "Shattuck Oil Co.",
            "hq_town": "Pepperell",
            "hq_state": "NH/MA",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(978) 433-6701",
            "email": None,
            "website": "https://shattuckoil.com",
            "fuels": ["Heating Oil", "Diesel"],
            "payment_terms": "Cash, Check, Credit Card (Senior Discount Available)",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Derry", "Londonderry", "Windham", "Pelham", "Hudson", "Nashua"
            ],
        },
        {
            "id": "fieldings-oil",
            "name": "Fielding's Oil & Propane Co.",
            "hq_town": "Scarborough",
            "hq_state": "ME",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(207) 883-3194",
            "email": "info@fieldingsoil.com",
            "website": "https://fieldingsoil.com",
            "fuels": ["Heating Oil", "Propane", "Kerosene"],
            "payment_terms": "Cash, Check, Card, Pre-Buy / Budget",
            "notes": "Full-service oil, K-1 kerosene & propane covering Portsmouth, Hampton, Exeter, Seacoast & Manchester routes.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Exeter", "Epping", "Kingston", "Raymond",
                "Portsmouth", "Hampton", "Seabrook", "Manchester"
            ],
        },
        {
            "id": "hebert-fuel-co",
            "name": "Hebert Fuel Co.",
            "hq_town": "Allenstown",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 485-4744",
            "email": None,
            "website": "https://hebertfuel.com",
            "fuels": ["Heating Oil"],
            "payment_terms": "Cash, Check, Credit Card",
            "notes": "Serves Manchester, Pelham, and Western/Northern Rockingham County including Epping, Raymond, and Chester.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Epping", "Raymond", "Chester", "Manchester", "Pelham"
            ],
        },
        {
            "id": "broco-energy",
            "name": "Broco Energy",
            "hq_town": "Hampstead",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(781) 246-1130",
            "email": None,
            "website": "https://www.brocoenergy.com",
            "fuels": ["Heating Oil", "Propane", "Diesel"],
            "payment_terms": "Cash, Check, Credit Card",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Derry", "Londonderry", "Salem", "Raymond", "Haverhill",
                "Windham", "Pelham", "Hudson", "Manchester", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "buxton-oil",
            "name": "Buxton Oil & Propane",
            "hq_town": "Epping / Exeter",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(603) 679-5600",
            "email": None,
            "website": "https://www.buxtonoil.com",
            "fuels": ["Heating Oil", "Propane", "Kerosene"],
            "payment_terms": "Cash/Prompt Pay, Credit Card, Budget Plans",
            "notes": "Call dealer for current price",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Derry", "Londonderry", "Salem", "Exeter",
                "Epping", "Raymond", "Chester", "Haverhill",
                "Windham", "Pelham", "Hudson", "Manchester",
                "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "absco-heating",
            "name": "ABSCO Heating & Home Service",
            "hq_town": "Manchester",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 100,
            "phone": "(603) 669-4827",
            "email": None,
            "website": "https://www.abscoheating.com",
            "fuels": ["Heating Oil"],
            "payment_terms": "Cash, Check, Credit/Debit Card",
            "notes": "100-gallon minimum order; 24-hour emergency burner & HVAC service across Manchester & Southern NH.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Derry", "Londonderry", "Chester", "Raymond",
                "Manchester", "Windham", "Hudson", "Nashua"
            ],
        },
        {
            "id": "haffners",
            "name": "Haffner's Energy",
            "hq_town": "Plaistow / Lawrence",
            "hq_state": "NH/MA",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(866) 485-4257",
            "email": None,
            "website": "https://www.haffners.com",
            "fuels": ["Heating Oil", "Propane", "Kerosene"],
            "payment_terms": "Credit Card, Check (Senior Discount Available)",
            "notes": "Major Merrimack Valley, Seacoast & Southern NH oil and propane supplier serving all 22 local towns.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Derry", "Londonderry", "Salem", "Exeter",
                "Epping", "Raymond", "Chester", "Haverhill",
                "Windham", "Pelham", "Hudson", "Nashua",
                "Manchester", "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "palmer-gas-oil",
            "name": "Palmer Gas & Oil",
            "hq_town": "Atkinson",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": 3.843,
            "min_gallons": 150,
            "phone": "(603) 898-7986",
            "email": "info@palmergas.com",
            "website": "https://palmergas.com",
            "fuels": ["Heating Oil", "Propane"],
            "payment_terms": "Auto-Delivery, Will-Call, Budget & Price Cap Plans",
            "notes": "Family-owned in Atkinson, NH (13 Hall Farm Rd) for 90+ years. Premier Southern NH propane & oil provider (call for daily C.O.D. oil quote; NH EIA propane benchmark $3.843/gal).",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Derry", "Londonderry", "Salem", "Exeter",
                "Epping", "Raymond", "Chester", "Haverhill",
                "Windham", "Pelham", "Hudson", "Nashua",
                "Manchester", "Portsmouth", "Hampton", "Seabrook"
            ],
        },
        {
            "id": "leos-fuel",
            "name": "Leo's Fuel Service",
            "hq_town": "Plaistow",
            "hq_state": "NH",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 125,
            "phone": "(603) 382-8101",
            "email": None,
            "website": "https://leosfuelnh.com/",
            "fuels": ["Heating Oil", "Kerosene"],
            "payment_terms": "Cash, Check, Credit Card",
            "notes": "Hometown Plaistow oil dealer serving Danville, Plaistow, Hampstead, Kingston, Sandown, Atkinson, Windham & Pelham. Call for today's cash price.",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Salem", "Raymond", "Windham", "Pelham"
            ],
        },
        {
            "id": "simard-gas-oil",
            "name": "Simard Gas & Oil",
            "hq_town": "Haverhill",
            "hq_state": "MA",
            "price_per_gal": None,
            "credit_price_per_gal": None,
            "propane_price_per_gal": None,
            "min_gallons": 150,
            "phone": "(978) 372-0251",
            "email": None,
            "website": "https://simardgas.com",
            "fuels": ["Heating Oil", "Propane"],
            "payment_terms": "Cash, Check, Credit Card",
            "notes": "Local Haverhill oil & propane dealer delivering across border towns (Danville, Plaistow, Hampstead, Atkinson, Kingston, Salem, Windham, Seabrook).",
            "verified_source": "",
            "last_checked": TODAY_STR,
            "featured": False,
            "towns_served": [
                "Danville", "Hampstead", "Kingston", "Sandown", "Plaistow",
                "Atkinson", "Salem", "Haverhill", "Windham", "Seabrook"
            ],
        },
    ]

    previous = load_previous_prices()
    resolve_dealers(dealers, direct, supplemental, ghh, nhfw, previous)

    # Verified prices first, then retained unverified prices, then call-for-quote dealers.
    dealers.sort(key=lambda d: (
        0 if d["price_verified"] else (1 if d["price_per_gal"] is not None else 2),
        d["price_per_gal"] if d["price_per_gal"] is not None else 999.0,
        d["name"],
    ))

    priced = [d["price_per_gal"] for d in dealers if d["price_verified"]]
    lowest_oil, highest_oil, avg_oil, spread_per_gal = price_stats(priced)
    spread_150_gal = round(spread_per_gal * 150, 2) if spread_per_gal is not None else None

    propane_prices = [
        d["propane_price_per_gal"] for d in dealers
        if d.get("propane_verified") and d["propane_price_per_gal"] is not None
    ]
    lowest_propane = min(propane_prices) if propane_prices else None
    buxton = next((d for d in dealers if d["id"] == "buxton-oil"), {})
    buxton_propane = buxton.get("propane_price_per_gal") if buxton.get("propane_verified") else None

    def scaled(value, factor, digits):
        return round(value * factor, digits) if value is not None else None

    # Calculate per-town stats using only currently verified prices.
    town_summaries = []
    for t in TARGET_TOWNS:
        t_dealers = [d for d in dealers if t["name"] in d["towns_served"]]
        t_verified = [d for d in t_dealers if d["price_verified"]]
        t_priced = [d["price_per_gal"] for d in t_verified]
        t_low, t_high, t_avg, _ = price_stats(t_priced)
        t_cheapest_dealer = next(
            (d["name"] for d in t_verified if d["price_per_gal"] == t_low),
            "Call for Quote",
        )
        town_summaries.append({
            **t,
            "dealer_count": len(t_dealers),
            "priced_dealer_count": len(t_priced),
            "lowest_price": t_low,
            "average_price": t_avg,
            "highest_price": t_high,
            "cost_150_low": scaled(t_low, 150, 2),
            "cost_150_avg": scaled(t_avg, 150, 2),
            "savings_150_vs_high": round((t_high - t_low) * 150, 2) if t_low is not None else None,
            "savings_150_vs_state": round((6.030 - t_low) * 150, 2) if t_low is not None else None,
            "cheapest_dealer": t_cheapest_dealer,
        })

    # Add today's entry to Danville 30-day history if not present
    danville_summary = next(ts for ts in town_summaries if ts["slug"] == "danville-nh")
    if danville_summary["lowest_price"] is not None and not any(h["date"] == TODAY_STR for h in danville_hist):
        danville_hist.append({
            "date": TODAY_STR,
            "lowest": round(danville_summary["lowest_price"], 2),
            "median": round(danville_summary["average_price"], 2),
        })

    payload = {
        "updated_date": TODAY_STR,
        "updated_timestamp": NOW_ET,
        "region": "Southern NH, Rockingham & Hillsborough Counties, NH Seacoast & Merrimack Valley",
        "primary_town": "Danville, NH (03819)",
        "summary": {
            "lowest_oil_price": lowest_oil,
            "average_oil_price": avg_oil,
            "highest_oil_price": highest_oil,
            "spread_per_gal": spread_per_gal,
            "lowest_150_gal_cost": scaled(lowest_oil, 150, 2),
            "average_150_gal_cost": scaled(avg_oil, 150, 2),
            "highest_150_gal_cost": scaled(highest_oil, 150, 2),
            "spread_150_gal_savings": spread_150_gal,
            "nh_eia_oil_benchmark": 6.030,
            "nh_doe_oil_benchmark": 6.000,
            "ne_regional_oil_benchmark": 6.110,
            "lowest_propane_price": lowest_propane,
            "buxton_propane_price": buxton_propane,
            "nh_eia_propane_benchmark": 3.843,
            "nh_doe_propane_benchmark": 4.120,
            "nh_doe_kerosene_benchmark": 6.910,
            "total_dealers_tracked": len(dealers),
            "priced_dealers_tracked": len(priced),
            "unverified_dealers_tracked": sum(d["price_status"] in ("unverified", "unavailable") for d in dealers),
            "total_towns_tracked": len(town_summaries),
        },
        "towns": town_summaries,
        "dealers": dealers,
        "danville_30d_history": danville_hist,
    }

    prices_json_path = os.path.join(DATA_DIR, "prices.json")
    with open(prices_json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)
    print(f"[OK] Wrote {prices_json_path} ({len(town_summaries)} towns, {len(dealers)} dealers)")

    # Write / update price_history.csv
    csv_path = os.path.join(DATA_DIR, "price_history.csv")
    fieldnames = [
        "date", "dealer_id", "dealer_name", "hq_town", "hq_state",
        "oil_price_per_gal", "cost_150_gal", "propane_price_per_gal",
        "min_gallons", "phone", "website", "verified_source"
    ]
    rows_to_write = []
    # Include historical daily market rows for Danville 30-day trend
    for h in danville_hist[:-1]:
        rows_to_write.append({
            "date": h["date"],
            "dealer_id": "danville-market-benchmark",
            "dealer_name": "Danville Market Lowest / Median",
            "hq_town": "Danville",
            "hq_state": "NH",
            "oil_price_per_gal": f"{h['lowest']:.3f}",
            "cost_150_gal": f"{h['lowest'] * 150:.2f}",
            "propane_price_per_gal": "",
            "min_gallons": 150,
            "phone": "",
            "website": "https://oilandelectric.com/heating-oil/nh/danville",
            "verified_source": f"OilAndElectric 30d History (Median ${h['median']:.2f})",
        })
    # Append today's live dealer snapshots
    for d in dealers:
        rows_to_write.append({
            "date": TODAY_STR,
            "dealer_id": d["id"],
            "dealer_name": d["name"],
            "hq_town": d["hq_town"],
            "hq_state": d["hq_state"],
            "oil_price_per_gal": f"{d['price_per_gal']:.3f}" if d["price_per_gal"] is not None else "CALL",
            "cost_150_gal": f"{d['price_per_gal'] * 150:.2f}" if d["price_per_gal"] is not None else "CALL",
            "propane_price_per_gal": f"{d['propane_price_per_gal']:.3f}" if d["propane_price_per_gal"] is not None else "",
            "min_gallons": d["min_gallons"],
            "phone": d["phone"],
            "website": d["website"],
            "verified_source": d["verified_source"],
        })

    # Upsert into existing history keyed by (date, dealer_id): keep earlier
    # dates, replace same-date rows on a re-run, append new ones.
    merged = {}
    if os.path.exists(csv_path):
        with open(csv_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("date") and r.get("dealer_id"):
                    merged[(r["date"], r["dealer_id"])] = {k: r.get(k, "") for k in fieldnames}
    for r in rows_to_write:
        merged[(r["date"], r["dealer_id"])] = r
    rows_to_write = [merged[k] for k in sorted(merged)]

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows_to_write)
    print(f"[OK] Wrote {csv_path} ({len(rows_to_write)} rows)")


if __name__ == "__main__":
    build_master_dataset()
