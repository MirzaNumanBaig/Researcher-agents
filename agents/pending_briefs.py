"""Print the article queue as JSON (for the GitHub Actions matrix): briefs in the latest batches with no article yet, then updates for live posts.

config.json: article_batches_back (6 since Dec 25: about the last 18 hours of collected stories, every tracked celebrity, so a slot never depends on one person), spare_articles (default 1: written articles kept ready beyond the next slot's, so a refused or failed one is replaced at once),
article_batches_back (default 2), max_articles_per_run (default 8), max_new_per_run (default 3: new articles per run, strongest
stories first, never more than gate.daily_cap minus posts already made today), wp_default_status (default "pending"),
min_outlets (default 2: a story needs this many different outlets before it is written; `single_source_ok` lists outlets allowed alone),
updates {enabled, max_age_hours 24, min_new_outlets 2, max_per_run 3, max_per_article 0}. max_per_article 0 = no limit (owner 2026-12-22: every same-story
item within 24 hours is merged into the live post, however many there are).
Follow-up (owner 2026-12-20, a story lives 24 hours): a story of a later batch on the SAME topic as a post that went live in the last max_age_hours
(cluster_stories.related: same source page, slug, focus keyword, similar title, or same person/film + event words) and that brings a source the post
does not cite is not written as a new post: the live post is queued as an update with its old stories plus the new ones. A different film, show or event = new post.
An article file of any status (including skipped/rejected) counts as done, so nothing is written twice,
except `status: rewrite` (set by the dashboard's Rewrite button): those are queued first, from any batch.
Update: a live post (status sent, published) written from a brief with N outlets (front matter `outlets_n`, stamped by stamp_article.py) is queued again with
"update": "1" when the brief now has at least N + min_new_outlets outlets, the post is not older than max_age_hours and was not updated max_per_article times yet.
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone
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


def strength(brief):
    """How big a story is: outlets on its biggest story, then all outlets of the brief, then a Google trend for the person."""
    return (outlets.best(brief), len(outlets.all_names(brief)), bool(brief.get("google_trends")))


def waiting_to_send():
    """Articles written in the last day that are not on the site yet (pending/approved, no WordPress id)."""
    n = 0
    for f in sorted((ROOT / "articles").glob("*.md"), reverse=True)[:200]:
        front = front_of(f.read_text())
        if fm(front, "status") in ("pending", "approved") and not fm(front, "wp_id") and hours_between(fm(front, "batch"), datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")) <= 36:
            n += 1
    return n


def published_today(log):
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return sum(1 for e in log if str(e.get("time", "")).startswith(day))


def update_cap_reached(front, up):
    """max_per_article 0 (or missing) means a live post takes every update within its 24 hours."""
    cap = int(up.get("max_per_article", 0) or 0)
    return cap > 0 and int(fm(front, "updates") or 0) >= cap


def live_posts(cfg, all_batches, log, names):
    """Posts live on the site whose story is younger than updates.max_age_hours and that may still be updated: a later story on the same topic updates them."""
    up = cfg.get("updates", {})
    newest = next((json.loads(b.read_text())["batch"] for d in all_batches[:1] for b in sorted(d.glob("*.json"))[:1]), "")
    by_id = {str(e.get("wp_id")): e for e in log}
    out = []
    for f in sorted((ROOT / "articles").glob("*.md"), reverse=True):
        front = front_of(f.read_text())
        if fm(front, "status") != "sent" or fm(front, "wp_synced") != "publish" or not fm(front, "wp_id").isdigit():
            continue
        if fm(front, "update_pending") == "1" or update_cap_reached(front, up):
            continue
        batch = fm(front, "batch")
        if hours_between(batch, newest) > up.get("max_age_hours", 24):
            continue
        e = by_id.get(fm(front, "wp_id"), {})
        srcs = e.get("sources", [])
        key = gate.story(fm(front, "title"), names, fm(front, "celebrity"), e.get("slug", ""), e.get("focus", "") or fm(front, "focus_keyword"), e.get("sources", []))
        brief = next((b / f"{f.stem[len(b.name) + 1:]}.json" for b in all_batches if f.stem.startswith(b.name + "-")), None)
        # the post's own brief stories count too: a rewritten headline and its few cited links missed the same event told in other words
        # (Dec 27: #5862 "The Rock says the N-word to Druski" and #5870 "Dwayne Johnson uses racial slur on Druski show")
        keys = [key]
        for src in [brief, brief and ROOT / "briefs-merged" / brief.parent.name / brief.name]:
            try:
                keys += [cluster_stories.keys(st, names, fm(front, "celebrity")) for st in json.loads(src.read_text()).get("stories", [])]
            except (OSError, ValueError, AttributeError, TypeError):
                pass
        known = set().union(*(k["sources"] for k in keys))
        out.append({"article": f"articles/{f.name}", "key": key, "keys": keys, "known": known, "brief": brief, "batch": batch, "celebrity": fm(front, "celebrity")})
    return out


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
            for batch_dir in (p for root in ("briefs-merged", "briefs") for p in (ROOT / root).glob("*") if p.is_dir()):
                brief = batch_dir / (f.stem[len(batch_dir.name) + 1:] + ".json")  # a merged brief (several people, one event) first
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
    up = cfg.get("updates", {})
    live = live_posts(cfg, all_batches, log, names) if up.get("enabled") else []
    followups = {}  # article path -> [(batch_dir, story)] new stories of a post that went live in the last max_age_hours
    for batch_dir in batches:
        for brief in sorted(batch_dir.glob("*.json")):
            article = f"articles/{batch_dir.name}-{brief.stem}.md"
            data = json.loads(brief.read_text())
            if article in seen or (ROOT / article).exists():  # written before (any status): its stories count as covered
                covered += [cluster_stories.keys(st, names, data.get("celebrity", "")) for st in data.get("stories", [])]
                continue
            stories = []
            for st in data.get("stories", []):
                k = cluster_stories.keys(st, names, data.get("celebrity", ""))
                post = next((lp for lp in live if any(cluster_stories.related(k, pk) for pk in lp.get("keys", [lp["key"]]))), None)
                if post:  # same topic as a live post: a new outlet updates that post, a known one adds nothing; never a second post
                    if k["sources"] - post.get("known", post["key"]["sources"]):
                        followups.setdefault(post["article"], (post, []))[1].append((batch_dir, st))
                    covered.append(k)
                else:
                    stories.append(st)
            if stories:
                candidates.append(((batch_dir, brief), {**data, "stories": stories}))
    merged_dir = ROOT / "briefs-merged"
    keep = set()
    plans = cluster_stories.plan([(f"{b.name}/{p.name}", d) for (b, p), d in candidates], covered, names)
    merged_out, fresh = 0, []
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
        if merged["stories"] != json.loads(brief.read_text()).get("stories"):  # events merged from several people, or stories taken out for a follow-up: the writer gets the merged brief
            path = merged_dir / batch_dir.name / brief.name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(merged, indent=2, ensure_ascii=False))
            merged_out += 1
        keep.add(path)
        fresh.append((strength(merged), item(batch_dir, path, article, merged)))
        seen.add(article)
    # owner 2026-12-20: at most gate.daily_cap (8) new posts a day, the biggest stories first; minor ones wait or fold into a live post
    # owner 2026-12-25: "do not rely on a single one": a person with a new post in the last 48 hours comes after everyone else, and one run
    # never writes two new posts about the same person
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M")
    recent = {str(e.get("entity", "")).lower() for e in log if str(e.get("time", "")) >= cutoff}
    fresh.sort(key=lambda x: (x[1]["celebrity"].lower() not in recent, x[0]), reverse=True)
    picked, varied = set(), []
    for x in fresh:
        if x[1]["celebrity"].lower() not in picked:
            picked.add(x[1]["celebrity"].lower())
            varied.append(x)
    fresh = varied + [x for x in fresh if x not in varied]
    g = {**gate.DEFAULTS, **cfg.get("gate", {})}
    room = max(0, g["daily_cap"] - published_today(log))
    take = min(room, cfg.get("max_new_per_run", 3))
    slots, hour, waiting_new = g["slots_utc"], datetime.now(timezone.utc).hour, waiting_to_send()
    ready = 1 + int(cfg.get("spare_articles", 1))  # owner 2026-12-23: 5 new posts a day; a spare is kept so a refused or failed story never leaves a slot empty
    if slots and not min(slots) - 1 <= hour <= max(slots) + 1:
        take = 0  # fixed posting slots: nothing is written overnight, so nothing goes stale
        print("no new article this run (outside the posting hours)", file=sys.stderr)
    elif slots and waiting_new >= ready:
        take = 0
        print(f"no new article this run ({waiting_new} written article(s) wait for a slot)", file=sys.stderr)
    elif slots:
        take = min(take, ready - waiting_new)  # updates of live posts run alongside and never use up a slot
    queue += [it for _, it in fresh[:take]]
    if len(fresh) > take:
        print(f"{len(fresh) - take} weaker new brief(s) not written (daily room {room}, per run {take})", file=sys.stderr)
    for old in merged_dir.glob("*/*.json") if merged_dir.exists() else []:  # merged briefs of batches that left the window are removed
        if old.parent.name not in {b.name for b in batches}:
            old.unlink()
    if merged_out:
        print(f"{merged_out} brief(s) merged across people (one event, one article)", file=sys.stderr)

    updates = []
    for article, (post, found) in followups.items():  # one update per post, with the stories of every new outlet
        if len(updates) >= up.get("max_per_run", 3):
            break
        batch_dir = found[-1][0]
        old = post["brief"]
        stories = list(json.loads(old.read_text()).get("stories", [])) if old and old.exists() else []
        for _, st in found:
            if st.get("url") not in {s.get("url") for s in stories}:
                stories.append(st)
        path = merged_dir / batch_dir.name / f"{Path(article).stem}--update.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"batch": post["batch"], "celebrity": post["celebrity"], "stories": stories}, indent=2, ensure_ascii=False))
        updates.append(item(batch_dir, path, article, json.loads(path.read_text()), "1"))
    if followups:
        print(f"{len(followups)} live post(s) get new outlets: updated instead of new posts", file=sys.stderr)
    if up.get("enabled") and all_batches:
        newest = json.loads(next(all_batches[0].glob("*.json")).read_text())["batch"] if any(all_batches[0].glob("*.json")) else ""
        for f in sorted((ROOT / "articles").glob("*.md"), reverse=True):
            if len(updates) >= up.get("max_per_run", 3):
                break
            if f"articles/{f.name}" in followups:
                continue
            front = front_of(f.read_text())
            if fm(front, "status") != "sent" or not fm(front, "wp_id").isdigit() or fm(front, "wp_synced") != "publish" or not fm(front, "outlets_n").isdigit():
                continue
            if update_cap_reached(front, up) or fm(front, "update_pending") == "1":
                continue
            if hours_between(fm(front, "batch"), newest) > up.get("max_age_hours", 24):
                continue
            brief = next((b / f"{f.stem[len(b.name) + 1:]}.json" for b in all_batches if f.stem.startswith(b.name + "-")), None)
            if not brief or not brief.exists():
                continue
            data = json.loads(brief.read_text())
            if len(outlets.all_names(data)) >= int(fm(front, "outlets_n")) + up.get("min_new_outlets", 2):
                updates.append(item(brief.parent, brief, f"articles/{f.name}", data, "1"))
    queue = updates + queue  # updates of live posts first: the user wants one growing post per story, not a new one
    print(f"{waiting} single-source brief(s) waiting for a second outlet; {len(queue)} queued", file=sys.stderr)
    print(json.dumps(queue[: cfg.get("max_articles_per_run", 8)]))


if __name__ == "__main__":
    main()
