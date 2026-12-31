"""Should the keep-alive chain start the writer again for this posting slot? (owner 2026-12-31: "Retry later in the slot")

On Dec 31 the writer's Claude account stopped within seconds at the noon and 4 PM PKT slots and worked again a few hours later, so
those slots stayed empty. The chain now tries again 30 and 60 minutes after the slot starts, but only when the slot still has no new
post and the day is under its cap, so a filled slot never costs another writer run.

Usage: python3 agents/slot_retry_due.py SLOT_HOUR < data/published.json   (prints yes or no)
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def due(log, slot, now, cfg):
    g = cfg.get("gate", {})
    if slot not in g.get("slots_utc", []) or not slot <= now.hour < slot + 2 or cfg.get("paused"):
        return False  # not a slot, or its 2-hour window has closed
    day = now.strftime("%Y-%m-%d")
    start = now.strftime(f"%Y-%m-%dT{slot:02d}:00:00Z")
    new = [p for p in log if p.get("slug") and str(p.get("time", "")).startswith(day)]
    if len(new) >= g.get("daily_cap", 15):
        return False
    return not any(str(p.get("time", "")) >= start for p in new)


def main():
    slot = int(sys.argv[1])
    cfg = json.loads((ROOT / "config.json").read_text())
    try:
        log = json.loads(sys.stdin.read() or "{}").get("posts", [])
    except ValueError:
        print("no")  # unreadable log: do nothing rather than run the writer blind
        return
    print("yes" if due(log, slot, datetime.now(timezone.utc), cfg) else "no")


if __name__ == "__main__":
    main()
