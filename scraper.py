"""
Redfin Real Estate Scraper — 100% Selenium
Every network call (autocomplete, gis-csv) runs INSIDE the real
Chrome browser via JavaScript, so TLS fingerprinting is bypassed.
"""

import json
import re
import csv
import io
import time
import threading
import logging
from typing import Optional

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    TimeoutException, NoSuchElementException, WebDriverException
)
from webdriver_manager.chrome import ChromeDriverManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Constants
# ─────────────────────────────────────────────────────────────────────────────

REDFIN = "https://www.redfin.com"

STATUS = {"for_sale": 1, "for_rent": 2, "sold": 9}

SORT = {
    "recommended":   "redfin-recommended-asc",
    "newest":        "days-on-redfin-asc",
    "price_low":     "price-asc",
    "price_high":    "price-desc",
    "sqft":          "square-footage-desc",
    "lot_size":      "lot-sq-ft-desc",
    "price_reduced": "percent-drop-desc",
    "walk_score":    "walk-score-desc",
}

PTYPE = {
    "house": "1", "condo": "2", "townhouse": "3",
    "multifamily": "4", "land": "5", "other": "6",
    "coop": "7", "mobile": "8",
}

# ─────────────────────────────────────────────────────────────────────────────
# Chrome Driver — singleton, thread-safe
# ─────────────────────────────────────────────────────────────────────────────

_driver: Optional[webdriver.Chrome] = None
_lock   = threading.Lock()


def _make_driver(headless: bool = True) -> webdriver.Chrome:
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--window-size=1440,900")
    opts.add_argument("--lang=en-US,en")
    opts.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    )
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.set_capability("goog:loggingPrefs", {"performance": "ALL"})

    svc    = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=svc, options=opts)

    # Remove webdriver property to avoid bot detection
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {"source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined})"}
    )
    driver.set_page_load_timeout(40)
    driver.set_script_timeout(40)
    log.info("Chrome launched (headless=%s)", headless)
    return driver


def get_driver(headless: bool = True) -> webdriver.Chrome:
    global _driver
    with _lock:
        if _driver is None:
            _driver = _make_driver(headless)
        return _driver


def quit_driver():
    global _driver
    with _lock:
        if _driver:
            try:
                _driver.quit()
            except Exception:
                pass
            _driver = None
            log.info("Chrome closed.")


# ─────────────────────────────────────────────────────────────────────────────
# Low-level: run JS fetch() inside the browser
# ─────────────────────────────────────────────────────────────────────────────

_JS_FETCH = """
var done = arguments[arguments.length - 1];
fetch(arguments[0], {
    method: "GET",
    credentials: "include",
    headers: {
        "accept": "*/*",
        "accept-language": "en-US,en;q=0.9",
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-origin"
    }
})
.then(r => r.text())
.then(t  => done({ok: true,  text: t}))
.catch(e => done({ok: false, err:  e.toString()}));
"""


def _browser_fetch(url: str) -> Optional[str]:
    """
    Execute a GET request from inside the Chrome session.
    Returns the response body text, or None on failure.
    """
    driver = get_driver()
    try:
        res = driver.execute_async_script(_JS_FETCH, url)
        if not res:
            log.warning("browser_fetch → no result for %s", url[:80])
            return None
        if not res.get("ok"):
            log.error("browser_fetch error: %s  url=%s", res.get("err"), url[:80])
            return None
        text = res.get("text", "")
        log.info("browser_fetch ← %d bytes  url=%s…", len(text), url[:80])
        return text or None
    except Exception as exc:
        log.error("browser_fetch exception: %s", exc)
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Autocomplete — all via Selenium
# ─────────────────────────────────────────────────────────────────────────────

def search_location(query: str) -> list[dict]:
    """
    Resolve a query string to Redfin location candidates.
    Uses Selenium + browser JS (no requests library at all).
    Returns list of dicts with keys: name, subName, url, type, id.
    """
    driver  = get_driver()

    # Make sure we're on Redfin so same-origin fetch works
    if "redfin.com" not in driver.current_url:
        driver.get(REDFIN)
        time.sleep(2)

    ac_url = (
        f"https://www.redfin.com/stingray/do/location-autocomplete"
        f"?location={query.replace(' ', '%20')}&v=2&al=1&iss=false&ooa=true"
    )
    text = _browser_fetch(ac_url)
    if not text:
        return []

    try:
        raw = text.strip()
        if raw.startswith("{}&&"):
            raw = raw[4:]
        data    = json.loads(raw)
        payload = data.get("payload", {})
        results: list[dict] = []

        exact = payload.get("exactMatch")
        if exact:
            results.append({
                "name":    exact.get("name", ""),
                "subName": exact.get("subName", ""),
                "url":     exact.get("url", ""),
                "type":    exact.get("type", ""),
                "id":      str(exact.get("id", {}).get("tableId", "")),
            })

        for section in payload.get("sections", []):
            for row in section.get("rows", []):
                results.append({
                    "name":    row.get("name", ""),
                    "subName": row.get("subName", ""),
                    "url":     row.get("url", ""),
                    "type":    row.get("type", ""),
                    "id":      str(row.get("id", {}).get("tableId", "")),
                })
        return results
    except Exception as exc:
        log.error("search_location parse error: %s", exc)
        return []


# ─────────────────────────────────────────────────────────────────────────────
# Navigate to a city page and extract region info
# ─────────────────────────────────────────────────────────────────────────────

def _region_from_url(url: str) -> tuple[str, str, str]:
    """
    Extract (region_id, region_type, market) from a Redfin listings URL.
    e.g.  https://www.redfin.com/city/30818/TX/Austin
           → ('30818', '6', 'austin')
    """
    patterns = [
        (r"/city/(\d+)/[A-Z]{2}/([^/?#]+)",        "6"),
        (r"/zipcode/(\d+)/[A-Z]{2}/([^/?#]+)",      "2"),
        (r"/county/(\d+)/[A-Z]{2}/([^/?#]+)",       "5"),
        (r"/state/(\d+)/([^/?#]+)",                 "1"),
        (r"/neighborhood/(\d+)/[A-Z]{2}/([^/?#]+)", "10"),
    ]
    for pat, rtype in patterns:
        m = re.search(pat, url)
        if m:
            market = m.group(2).lower().replace("_", "-")
            return m.group(1), rtype, market
    return "", "", ""


def navigate_to_location(query: str) -> tuple[str, str, str]:
    """
    Open Redfin, search for `query`, land on the listings page,
    and return (region_id, region_type, market).
    Uses real Selenium interaction with the search box.
    """
    driver = get_driver()
    log.info("Navigating to Redfin for: '%s'", query)

    driver.get(REDFIN)
    time.sleep(2.5)

    # ── find the search input ──────────────────────────────────────
    box = None
    for sel in [
        "input[type='search']",
        "input[placeholder*='City']",
        "input[placeholder*='Search']",
        "input[placeholder*='Enter']",
        "#searchInputId",
        ".HomePageSearchInput input",
        "input",
    ]:
        try:
            elems = driver.find_elements(By.CSS_SELECTOR, sel)
            visible = [e for e in elems if e.is_displayed()]
            if visible:
                box = visible[0]
                log.info("Found search box via: %s", sel)
                break
        except Exception:
            continue

    if not box:
        raise RuntimeError("Could not locate Redfin search input.")

    # ── type the query character by character ──────────────────────
    box.click()
    time.sleep(0.4)
    box.clear()
    for ch in query:
        box.send_keys(ch)
        time.sleep(0.07)
    time.sleep(2.8)   # let autocomplete appear

    # ── click the first suggestion ─────────────────────────────────
    clicked = False
    for sel in [
        "[role='listbox'] [role='option']",
        "[role='option']",
        ".autocomplete-row",
        "[class*='SearchLocations'] li",
        "[class*='autocomplete'] li",
        "[class*='suggestion']",
        "ul[class*='Search'] li",
    ]:
        try:
            items = WebDriverWait(driver, 4).until(
                EC.presence_of_all_elements_located((By.CSS_SELECTOR, sel))
            )
            if items:
                log.info("Clicking suggestion: '%s'", items[0].text[:60])
                items[0].click()
                clicked = True
                break
        except TimeoutException:
            continue
        except Exception:
            continue

    if not clicked:
        log.warning("No autocomplete found — pressing Enter.")
        box.send_keys(Keys.RETURN)

    # ── wait for the listings URL ──────────────────────────────────
    try:
        WebDriverWait(driver, 15).until(
            lambda d: any(
                pat in d.current_url
                for pat in ["/city/", "/zipcode/", "/county/",
                            "/neighborhood/", "/state/"]
            )
        )
    except TimeoutException:
        log.warning("URL did not change to a city page in time. URL: %s",
                    driver.current_url)

    time.sleep(2)
    landed = driver.current_url
    log.info("Landed on: %s", landed)

    region_id, region_type, market = _region_from_url(landed)
    if not region_id:
        log.error("Could not parse region from URL: %s", landed)
    else:
        log.info("Region id=%s type=%s market=%s", region_id, region_type, market)

    return region_id, region_type, market


# ─────────────────────────────────────────────────────────────────────────────
# GIS-CSV fetch via browser JS
# ─────────────────────────────────────────────────────────────────────────────

def _build_gis_url(
    region_id: str,
    region_type: str,
    market: str,
    status_code: int,
    uipt: str,
    ord_val: str,
    page: int,
    num_homes: int = 350,
    **filters,
) -> str:
    """Build the exact gis-csv URL Redfin's own frontend uses."""
    params = {
        "al":                   "1",
        "include_nearby_homes": "true",
        "market":               market,
        "mpt":                  "99",
        "num_homes":            num_homes,
        "ord":                  ord_val,
        "page_number":          page,
        "region_id":            region_id,
        "region_type":          region_type,
        "sf":                   "1,2,3,5,6,7",
        "start":                (page - 1) * num_homes,
        "status":               status_code,
        "uipt":                 uipt,
        "v":                    "8",
    }
    # optional filters
    for key, val in filters.items():
        if val is not None:
            params[key] = val

    if status_code == 9:               # sold
        params["sold_within_days"] = 90

    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return f"https://www.redfin.com/stingray/api/gis-csv?{qs}"


# ─────────────────────────────────────────────────────────────────────────────
# CSV parsing & normalisation
# ─────────────────────────────────────────────────────────────────────────────

def _parse_csv(text: str) -> list[dict]:
    """Parse Redfin CSV, skipping disclaimer / empty rows."""
    reader = csv.DictReader(io.StringIO(text))
    rows   = []
    for row in reader:
        # Coerce None → "" for every cell (Redfin sometimes emits null cells)
        safe_row = {k: (v or "") for k, v in row.items()}
        addr = safe_row.get("ADDRESS", "").strip()
        if not addr or "MLS rules" in addr or "accordance" in addr:
            continue
        rows.append({k.strip(): v.strip() for k, v in safe_row.items()})
    return rows


def _normalise(raw: dict) -> dict:
    """Flatten a raw CSV row into a clean listing dict."""
    def g(k, default="N/A"):
        v = raw.get(k, "")
        return v.strip() if v and v.strip() else default

    price_raw   = g("PRICE", "0")
    price_clean = re.sub(r"[^\d.]", "", price_raw)

    # URL column key is very long — find it by prefix
    url_path = ""
    for k, v in raw.items():
        if k.strip().upper().startswith("URL"):
            url_path = v.strip()
            break

    return {
        "id":            g("MLS#", g("LISTING ID", "?")),
        "address":       g("ADDRESS"),
        "city":          g("CITY"),
        "state":         g("STATE OR PROVINCE"),
        "zip":           g("ZIP OR POSTAL CODE"),
        "price":         price_raw,
        "price_num":     float(price_clean) if price_clean else 0,
        "beds":          g("BEDS"),
        "baths":         g("BATHS"),
        "sqft":          g("SQUARE FEET"),
        "lot_size":      g("LOT SIZE"),
        "year_built":    g("YEAR BUILT"),
        "days_on_mkt":   g("DAYS ON MARKET"),
        "price_sqft":    g("$/SQUARE FEET"),
        "hoa":           g("HOA/MONTH"),
        "property_type": g("PROPERTY TYPE"),
        "sale_type":     g("SALE TYPE"),
        "status":        g("STATUS"),
        "listing_date":  g("ORIGINAL LIST DATE", g("SOLD DATE", "")),
        "url":           REDFIN + url_path if url_path else "",
        "latitude":      g("LATITUDE"),
        "longitude":     g("LONGITUDE"),
        "source":        g("SOURCE"),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

def scrape(
    location: str,
    *,
    status: str                        = "for_sale",
    min_price: Optional[int]           = None,
    max_price: Optional[int]           = None,
    min_beds:  Optional[int]           = None,
    max_beds:  Optional[int]           = None,
    min_baths: Optional[float]         = None,
    max_baths: Optional[float]         = None,
    min_sqft:  Optional[int]           = None,
    max_sqft:  Optional[int]           = None,
    property_types: Optional[list[str]]= None,
    sort_order: str                    = "recommended",
    max_pages:  int                    = 2,
    headless:   bool                   = True,
) -> list[dict]:
    """
    End-to-end Redfin scraper using only Selenium + browser JS.

    1. Opens Chrome (or reuses existing session).
    2. Navigates to Redfin, searches for `location`.
    3. Calls the gis-csv API from inside the browser (inherits cookies / TLS).
    4. Returns a list of clean listing dicts.
    """
    log.info("scrape('%s')  status=%s  pages=%d", location, status, max_pages)

    status_code = STATUS.get(status, 1)
    ord_val     = SORT.get(sort_order, "redfin-recommended-asc")
    uipt        = (
        ",".join(PTYPE[t] for t in property_types if t in PTYPE)
        if property_types else "1,2,3,4,5,6,7,8"
    )

    # Step 1 — open browser and navigate
    _make_driver_if_needed(headless)
    region_id, region_type, market = navigate_to_location(location)
    if not region_id:
        return []

    # Step 2 — fetch pages
    result:  list[dict] = []
    seen:    set[str]   = set()

    # Optional filter dict (only non-None values)
    filters = {
        k: v for k, v in {
            "min_price":     min_price,
            "max_price":     max_price,
            "min_num_beds":  min_beds,
            "max_num_beds":  max_beds,
            "min_num_baths": min_baths,
            "max_num_baths": max_baths,
            "min_sqft":      min_sqft,
            "max_sqft":      max_sqft,
        }.items() if v is not None
    }

    for page in range(1, max_pages + 1):
        log.info("── page %d / %d ──", page, max_pages)

        url      = _build_gis_url(
            region_id, region_type, market,
            status_code, uipt, ord_val, page,
            **filters
        )
        csv_text = _browser_fetch(url)

        if not csv_text:
            log.warning("Page %d: empty response — stopping.", page)
            break

        rows = _parse_csv(csv_text)
        if not rows:
            log.info("Page %d: no valid rows — stopping.", page)
            break

        added = 0
        for raw in rows:
            listing = _normalise(raw)
            key     = listing["id"] + "|" + listing["address"]
            if key not in seen:
                seen.add(key)
                result.append(listing)
                added += 1

        log.info("Page %d: %d rows → %d new  (total %d)",
                 page, len(rows), added, len(result))

        if len(rows) < 50:          # definitely the last page
            break

        time.sleep(1.5)

    log.info("Done — %d unique listings.", len(result))
    return result


def _make_driver_if_needed(headless: bool):
    """Ensure Chrome is alive with the requested headless setting."""
    global _driver
    with _lock:
        if _driver is not None:
            try:                        # quick health-check
                _ = _driver.current_url
                return
            except Exception:
                _driver = None
        _driver = _make_driver(headless)


# ─────────────────────────────────────────────────────────────────────────────
# CLI quick-test
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    try:
        listings = scrape(
            "Houston, TX",
            max_price=500_000,
            min_beds=2,
            max_pages=1,
            headless=False,         # show the browser window
        )
        print(f"\n✅  {len(listings)} listings found\n")
        for r in listings[:10]:
            print(f"  {r['price']:>12}  {r['beds']}bd {r['baths']}ba  "
                  f"{r['sqft']:>8} sqft  {r['address']}, {r['city']}")
    finally:
        quit_driver()
