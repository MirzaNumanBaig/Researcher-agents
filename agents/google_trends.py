"""Google Trends: what people are searching right now in the audience countries (free RSS, no key) -> data/google_trends.json.

  python agents/google_trends.py            refresh the file (workflow google-trends.yml, every 3 hours)
make_briefs.py puts a tracked person's or film's trend into its brief ("google_trends"); discover.py can add trending entertainers (add_trending).
"""
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "google_trends.json"
GEO = {"Australia": "AU", "UK": "GB", "Norway": "NO", "Denmark": "DK", "Canada": "CA"}
HT = "{https://trends.google.com/trending/rss}"
STALE_HOURS = 36  # an old file is ignored rather than quoted as "trending now"


def parse(xml):
    """[{term, traffic, news: [{title, url, source}]}] from one country's feed."""
    out = []
    for it in ET.fromstring(xml).iter("item"):
        t = re.sub(r"\D", "", it.findtext(HT + "approx_traffic") or "")
        out.append({"term": (it.findtext("title") or "").strip(), "traffic": int(t) if t else 0,
                    "news": [{"title": n.findtext(HT + "news_item_title") or "", "url": n.findtext(HT + "news_item_url") or "",
                              "source": n.findtext(HT + "news_item_source") or ""} for n in it.findall(HT + "news_item")][:3]})
    return [x for x in out if x["term"]]


def collect(fetch=None):
    fetch = fetch or (lambda geo: urllib.request.urlopen(urllib.request.Request(
        f"https://trends.google.com/trending/rss?geo={geo}", headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read())
    merged = {}
    for country, geo in GEO.items():
        try:
            items = parse(fetch(geo))
        except Exception as e:  # one country down must not lose the others
            print(f"  {country} skipped: {e}", file=sys.stderr)
            continue
        for x in items:
            m = merged.setdefault(x["term"].lower(), {"term": x["term"], "countries": [], "traffic": 0, "news": []})
            m["countries"].append(country)
            m["traffic"] = max(m["traffic"], x["traffic"])
            m["news"] = m["news"] or x["news"]
    return sorted(merged.values(), key=lambda m: -m["traffic"])


def load(now=None):
    """The saved terms, or [] when missing or older than STALE_HOURS."""
    try:
        d = json.loads(OUT.read_text())
        if datetime.fromisoformat(d["updated"]) < (now or datetime.now(timezone.utc)) - timedelta(hours=STALE_HOURS):
            return []
        return d["terms"]
    except (OSError, ValueError, KeyError):
        return []


def for_name(name, terms):
    """The trend entries whose search words contain this person's or film's full name."""
    pat = re.compile(r"\b" + re.escape(name.lower()) + r"\b")
    hits = [t for t in terms if pat.search(t["term"].lower())]
    if not hits:
        return None
    return {"searches": [t["term"] for t in hits], "countries": sorted({c for t in hits for c in t["countries"]}),
            "approx_searches": max(t["traffic"] for t in hits), "headlines": [n for t in hits for n in t["news"]][:3]}


def main():
    terms = collect()
    if not terms:
        print("no data (Google unreachable?); file left as it was")
        return 0
    OUT.write_text(json.dumps({"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "terms": terms}, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(terms)} trending searches in {len(GEO)} countries")
    return 0


if __name__ == "__main__":
    sys.exit(main())
