"""Collect ALL financial report disclosures from 2017-01-01 to today.

Iterates month-by-month. Saves combined list to disclosures.json.
Resumable: skips months whose chunk file already exists.
"""
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from datetime import date
import calendar
import time
import json
import os
import sys

CHUNKS_DIR = r"C:\Users\Emircan\kap_reports\chunks"
OUTPUT_FILE = r"C:\Users\Emircan\kap_reports\disclosures.json"
LOG_FILE = r"C:\Users\Emircan\kap_reports\logs\collect.log"

os.makedirs(CHUNKS_DIR, exist_ok=True)
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(line + "\n")

# Build month-chunks from 2017-01 to today
def month_chunks(start=(2017, 1), end=None):
    if end is None:
        today = date.today()
        end = (today.year, today.month)
    y, m = start
    while (y, m) <= end:
        last_day = calendar.monthrange(y, m)[1]
        yield (date(y, m, 1), date(y, m, last_day))
        m += 1
        if m > 12:
            m = 1
            y += 1

JS = r"""
const cb = arguments[arguments.length - 1];
const fromDate = arguments[0];
const toDate = arguments[1];
const payload = {
    fromDate, toDate,
    memberType: "IGS",
    mkkMemberOidList: [], inactiveMkkMemberOidList: [],
    disclosureClass: "FR",
    subjectList: [], isLate: "",
    mainSector: "", sector: "", subSector: "",
    marketOid: "", index: "",
    bdkReview: "", bdkMemberOidList: [],
    year: "", term: "", ruleType: "", period: "",
    fromSrc: false, srcCategory: "",
    disclosureIndexList: []
};
fetch("/tr/api/disclosure/members/byCriteria", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(payload),
    credentials: "include"
}).then(async r => {
    const text = await r.text();
    cb({status: r.status, body: text});
}).catch(e => cb({status: -1, error: String(e)}));
"""

def main():
    log("Launching Chrome...")
    opts = Options()
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--window-size=1400,900")
    # Non-headless: KAP API rejects fetch from headless Chrome (always returns -1)
    driver = webdriver.Chrome(options=opts)
    driver.command_executor._client_config.timeout = 600
    driver.set_page_load_timeout(120)
    driver.set_script_timeout(600)

    log("Opening KAP page...")
    driver.get("https://www.kap.org.tr/tr/bildirim-sorgu")
    time.sleep(8)  # let JS framework + cookies fully settle
    log(f"Page loaded: {driver.current_url}")

    chunks = list(month_chunks())
    log(f"Total month-chunks to process: {len(chunks)}")

    all_items = []
    for i, (fd, td) in enumerate(chunks, 1):
        chunk_file = os.path.join(CHUNKS_DIR, f"{fd.strftime('%Y-%m')}.json")
        if os.path.exists(chunk_file):
            with open(chunk_file, encoding="utf-8") as f:
                cached = json.load(f)
            log(f"[{i}/{len(chunks)}] {fd} -> cached, {len(cached)} items")
            all_items.extend(cached)
            continue

        from_str = fd.strftime("%Y-%m-%d")
        to_str = td.strftime("%Y-%m-%d")
        attempts = 0
        while attempts < 3:
            attempts += 1
            try:
                t0 = time.time()
                result = driver.execute_async_script(JS, from_str, to_str)
                elapsed = time.time() - t0
                if result.get("status") != 200:
                    log(f"[{i}/{len(chunks)}] {from_str}: bad status {result.get('status')}, retrying ({attempts})")
                    time.sleep(5)
                    continue
                data = json.loads(result["body"])
                if not isinstance(data, list):
                    log(f"[{i}/{len(chunks)}] {from_str}: unexpected type {type(data)}, skipping")
                    data = []
                with open(chunk_file, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                log(f"[{i}/{len(chunks)}] {from_str}..{to_str}: {len(data)} items in {elapsed:.1f}s")
                all_items.extend(data)
                break
            except Exception as e:
                log(f"[{i}/{len(chunks)}] {from_str}: error: {type(e).__name__}: {str(e)[:100]} (attempt {attempts})")
                time.sleep(5)
                if attempts >= 3:
                    log(f"  GIVING UP on {from_str}")

        # Brief pause between requests
        time.sleep(0.3)

    driver.quit()

    log(f"\nTotal items collected: {len(all_items)}")

    # Deduplicate by disclosureIndex
    seen = set()
    unique = []
    for item in all_items:
        idx = item.get("disclosureIndex")
        if idx and idx not in seen:
            seen.add(idx)
            unique.append(item)
    log(f"After dedup: {len(unique)}")

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(unique, f, ensure_ascii=False, indent=None)
    log(f"Saved to {OUTPUT_FILE}")

if __name__ == "__main__":
    main()
