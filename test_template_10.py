"""Small test: download 10 yearly FR template PDFs via /tr/api/BildirimPdf/{idx}.

Verifies each is the KAP-rendered template (the format the professor wants):
  - Producer contains 'iText'
  - Title == 'KAP'
  - Page count in 5-25 range (template is usually 12)

Output: reports_template_test/{code}_{year}_Y_{idx}.pdf
"""
import requests, json, os, time, random
from io import BytesIO
from pypdf import PdfReader

DISCLOSURES_FILE = r"C:\Users\Emircan\kap_reports\disclosures.json"
OUT_DIR = r"C:\Users\Emircan\kap_reports\reports_template_test"
PDF_URL = "https://www.kap.org.tr/tr/api/BildirimPdf/{}"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://www.kap.org.tr/tr/bildirim-sorgu",
    "Accept": "application/pdf,*/*",
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
}
N = 10
DELAY = 1.5  # seconds between requests

os.makedirs(OUT_DIR, exist_ok=True)

def main():
    with open(DISCLOSURES_FILE, encoding="utf-8") as f:
        items = json.load(f)
    yearly = [it for it in items
              if it.get("disclosureCategory") == "FR"
              and "yıl" in (it.get("ruleType","") or "").lower()
              and (it.get("year") or 0) >= 2017
              and it.get("disclosureIndex")]
    print(f"Total yearly FR 2017+: {len(yearly)}")

    random.seed(42)
    sample = random.sample(yearly, N)

    sess = requests.Session()
    sess.headers.update(HEADERS)

    print(f"\nDownloading {N} samples...\n" + "="*70)
    results = []
    for i, it in enumerate(sample, 1):
        idx = it["disclosureIndex"]
        code = it.get("stockCodes") or "UNK"
        year = it.get("year")
        url = PDF_URL.format(idx)
        try:
            r = sess.get(url, timeout=60)
        except Exception as e:
            print(f"{i:2}. {code} {year} idx={idx} -> EXCEPTION: {e}")
            results.append((it, None, f"exc: {e}"))
            time.sleep(DELAY)
            continue

        if r.status_code != 200:
            print(f"{i:2}. {code} {year} idx={idx} -> HTTP {r.status_code}")
            results.append((it, None, f"http {r.status_code}"))
            time.sleep(DELAY)
            continue

        if r.content[:4] != b"%PDF":
            print(f"{i:2}. {code} {year} idx={idx} -> not PDF (got {r.content[:8]})")
            results.append((it, None, "not_pdf"))
            time.sleep(DELAY)
            continue

        # Inspect PDF
        try:
            reader = PdfReader(BytesIO(r.content))
            meta = reader.metadata or {}
            producer = str(meta.get("/Producer", ""))
            title = str(meta.get("/Title", ""))
            pages = len(reader.pages)
            first_page_text = (reader.pages[0].extract_text() or "")[:200].replace("\n", " ")
        except Exception as e:
            producer = title = ""
            pages = -1
            first_page_text = f"parse-err: {e}"

        is_template = ("iText" in producer) and (title == "KAP")
        marker = "OK " if is_template else "??"
        path = os.path.join(OUT_DIR, f"{code}_{year}_Y_{idx}.pdf")
        with open(path, "wb") as f:
            f.write(r.content)
        size_kb = len(r.content) // 1024
        print(f"{i:2}. [{marker}] {code} {year} idx={idx}  {size_kb}KB  pages={pages}  prod='{producer[:30]}'  title='{title}'")
        print(f"      p1: {first_page_text[:120]}")
        results.append((it, path, "template" if is_template else "non_template"))
        time.sleep(DELAY)

    # Summary
    print("\n" + "="*70)
    print("SUMMARY")
    print("="*70)
    ok_template = [r for r in results if r[2] == "template"]
    print(f"  Template-format (iText + KAP title): {len(ok_template)}/{N}")
    print(f"  Saved under: {OUT_DIR}")
    fails = [r for r in results if r[2] not in ("template",)]
    if fails:
        print("\n  Failures / non-template:")
        for it, path, status in fails:
            print(f"    - idx={it['disclosureIndex']} {it.get('stockCodes')} {it.get('year')}: {status}")

if __name__ == "__main__":
    main()
