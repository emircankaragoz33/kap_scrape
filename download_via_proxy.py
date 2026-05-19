"""Parallel PDF downloader through rotating free proxies.

- Fetches free HTTP proxies from public lists.
- Tests them quickly via httpbin.org.
- N worker threads, each holds its own proxy. On 429/error, it drops the proxy
  and pulls the next one from a shared pool. When the pool runs low, refreshes.
- Resumable: skips already-downloaded files.
"""
import requests
import json
import os
import re
import time
import random
import threading
from queue import Queue, Empty
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

try:
    from pypdf import PdfReader
    HAVE_PYPDF = True
except ImportError:
    HAVE_PYPDF = False

DISCLOSURES_FILE = r"C:\Users\Emircan\kap_reports\disclosures.json"
REPORTS_DIR = r"C:\Users\Emircan\kap_reports\reports_new"
ALSO_CHECK_DIRS = []
LOG_FILE = r"C:\Users\Emircan\kap_reports\logs\download.log"
FAILED_FILE = r"C:\Users\Emircan\kap_reports\logs\failed.json"
PROXY_CACHE = r"C:\Users\Emircan\kap_reports\logs\proxies.json"

PDF_URL = "https://www.kap.org.tr/tr/api/BildirimPdf/{}"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://www.kap.org.tr/tr/bildirim-sorgu",
    "Accept": "application/pdf,*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
}

PROXY_SOURCES = [
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt",
    "https://raw.githubusercontent.com/clarketm/proxy-list/master/proxy-list-raw.txt",
    "https://raw.githubusercontent.com/ShiftyTR/Proxy-List/master/proxy.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/http.txt",
    "https://api.proxyscrape.com/v2/?request=getproxies&protocol=http&timeout=10000&country=all",
    "https://www.proxy-list.download/api/v1/get?type=http",
    "https://www.proxy-list.download/api/v1/get?type=https",
]

WORKERS = 12                       # parallel downloads (different proxies)
REQUESTS_PER_PROXY = 30
PROXY_TEST_URL = "http://httpbin.org/ip"
PROXY_TEST_TIMEOUT = 6
PROXY_POOL_MIN = 30                # if pool drops below this, refresh
PROXY_TEST_PARALLEL = 60           # parallel proxy validators

os.makedirs(REPORTS_DIR, exist_ok=True)
os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

_log_lock = threading.Lock()
def log(msg):
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    with _log_lock:
        print(line, flush=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")

def safe_name(s):
    if not s:
        return "UNKNOWN"
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(s))
    return s.strip().strip('.')[:80]

def period_label(item):
    rt = item.get("ruleType", "") or ""
    p = item.get("period")
    rt_low = rt.lower()
    if "yıl" in rt_low or "yil" in rt_low: return "Y"
    if "9" in rt: return "9A"
    if "6" in rt: return "6A"
    if "3" in rt: return "3A"
    if p in (0, "0"): return "Y"
    if p in (1, 2, 3): return f"{p*3}A"
    return "X"

def _path_in(base, item, tag):
    code = safe_name(item.get("stockCodes") or item.get("fundCode") or item.get("kapTitle", "UNKNOWN"))
    year = item.get("year") or "0000"
    idx = item.get("disclosureIndex")
    if not idx:
        return None
    return os.path.join(base, str(year), code, f"{code}_{year}_{tag}_{idx}.pdf")

def file_path_for(item, tag=None):
    if tag is None:
        tag = period_label(item)
    return _path_in(REPORTS_DIR, item, tag)

def file_exists_for(item):
    bases = [REPORTS_DIR] + ALSO_CHECK_DIRS
    for base in bases:
        for tag in ("NC", "C", "Y", "X", "3A", "6A", "9A"):
            p = _path_in(base, item, tag)
            if p and os.path.exists(p):
                return True
    return False

def detect_consolidation(pdf_bytes):
    """Read PDF page 1 text and detect Konsolide / Konsolide Olmayan. Returns 'NC', 'C', or 'X'."""
    if not HAVE_PYPDF:
        return "X"
    try:
        r = PdfReader(BytesIO(pdf_bytes))
        if not r.pages:
            return "X"
        t = (r.pages[0].extract_text() or "")[:3000].lower()
        if "konsolide olmayan" in t or "konsolide-olmayan" in t or "non-consolidated" in t:
            return "NC"
        if "konsolide" in t or "consolidated" in t:
            return "C"
    except Exception:
        pass
    return "X"

def fetch_proxy_list():
    log("Fetching proxy lists...")
    seen = set()
    proxies = []
    for url in PROXY_SOURCES:
        try:
            r = requests.get(url, timeout=20)
            if r.status_code != 200:
                continue
            for line in r.text.splitlines():
                m = re.match(r"^(?:https?://)?(\d{1,3}(?:\.\d{1,3}){3}:\d+)\s*$", line.strip())
                if m and m.group(1) not in seen:
                    seen.add(m.group(1))
                    proxies.append(m.group(1))
        except Exception as e:
            pass
    log(f"  total unique candidates: {len(proxies)}")
    return proxies

def test_proxy(proxy):
    try:
        r = requests.get(PROXY_TEST_URL, proxies={"http": f"http://{proxy}", "https": f"http://{proxy}"}, timeout=PROXY_TEST_TIMEOUT)
        return r.status_code == 200 and len(r.content) > 0
    except Exception:
        return False

def find_working_proxies(candidates, target=50, max_test=600):
    log(f"Validating proxies (target {target}, max test {max_test})...")
    random.shuffle(candidates)
    candidates = candidates[:max_test]
    working = []
    with ThreadPoolExecutor(max_workers=PROXY_TEST_PARALLEL) as ex:
        futs = {ex.submit(test_proxy, p): p for p in candidates}
        for fut in futs:
            try:
                if fut.result():
                    working.append(futs[fut])
                    if len(working) >= target:
                        break
            except Exception:
                pass
    log(f"  {len(working)} working proxies validated")
    return working

# Shared state
proxy_q = Queue()
items_q = Queue()
counts_lock = threading.Lock()
counts = {"ok": 0, "cached": 0, "http_err": 0, "not_pdf": 0, "exc": 0, "skip": 0, "429": 0}
bytes_downloaded = 0
failed = []
failed_lock = threading.Lock()
proxy_refresh_lock = threading.Lock()
stop_flag = threading.Event()

def refresh_proxies(min_target=PROXY_POOL_MIN):
    """Fetch+validate proxies and add to queue. Idempotent w/ lock."""
    if not proxy_refresh_lock.acquire(blocking=False):
        return  # another thread is doing it
    try:
        if proxy_q.qsize() >= min_target:
            return
        for attempt in range(5):
            cands = fetch_proxy_list()
            new_working = find_working_proxies(cands, target=80, max_test=800)
            if new_working:
                for p in new_working:
                    proxy_q.put(p)
                with open(PROXY_CACHE, "w", encoding="utf-8") as f:
                    json.dump(new_working, f)
                log(f"  proxy pool refreshed: +{len(new_working)} (queue size now {proxy_q.qsize()})")
                return
            log(f"  proxy refresh attempt {attempt+1}: no working found, sleeping 30s")
            time.sleep(30)
        log("!!! proxy refresh failed 5x — sleeping 5 min")
        time.sleep(300)
    finally:
        proxy_refresh_lock.release()

def worker(worker_id):
    global bytes_downloaded
    sess = requests.Session()
    sess.headers.update(HEADERS)
    proxy = None
    proxy_uses = 0
    while not stop_flag.is_set():
        # get an item
        try:
            item = items_q.get(timeout=2)
        except Empty:
            return
        if item is None:
            items_q.task_done()
            return

        # ensure we have a proxy
        if proxy is None or proxy_uses >= REQUESTS_PER_PROXY:
            try:
                proxy = proxy_q.get(timeout=10)
                proxy_uses = 0
            except Empty:
                # No proxies — trigger refresh
                if proxy_q.qsize() < PROXY_POOL_MIN:
                    refresh_proxies()
                items_q.put(item)
                items_q.task_done()
                continue

        idx = item.get("disclosureIndex")
        if not idx:
            with counts_lock:
                counts["skip"] += 1
            items_q.task_done()
            continue
        if file_exists_for(item):
            with counts_lock:
                counts["cached"] += 1
            items_q.task_done()
            continue

        try:
            r = sess.get(PDF_URL.format(idx), proxies={"http": f"http://{proxy}", "https": f"http://{proxy}"}, timeout=30)
            sc = r.status_code
            if sc == 200 and r.content[:4] == b"%PDF":
                tag = detect_consolidation(r.content)
                path = file_path_for(item, tag)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(r.content)
                with counts_lock:
                    counts["ok"] += 1
                    counts[f"tag_{tag}"] = counts.get(f"tag_{tag}", 0) + 1
                    bytes_downloaded += len(r.content)
                proxy_uses += 1
            elif sc == 429:
                with counts_lock:
                    counts["429"] += 1
                # drop proxy, requeue item
                proxy = None
                items_q.put(item)
            elif sc == 200:
                with counts_lock:
                    counts["not_pdf"] += 1
                with failed_lock:
                    failed.append({"item": item, "kind": "not_pdf", "info": len(r.content)})
                proxy_uses += 1
            else:
                with counts_lock:
                    counts["http_err"] += 1
                with failed_lock:
                    failed.append({"item": item, "kind": "http_err", "info": sc})
                proxy_uses += 1
        except Exception as e:
            # bad proxy
            with counts_lock:
                counts["exc"] += 1
            proxy = None
            items_q.put(item)

        items_q.task_done()

        # if pool getting low, trigger refresh
        if proxy_q.qsize() < PROXY_POOL_MIN:
            t = threading.Thread(target=refresh_proxies, daemon=True)
            t.start()

def main():
    with open(DISCLOSURES_FILE, encoding="utf-8") as f:
        items = json.load(f)
    # Only YEARLY (Yıllık) financial reports from 2017 onward
    def is_yearly(it):
        rt = (it.get("ruleType") or "").lower()
        return "yıl" in rt or "yil" in rt
    items = [it for it in items
             if it.get("disclosureCategory") == "FR"
             and it.get("disclosureIndex")
             and is_yearly(it)
             and (it.get("year") or 0) >= 2017]
    pending = [it for it in items if not file_exists_for(it)]
    log(f"Disclosures: {len(items)} FR | already downloaded: {len(items) - len(pending)} | pending: {len(pending)}")

    # initial proxy fill
    cands = fetch_proxy_list()
    if not cands:
        log("!!! no proxy candidates fetched, aborting")
        return
    initial = find_working_proxies(cands, target=60, max_test=800)
    if len(initial) < 5:
        log(f"!!! only {len(initial)} working proxies — try again")
        time.sleep(30)
        more = find_working_proxies(cands, target=60, max_test=800)
        initial += more
    if not initial:
        log("!!! no working proxies — aborting")
        return
    for p in initial:
        proxy_q.put(p)
    with open(PROXY_CACHE, "w", encoding="utf-8") as f:
        json.dump(initial, f)

    # queue items
    for it in pending:
        items_q.put(it)

    log(f"Starting {WORKERS} workers, {len(pending)} pending, {proxy_q.qsize()} proxies")
    t_start = time.time()
    threads = []
    for i in range(WORKERS):
        t = threading.Thread(target=worker, args=(i,), daemon=True)
        t.start()
        threads.append(t)

    # progress reporter
    last_log = time.time()
    last_ok = 0
    while any(t.is_alive() for t in threads) and not items_q.empty():
        time.sleep(10)
        with counts_lock:
            ok = counts["ok"]; cached = counts["cached"]
            err = counts["http_err"] + counts["not_pdf"] + counts["exc"]
            r429 = counts["429"]
            mb = bytes_downloaded / 1024 / 1024
        now = time.time()
        rate = (ok - last_ok) / (now - last_log) if now > last_log else 0
        last_log = now
        last_ok = ok
        remaining = items_q.qsize()
        eta = remaining / max(rate, 0.01) / 60
        log(f"  ok={ok} cached={cached} 429={r429} err={err}  remaining={remaining}  proxies={proxy_q.qsize()}  {rate:.2f}/s  {mb:.0f}MB  ETA {eta:.0f}m")

    # wait for workers to finish
    for t in threads:
        t.join(timeout=60)

    log(f"\n=== DONE in {(time.time()-t_start)/60:.1f}m ===")
    with counts_lock:
        log(f"  ok={counts['ok']}  cached={counts['cached']}  429={counts['429']}  err={counts['http_err']+counts['not_pdf']+counts['exc']}")
        log(f"  tags: NC={counts.get('tag_NC',0)}  C={counts.get('tag_C',0)}  X={counts.get('tag_X',0)}")
        log(f"  total bytes: {bytes_downloaded/1024/1024:.1f} MB")
    if failed:
        with open(FAILED_FILE, "w", encoding="utf-8") as f:
            json.dump(failed, f, ensure_ascii=False, indent=2)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        stop_flag.set()
        log("Interrupted by user")
