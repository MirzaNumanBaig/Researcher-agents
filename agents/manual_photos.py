"""Second chance for people the strict photo pool found nothing for (data/character-sheet.json status no_free_photo).

Searches Wikimedia Commons file names for the person, keeps files with an allowed licence (CC0, public domain, CC BY, CC BY-SA) whose title or
description names them, accepts smaller/older pictures than the strict pool (width >= 700), and still requires OpenCV to find one clear face.
Always credited. Run: python3 agents/manual_photos.py "Dan Castellaneta" "Julie Kavner" ...
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import commons_photos as cp  # noqa: E402

PATH = Path(__file__).resolve().parent.parent / "data" / "character-sheet.json"
BASE = "https://commons.wikimedia.org/w/api.php"
cp.MIN_WIDTH, cp.MIN_HEIGHT = 700, 450


def candidates(name):
    out = []
    for q in (name, f'"{name}"'):
        d = cp.api(BASE, action="query", generator="search", gsrnamespace=6, gsrsearch=q, gsrlimit=30, prop="imageinfo",
                   iiprop="url|size|mime|extmetadata", iiurlwidth=cp.THUMB_WIDTH, iiextmetadatafilter=cp.META_FIELDS)
        for page in (d.get("query") or {}).get("pages") or []:
            p = cp.parse_photo(page, "manual search")
            if p and cp.mentions(name, p) and name.lower().split()[-1] in p["file"].lower() and p["file"] not in cp.blocked() and p["file"] not in [o["file"] for o in out]:
                out.append(p)
    return out


def main(names):
    sheet = json.loads(PATH.read_text())
    for name in names:
        if (sheet.get(name) or {}).get("photos"):
            print("already has photos:", name)
            continue
        c = candidates(name)
        good = []
        for p in sorted(c, key=lambda p: cp.score(p, name), reverse=True)[:6]:
            try:
                ok, frac = cp.face_gate(p)
            except cp.CommonsError as e:
                print("face check unavailable:", e)
                ok, frac = False, 0.0
            print(f"  {name}: {p['file']} {p['width']}x{p['height']} {p['license']} {p['date']} face_ok={ok} {frac}")
            if ok:
                p["face"], p["score"] = frac, cp.score(p, name)
                good.append(p)
        if good:
            sheet[name] = {"status": "ok", "v": cp.VERSION, "category": "manual search", "examined": len(c), "unverified": 0, "photos": good[:5],
                           "checked": datetime.now(timezone.utc).isoformat()}
            PATH.write_text(json.dumps(sheet, indent=1, ensure_ascii=False) + "\n")
        print(f"{name}: {len(good)} usable photos")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
