"""
ASCENT — CCMT Seat Mapping Scraper (writes JSON files only; MongoDB is NOT touched)

Page: "View Mapping of [Institute, Department, PG Program] VS
       [GATE Paper & Qualifying Degree]"   (SeatMapping.aspx)

For every CS/DA programme at every NIT it records which GATE papers
(and qualifying degrees) the programme accepts, per group.

Run from the backend folder, with the venv active.

Step 1 - probe (about 2 minutes, one programme only):
    python app/seat_mapping_scraper.py --url "<page link>" --year 2026 --probe

Step 2 - full run (resumable: run it again and it continues where it stopped):
    python app/seat_mapping_scraper.py --url "<page link>" --year 2026

Output:
    data/raw/seat_mapping_<year>.jsonl      one line per programme/group
    data/raw/seat_mapping_probe.html        probe mode only

Other options:
    --headless            run Chrome without a window
    --all-institutes      do not limit to institutes named "National Institute of Technology"
    --limit-inst N        stop after N institutes (for testing)
"""

import argparse
import json
import os
import sys
import time

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

from app.process_cutoffs import classify_programme

P = "ctl00_ContentPlaceHolder1_"
SEL = {
    "inst": P + "ddlInstitutes",
    "dept": P + "ddlDepartment",
    "prog": P + "ddlMEProgram",
    "group": P + "ddlGroupList",
}
RAW_DIR = os.path.join(BASE, "data", "raw")
PAUSE = 1.5          # seconds to let the page settle after each postback
POSTBACK_WAIT = 12   # seconds to wait for the page to reload


# ── Driver ────────────────────────────────────────────────

def get_driver(headless: bool):
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--window-size=1400,1000")
    chrome_bin = os.environ.get("CHROME_BIN")
    if chrome_bin:
        options.binary_location = chrome_bin
    driver_path = os.environ.get("CHROMEDRIVER")
    if driver_path:
        service = Service(driver_path)
    else:
        service = Service(ChromeDriverManager().install())
    return webdriver.Chrome(service=service, options=options)


# ── Dropdown helpers ──────────────────────────────────────

def get_options(driver, sel_id):
    """[(value, text), ...] of a dropdown, placeholders removed."""
    raw = driver.execute_script(
        """
        var s = document.getElementById(arguments[0]);
        if (!s) { return []; }
        return Array.from(s.options).map(function (o) {
            return [o.value, o.text.trim()];
        });
        """,
        sel_id,
    )
    out = []
    for value, text in raw:
        low = text.lower()
        if value in ("", "0", "-1"):
            continue
        if low.startswith("--select") or low.startswith("select an option"):
            continue
        if low == "all":
            continue
        out.append((value, text))
    return out


def has_option(driver, sel_id, value):
    return bool(driver.execute_script(
        """
        var s = document.getElementById(arguments[0]);
        var want = arguments[1];
        if (!s) { return false; }
        return Array.from(s.options).some(function (o) { return o.value === want; });
        """,
        sel_id,
        value,
    ))


def choose(driver, sel_id, value):
    """Set a dropdown and wait for the ASP.NET postback to finish."""
    old_html = driver.find_element(By.TAG_NAME, "html")
    driver.execute_script(
        """
        var s = document.getElementById(arguments[0]);
        s.value = arguments[1];
        s.dispatchEvent(new Event('change', { bubbles: true }));
        """,
        sel_id,
        value,
    )
    try:
        WebDriverWait(driver, POSTBACK_WAIT).until(EC.staleness_of(old_html))
    except TimeoutException:
        pass  # partial postback: the page was not replaced
    WebDriverWait(driver, 30).until(
        lambda d: d.execute_script("return document.readyState") == "complete"
    )
    time.sleep(PAUSE)


def click_submit_if_any(driver):
    """Some versions need a Show/View/Search button after the last dropdown."""
    for el in driver.find_elements(By.CSS_SELECTOR, "input[type=submit], input[type=button], button"):
        label = (el.get_attribute("value") or el.text or "").strip().lower()
        if label in ("show", "view", "search", "submit", "get", "go", "view mapping", "show mapping"):
            try:
                el.click()
                time.sleep(PAUSE + 1)
                return True
            except WebDriverException:
                return False
    return False


def read_tables(driver):
    soup = BeautifulSoup(driver.page_source, "html.parser")
    tables = []
    for t in soup.find_all("table"):
        rows = []
        for tr in t.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])]
            if any(cells):
                rows.append(cells)
        if rows:
            tables.append(rows)
    return tables


# ── Chain restore (after a failed step) ───────────────────

def restore(driver, url, chain):
    driver.get(url)
    time.sleep(PAUSE + 2)
    for key, value in chain:
        choose(driver, SEL[key], value)


# ── Main scrape ───────────────────────────────────────────

def load_done(path):
    done = set()
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    done.add((r["inst"][0], r["dept"][0], r["prog"][0],
                              r["group"][0] if r["group"] else ""))
                except (ValueError, KeyError):
                    continue
    return done


def scrape(driver, url, year, probe, all_institutes, limit_inst):
    os.makedirs(RAW_DIR, exist_ok=True)
    out_path = os.path.join(RAW_DIR, f"seat_mapping_{year}.jsonl")
    done = set() if probe else load_done(out_path)
    out = None if probe else open(out_path, "a", encoding="utf-8")

    driver.get(url)
    time.sleep(PAUSE + 3)

    institutes = get_options(driver, SEL["inst"])
    if not all_institutes:
        institutes = [i for i in institutes if "national institute of technology" in i[1].lower()]
    print(f"Institutes to scrape: {len(institutes)}")
    if limit_inst:
        institutes = institutes[:limit_inst]

    saved = 0
    for n_inst, (iv, it) in enumerate(institutes, 1):
        print(f"\n[{n_inst}/{len(institutes)}] {it}")
        try:
            choose(driver, SEL["inst"], iv)
            depts = get_options(driver, SEL["dept"])
        except WebDriverException as e:
            print(f"   institute failed ({e.__class__.__name__}), restoring")
            restore(driver, url, [])
            choose(driver, SEL["inst"], iv)
            depts = get_options(driver, SEL["dept"])

        for dv, dt in depts:
            try:
                choose(driver, SEL["dept"], dv)
                progs = get_options(driver, SEL["prog"])
            except WebDriverException:
                restore(driver, url, [("inst", iv)])
                choose(driver, SEL["dept"], dv)
                progs = get_options(driver, SEL["prog"])

            keep = [(pv, pt) for pv, pt in progs if classify_programme(pt) is not None]
            for pv, pt in keep:
                try:
                    choose(driver, SEL["prog"], pv)
                    groups = get_options(driver, SEL["group"])
                except WebDriverException:
                    restore(driver, url, [("inst", iv), ("dept", dv)])
                    choose(driver, SEL["prog"], pv)
                    groups = get_options(driver, SEL["group"])

                # the page offers "ALL" groups: one postback instead of one per group
                if has_option(driver, SEL["group"], "ALL"):
                    targets = [("ALL", "All groups")]
                else:
                    targets = groups if groups else [None]
                for g in targets:
                    key = (iv, dv, pv, g[0] if g else "")
                    if key in done:
                        continue
                    if g:
                        try:
                            choose(driver, SEL["group"], g[0])
                        except WebDriverException:
                            restore(driver, url, [("inst", iv), ("dept", dv), ("prog", pv)])
                            choose(driver, SEL["group"], g[0])
                    tables = read_tables(driver)
                    if not any(len(t) > 1 for t in tables):
                        if click_submit_if_any(driver):
                            tables = read_tables(driver)

                    rec = {
                        "year": year,
                        "inst": [iv, it],
                        "dept": [dv, dt],
                        "prog": [pv, pt],
                        "group": [g[0], g[1]] if g else [],
                        "tables": tables,
                    }
                    saved += 1
                    n_rows = sum(len(t) for t in tables)
                    print(f"   {dt[:35]} | {pt[:45]} | {g[1] if g else '-'} "
                          f"-> {len(tables)} tables, {n_rows} rows")
                    if probe:
                        with open(os.path.join(RAW_DIR, "seat_mapping_probe.html"),
                                  "w", encoding="utf-8") as f:
                            f.write(driver.page_source)
                        with open(os.path.join(RAW_DIR, "seat_mapping_probe.json"),
                                  "w", encoding="utf-8") as f:
                            json.dump(rec, f, indent=2, ensure_ascii=False)
                        print("\nProbe saved: data/raw/seat_mapping_probe.html and "
                              "seat_mapping_probe.json  -> send me both.")
                        return saved
                    out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    out.flush()
    if out:
        out.close()
    return saved


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--year", required=True, type=int)
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--all-institutes", action="store_true")
    ap.add_argument("--limit-inst", type=int, default=0)
    a = ap.parse_args()

    driver = get_driver(a.headless)
    try:
        saved = scrape(driver, a.url, a.year, a.probe, a.all_institutes, a.limit_inst)
        print(f"\nDone. Records written this run: {saved}")
    finally:
        driver.quit()


if __name__ == "__main__":
    main()