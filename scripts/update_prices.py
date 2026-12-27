"""Download the latest food price data for the blog's Food Price Watch.

Runs weekly on GitHub (see .github/workflows/update-prices.yml).
Uses only the Python standard library.

Writes:
  data/ffpi.json            FAO Food Price Index (world), monthly
  data/nigeria_prices.json  WFP retail prices in Nigeria, national monthly median
Each file is also copied into docs/data/ so the live site picks it up
without re-rendering Quarto. If a download fails, the old file is kept.
"""
import csv, io, json, os, shutil, statistics, sys, urllib.request
from collections import defaultdict
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
DOCS = os.path.join(ROOT, "docs", "data")
UA = {"User-Agent": "moduper-food-price-watch/1.0 (+https://moduper.github.io)"}

FFPI_URL = "https://raw.githubusercontent.com/datasets/food-price-index/main/data/monthly.csv"
HDX_API = "https://data.humdata.org/api/3/action/"
HDX_ID = "wfp-food-prices-for-nigeria"


def get(url, timeout=60):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8-sig")


def save(name, obj):
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))
    if os.path.isdir(os.path.join(ROOT, "docs")):
        os.makedirs(DOCS, exist_ok=True)
        shutil.copy(path, os.path.join(DOCS, name))
    print("wrote", name)


def update_ffpi():
    rows = list(csv.DictReader(io.StringIO(get(FFPI_URL))))
    keep = []
    for r in rows:
        if r["date"] < "2015-01-01":
            continue
        vals = []
        for k in ["food_price_index", "meat", "dairy", "cereals", "oils", "sugar"]:
            try:
                vals.append(round(float(r[k]), 1))
            except (ValueError, KeyError):
                vals.append(None)
        keep.append([r["date"][:7]] + vals)
    if not keep:
        raise ValueError("no FFPI rows")
    save("ffpi.json", {
        "updated": date.today().isoformat(),
        "source": "FAO Food Price Index (2014-2016 = 100)",
        "source_url": "https://www.fao.org/worldfoodsituation/foodpricesindex/en/",
        "columns": ["month", "Food Price Index", "Meat", "Dairy", "Cereals", "Vegetable oils", "Sugar"],
        "rows": keep,
    })


def find_wfp_csv():
    try:
        pkg = json.loads(get(HDX_API + "package_show?id=" + HDX_ID))["result"]
    except Exception:
        res = json.loads(get(HDX_API + "package_search?q=" + urllib.request.quote("wfp food prices nigeria")))["result"]["results"]
        pkg = next(p for p in res if "nigeria" in p["title"].lower() and "wfp" in p["name"].lower())
    for r in pkg["resources"]:
        url = r.get("url", "")
        if url.lower().endswith(".csv") and "nga" in url.lower() and "qc" not in url.lower():
            return url
    for r in pkg["resources"]:
        if r.get("format", "").lower() == "csv":
            return r["url"]
    raise ValueError("no CSV resource on HDX dataset")


def summarise_wfp(text, years=5, top=12):
    """National monthly median retail price (NGN) per commodity and unit."""
    reader = csv.DictReader(io.StringIO(text))
    groups = defaultdict(lambda: defaultdict(list))
    cutoff = str(date.today().year - years)
    for r in reader:
        d = (r.get("date") or "")
        if not d or d.startswith("#") or d[:4] < cutoff:
            continue
        if (r.get("pricetype") or "").lower() != "retail" or (r.get("currency") or "").upper() != "NGN":
            continue
        try:
            p = float(r["price"])
        except (ValueError, KeyError):
            continue
        key = f'{r.get("commodity","").strip()} (per {r.get("unit","").strip()})'
        groups[key][d[:7]].append(p)
    if not groups:
        raise ValueError("no retail NGN prices found")
    latest = max(m for g in groups.values() for m in g)
    # keep commodities reported recently, ranked by how many market reports they have
    recent = {k: g for k, g in groups.items() if max(g) >= f"{int(latest[:4]) - 1}{latest[4:]}"}
    ranked = sorted(recent, key=lambda k: -sum(len(v) for v in recent[k].values()))[:top]
    series = {}
    for k in sorted(ranked):
        series[k] = [[m, round(statistics.median(v), 1), len(v)] for m, v in sorted(recent[k].items())]
    return latest, series


def update_nigeria():
    url = find_wfp_csv()
    latest, series = summarise_wfp(get(url, timeout=120))
    save("nigeria_prices.json", {
        "updated": date.today().isoformat(),
        "latest_month": latest,
        "source": "WFP market monitoring, via the Humanitarian Data Exchange (HDX)",
        "source_url": "https://data.humdata.org/dataset/" + HDX_ID,
        "note": "National median of retail prices across reporting markets, in naira.",
        "series": series,
    })


if __name__ == "__main__":
    failed = []
    for job in (update_ffpi, update_nigeria):
        try:
            job()
        except Exception as e:  # keep the old file and carry on
            failed.append(job.__name__)
            print(f"WARNING: {job.__name__} failed: {e}", file=sys.stderr)
    if len(failed) == 2:
        sys.exit(1)
