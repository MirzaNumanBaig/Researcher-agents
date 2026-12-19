"""Print the article queue as JSON (for the GitHub Actions matrix): briefs in the latest batches with no article yet, then updates for live posts.

config.json: article_batches_back (default 2), max_articles_per_run (default 8), wp_default_status (default "pending"),
min_outlets (default 2: a story needs this many different outlets before it is written; `single_source_ok` lists outlets allowed alone),
updates {enabled, max_age_hours 24, min_new_outlets 2, max_per_run 3, max_per_article 1}.
An article file of any status (including skipped/rejected) counts as done, so nothing is written twice,
except `status: rewrite` (set by the dashboard's Rewrite button): those are queued first, from any batch.
Update: a live post (status sent, published) written from a brief with N outlets (front matter `outlets_n`, stamped by stamp_article.py) is queued again with
"update": "1" when the brief now has at least N + min_new_outlets outlets, the post is not older than max_age_hours and was not updated max_per_article times yet.
"""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import cluster_stories
import outlets
import publish_gate as gate

ROOT = Path(__file__).resolve().parent.parent


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def front_of(text):
    return text.split("\n---", 1)[0]


def fm(front, key):
    m = re.search(rf"^{key}: ?(.*)$", front, re.M)
    v = m.group(1).strip() if m else ""
    return json.loads(v) if v.startswith('"') else v


def hours_between(a, b):
    f = "%Y-%m-%d %H:%M"
    try:
        return (datetime.strptime(b, f) - datetime.strptime(a, f)).total_seconds() / 3600
    except ValueError:
        return 10**6


def main():
    cfg = json.loads((ROOT / "config.json").read_text())
    all_batches = sorted((p for p in (ROOT / "briefs").glob("*") if p.is_dir()), reverse=True)
    batches = all_batches[: cfg.get("article_batches_back", 2)]
    queue, seen, waiting = [], set(), 0

    def item(batch_dir, brief, article, data, update=""):
        return {"brief": str(brief.relative_to(ROOT)), "article": article, "batch": data["batch"], "celebrity": data["celebrity"],
                "sources": f"work/{batch_dir.name}-{brief.stem}/sources.md", "links": f"work/{batch_dir.name}-{brief.stem}/links.md",
                "wp_status": cfg.get("wp_default_status", "pending"), "update": update}

    def add(batch_dir, brief, article):
        queue.append(item(batch_dir, brief, article, json.loads(brief.read_text())))
        seen.add(article)

    for f in sorted((ROOT / "articles").glob("*.md"), reverse=True):
        if re.search(r"^status: ?rewrite\s*$", front_of(f.read_text()), re.M):
            for batch_dir in (p for p in (ROOT / "briefs").glob("*") if p.is_dir()):
                brief = batch_dir / (f.stem[len(batch_dir.name) + 1:] + ".json")
                if f.stem.startswith(batch_dir.name + "-") and brief.exists():
                    add(batch_dir, brief, f"articles/{f.name}")
                    break
    try:
        log = gate.load_log()  # fail closed: without the published log nothing is queued
    except Exception as e:
        print(f"data/published.json unreadable ({e}); nothing queued", file=sys.stderr)
        print("[]")
        return
    names = gate.Names(cfg)
    covered = [gate.story(e.get("title", ""), names, e.get("entity", ""), e.get("slug", ""), e.get("focus", ""), e.get("sources", [])) for e in log[-400:]]
    candidates = []
    for batch_dir in batches:
        for brief in sorted(batch_dir.glob("*.json")):
            article = f"articles/{batch_dir.name}-{brief.stem}.md"
            data = json.loads(brief.read_text())
            if article in seen or (ROOT / article).exists():  # written before (any status): its stories count as covered
                covered += [cluster_stories.keys(st, names, data.get("celebrity", "")) for st in data.get("stories", [])]
                continue
            candidates.append(((batch_dir, brief), data))
    merged_dir = ROOT / "briefs-merged"
    keep = set()
    plans = cluster_stories.plan([(f"{b.name}/{p.name}", d) for (b, p), d in candidates], covered, names)
    merged_out = 0
    for (batch_dir, brief), data in candidates:
        article = f"articles/{batch_dir.name}-{brief.stem}.md"
        merged = plans[f"{batch_dir.name}/{brief.name}"]
        if merged is None:
            waiting += 1  # its stories are covered by an article or a post, or belong to an event another brief writes
            continue
        if not outlets.worth_writing(merged, cfg):
            waiting += 1  # one outlet only: it waits for a second one (a later run adds outlets to the brief) until it leaves the window
            continue
        path = brief
        if merged["stories"] != data["stories"]:  # events merged from several people: the writer gets the merged brief, with every outlet
            path = merged_dir / batch_dir.name / brief.name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(merged, indent=2, ensure_ascii=False))
            merged_out += 1
        keep.add(path)
        it = item(batch_dir, path, article, merged)
        queue.append(it)
        seen.add(article)
    for old in merged_dir.glob("*/*.json") if merged_dir.exists() else []:  # merged briefs of batches that left the window are removed
        if old.parent.name not in {b.name for b in batches}:
            old.unlink()
    if merged_out:
        print(f"{merged_out} brief(s) merged across people (one event, one article)", file=sys.stderr)

    up = cfg.get("updates", {})
    if up.get("enabled") and all_batches:
        newest, updates = json.loads(next(all_batches[0].glob("*.json")).read_text())["batch"] if any(all_batches[0].glob("*.json")) else "", []
        for f in sorted((ROOT / "articles").glob("*.md"), reverse=True):
            if len(updates) >= up.get("max_per_run", 3):
                break
            front = front_of(f.read_text())
            if fm(front, "status") != "sent" or not fm(front, "wp_id").isdigit() or fm(front, "wp_synced") != "publish" or not fm(front, "outlets_n").isdigit():
                continue
            if int(fm(front, "updates") or 0) >= up.get("max_per_article", 1) or fm(front, "update_pending") == "1":
                continue
            if hours_between(fm(front, "batch"), newest) > up.get("max_age_hours", 24):
                continue
            brief = next((b / f"{f.stem[len(b.name) + 1:]}.json" for b in all_batches if f.stem.startswith(b.name + "-")), None)
            if not brief or not brief.exists():
                continue
            data = json.loads(brief.read_text())
            if len(outlets.all_names(data)) >= int(fm(front, "outlets_n")) + up.get("min_new_outlets", 2):
                updates.append(item(brief.parent, brief, f"articles/{f.name}", data, "1"))
        queue += updates
    print(f"{waiting} single-source brief(s) waiting for a second outlet; {len(queue)} queued", file=sys.stderr)
    print(json.dumps(queue[: cfg.get("max_articles_per_run", 8)]))


if __name__ == "__main__":
    main()
