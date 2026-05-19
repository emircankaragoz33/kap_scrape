# KAP Yıllık Finansal Rapor İndirici

[KAP (Kamuyu Aydınlatma Platformu)](https://www.kap.org.tr) üzerinden 2017'den günümüze kadar olan yıllık finansal rapor (FR) bildirimlerini toplu olarak indiren scriptler. Akademik amaçlı, KAP'ın otomatik render ettiği template PDF formatını (`/tr/api/BildirimPdf/{idx}`) hedefler.

## İçerik

| Dosya | Açıklama |
|---|---|
| `collect_disclosures.py` | 2017-01-01'den bugüne kadar tüm finansal rapor bildirimlerini ay ay tarar, `disclosures.json` üretir. Headless olmayan Chrome + Selenium kullanır (KAP API headless fetch'i reddediyor). |
| `download_via_proxy.py` | `disclosures.json` içindeki yıllık FR kayıtlarını paralel olarak indirir. Ücretsiz public proxy listelerinden proxy çekip rotasyon yapar, 429'da proxy bırakır. Resumable. |
| `test_template_10.py` | Önce 10 örnek indirip iText producer + `Title=KAP` metadata'sıyla template formatını doğrular. Proxy yok, direkt istek. |
| `disclosures.json` | `collect_disclosures.py`'in ürettiği bildirim listesi (~60 bin kayıt, ~29 MB). |

## Çıktı yapısı

```
reports/
  {YIL}/
    {STOCK_CODE}/
      {STOCK_CODE}_{YIL}_Y_{disclosureIndex}.pdf
```

Suffix etiketleri: `Y` = Yıllık, `NC` = Konsolide Olmayan, `C` = Konsolide, `X` = parse edilemeyen.

## Kurulum

```powershell
pip install selenium requests pypdf
```

Chrome ve uyumlu chromedriver gerekir (Selenium Manager 4.6+ otomatik halleder).

## Kullanım

```powershell
# 1. Bildirim listesini çek (1 kere, ~15-30 dk)
python collect_disclosures.py

# 2. Format doğrulamak için 10 örnek indir
python test_template_10.py

# 3. Toplu indirme (resumable; yarıda kesip tekrar başlatılabilir)
python download_via_proxy.py
```

## Notlar

- KAP'ın PDF endpoint'i agresif rate-limit uyguluyor (IP başına ~50 istek sonrası 429). Proxy rotasyonu bu yüzden zorunlu.
- Search endpoint (`/tr/api/disclosure/members/byCriteria`) daha toleranslı, tek IP'den çalışır.
- `disclosureCategory == "FR"` ve `ruleType` içinde "yıllık" olan kayıtlar yıllık raporlardır. KAP terminolojisinde `period=0` = Yıllık.
- Script'lerde hardcode'lu Windows yolları (`C:\Users\Emircan\kap_reports\...`) var; başka makinede çalıştırılacaksa değiştirin.
