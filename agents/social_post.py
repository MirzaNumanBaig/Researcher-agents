"""Share newly published posts on social media through Zernio (https://zernio.com), right away (no schedule).

Runs from social-share.yml (after every site send, every 10 minutes, and by itself while posts wait). Needs the GitHub secret ZERNIO_API_KEY; without it nothing happens.
Settings in config.json "social": {"enabled": false, "platforms": ["pinterest"] (or facebook), "pinterest_board": "" (a board id; empty = the account's first board), "daily_cap": 30, "min_gap_minutes": 12, "per_run": 5, "since": "YYYY-MM-DD"}.
A post is shared when: it is live on the site with its featured image, it is newer than `since` (set when the switch is turned on, so nothing old is
shared), nobody blocked is in it, it was not shared before (data/social.json), and the daily cap and the gap since the last share allow it. Newest first.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "social.json"
API = "https://zernio.com/api/v1"
DEFAULTS = {"enabled": False, "platforms": ["pinterest", "threads"], "pinterest_board": "", "daily_cap": 30, "platform_caps": {"pinterest": 25}, "min_gap_minutes": 12, "per_run": 5, "since": ""}  # Pinterest allows 25 posts a day per account


def split(text):
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    return (m.group(1), m.group(2)) if m else ("", text)


def field(front, key):
    m = re.search(rf"^{key}:\s*(.*)$", front, re.M)
    v = m.group(1).strip() if m else ""
    if v[:1] in "\"'" and v[-1:] == v[:1] and len(v) > 1:
        try:
            return json.loads(v) if v[0] == '"' else v[1:-1]
        except ValueError:
            return v[1:-1]
    return v


def load_state():
    try:
        s = json.loads(STATE.read_text())
    except (OSError, ValueError):
        s = {}
    s.setdefault("shared", {})
    s.setdefault("log", [])  # ISO times of shares, newest last
    return s


def settings(cfg):
    return {**DEFAULTS, **(cfg.get("social") or {})}


def done_on(state, wp_id):
    """Platforms a post was already shared on (older records only had plain names)."""
    return {p["platform"] if isinstance(p, dict) else p for p in state["shared"].get(wp_id, {}).get("platforms", [])}


def wanted(state, wp_id, platforms=None):
    """True while the post still has a wanted platform to go to (platforms=None: any share at all counts as done)."""
    return (wp_id not in state["shared"]) if platforms is None else bool(set(platforms) - done_on(state, wp_id))


def today_count(state, platform, now):
    day = now.strftime("%Y-%m-%d")
    return sum(1 for v in state["shared"].values() for p in v.get("platforms", [])
               if (p.get("platform") if isinstance(p, dict) else p) == platform and ((p.get("at") if isinstance(p, dict) else "") or v.get("at", ""))[:10] == day)


def active_platforms(cfg, state, now, names):
    """Platforms still under their own daily cap today (and not refused by Zernio today): a full Pinterest must not stop Threads."""
    s = settings(cfg)
    capped = set(state.get("capped", {}).get("platforms", [])) if state.get("capped", {}).get("date") == now.strftime("%Y-%m-%d") else set()
    return [p for p in names if p not in capped and today_count(state, p, now) < s["platform_caps"].get(p, s["daily_cap"])]


def candidates(cfg, state, articles_dir=None, platforms=None):
    """[(batch label, wp_id, file stem, title, description, link, celebrity, media id, image url)] of posts that may be shared, newest first."""
    since = settings(cfg)["since"]
    blocked = {b.lower() for b in cfg.get("blocked", [])}
    out = []
    for f in sorted((articles_dir or ROOT / "articles").glob("*.md"), reverse=True):
        front, _ = split(f.read_text())
        wp_id, celeb = field(front, "wp_id"), field(front, "celebrity")
        batch = field(front, "batch")  # "2026-11-27 09:00"
        if field(front, "status") != "sent" or field(front, "wp_synced") != "publish" or not wp_id or not wanted(state, wp_id, platforms):
            continue
        if not field(front, "wp_image") and not field(front, "wp_media_id"):
            continue  # never share a post without its picture
        if not since or batch[:10] < since or celeb.lower() in blocked:
            continue
        link = field(front, "wp_link")
        if not link.startswith("http"):
            continue
        out.append((batch, wp_id, f.stem, field(front, "title"), field(front, "description"), link, celeb, field(front, "wp_media_id"), field(front, "wp_image")))
    return out


def allowed_now(cfg, state, now):
    """How many shares may go out right now (daily cap and the gap since the last one)."""
    s = settings(cfg)
    today = [t for t in state["log"] if t[:10] == now.strftime("%Y-%m-%d")]
    room = s["daily_cap"] - len(today)
    if room <= 0:
        return 0
    if state["log"]:
        last = datetime.fromisoformat(state["log"][-1])
        if (now - last).total_seconds() < s["min_gap_minutes"] * 60:
            return 0
    return min(room, s["per_run"])


TIMES = ROOT / "data" / "social_times.json"


def good_hour(now, times=None):
    """True when `now` (UTC) is one of the best hours found by the analyst for any shared network, or when the analyst has no data yet (still learning)."""
    if times is None:
        try:
            times = json.loads(TIMES.read_text())
        except (OSError, ValueError):
            return True
    hours = set()
    for p in (times.get("platforms") or {}).values():
        if p.get("status") == "ready":
            hours |= set(p.get("hours") or [])
    return not hours or now.hour in hours


def caption(title, description, link):
    d = description.strip()
    return "\n\n".join(x for x in (title.strip(), d if d and d != title else "", f"Read more: {link}") if x)


def call(method, path, key, body=None, headers=None):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "researcher-agents", **(headers or {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def accounts(key, platforms):
    data = call("GET", "/accounts", key)
    return [(a["platform"], a["_id"]) for a in data.get("accounts", []) if a.get("platform") in platforms and a.get("_id")]


def pinterest_board(key, account_id, wanted=""):
    """Board id for pins: the configured one, else the account's first board."""
    boards = call("GET", f"/accounts/{account_id}/pinterest-boards", key).get("boards", [])
    if wanted and any(b.get("id") == wanted for b in boards):
        return wanted
    if wanted:  # a board NAME was given
        for b in boards:
            if (b.get("name") or "").lower() == wanted.lower():
                return b["id"]
    if not boards:
        raise RuntimeError("the Pinterest account has no board; create one in Pinterest")
    return boards[0]["id"]


def image_url(front_wp_media, fallback, site=""):
    """Full-size featured image URL: the public WordPress media record, else the dashboard-sized link kept in the article."""
    if front_wp_media and site:
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{site.rstrip('/')}/wp-json/wp/v2/media/{front_wp_media}?_fields=source_url", headers={"User-Agent": "researcher-agents"}), timeout=30) as r:
                u = json.loads(r.read()).get("source_url", "")
                if u.startswith("http"):
                    return u
        except Exception:
            pass
    return fallback


def entries(key, accts, s, title, text, link, img, desc=""):
    """The `platforms` array of the Zernio post: one entry per connected account, with the text and options each network needs."""
    out = []
    for platform, account_id in accts:
        e = {"platform": platform, "accountId": account_id}
        if platform == "pinterest":
            e["customContent"] = (desc.strip() or title.strip())[:800]
            e["platformSpecificData"] = {"title": title[:100], "boardId": pinterest_board(key, account_id, s.get("pinterest_board", "")), "link": link}
        elif platform == "threads":
            e["customContent"] = threads_text(title, desc, link)
        out.append(e)
    return out


def threads_text(title, desc, link, limit=500):
    """A Threads post (500 characters): the headline, as much of the description as fits, and the link."""
    tail = f"\n\n{link}"
    room = limit - len(title) - len(tail) - 2
    d = desc.strip()
    if d and d != title.strip() and room > 40:
        d = d if len(d) <= room else d[: room - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
        return f"{title.strip()}\n\n{d}{tail}"
    return f"{title.strip()[: limit - len(tail)]}{tail}"


def share(key, accts, s, title, text, link, img, wp_id, desc=""):
    body = {"content": text, "publishNow": True, "platforms": entries(key, accts, s, title, text, link, img, desc)}
    if img:  # Pinterest needs a picture; Threads shows it with the post
        body["mediaItems"] = [{"type": "image", "url": img}]
    return call("POST", "/posts", key, body, {"Idempotency-Key": "moduscarry-%s-%s" % (wp_id, "-".join(sorted(p for p, _ in accts)))})


def gap_wait(cfg, state, now):
    """Seconds still to wait before the next share (0 when the minimum gap since the last one has passed)."""
    if not state["log"]:
        return 0
    last = datetime.fromisoformat(state["log"][-1])
    return max(0, int(settings(cfg)["min_gap_minutes"] * 60 - (now - last).total_seconds()))


def set_output(**kv):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            for k, v in kv.items():
                f.write(f"{k}={v}\n")


def main(argv=None):
    """--drain: stay up to ~80 minutes, sharing the waiting posts one by one `min_gap_minutes` apart (newest first), up to `per_run` and the daily cap.
    Without it: share what the gap allows right now and stop. Prints more=true to the workflow when posts are still waiting (it then starts itself again)."""
    import time
    a = sys.argv[1:] if argv is None else argv
    cfg = json.loads((ROOT / "config.json").read_text())
    s = settings(cfg)
    state = load_state()
    if not s["enabled"]:
        print("social sharing is off (config.json social.enabled).")
        return 0
    key = os.environ.get("ZERNIO_API_KEY", "")
    dry, drain = "--dry" in a, "--drain" in a
    if not key and not dry:
        print("ZERNIO_API_KEY is not set; nothing shared.")
        state["error"] = "ZERNIO_API_KEY is not set in the GitHub secrets"
        STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
        return 0
    started, shared_now, more = time.time(), 0, False
    try:
        accts = [] if dry else accounts(key, s["platforms"])
        if not dry and not accts:
            raise RuntimeError(f"no connected {', '.join(s['platforms'])} account in Zernio")
        if not dry:
            state["missing"] = [p for p in s["platforms"] if p not in {x for x, _ in accts}]  # configured but not connected in Zernio
        site = (cfg.get("site") or {}).get("url", "")
        while True:
            now = datetime.now(timezone.utc)
            names = active_platforms(cfg, state, now, [p for p, _ in accts] if accts else s["platforms"])
            todo = candidates(cfg, state, platforms=names) if names else []
            if not todo or (not good_hour(now) and "--any-hour" not in a):
                print(f"{len(todo)} waiting; platforms with room today: {names or 'none'}; best hour: {good_hour(now)}")
                break
            if shared_now >= s["per_run"]:
                more = True
                break
            wait = gap_wait(cfg, state, now)
            if wait:
                if drain and time.time() - started + wait < 80 * 60:
                    print(f"waiting {wait // 60} min {wait % 60} s before the next share")
                    time.sleep(wait)
                    continue
                print(f"gap not over yet ({wait}s); the next trigger continues")  # no self-restart here: that would loop when the gap is long
                break
            batch, wp_id, stem, title, desc, link, celeb, media_id, img0 = todo[0]
            text = caption(title, desc, link)
            if dry:
                print(f"--- would share {stem}:\n{text}\n")
                break
            go = [(p, i) for p, i in accts if p in names and p not in done_on(state, wp_id)]
            try:
                res = share(key, go, s, title, text, link, image_url(media_id, img0, site), wp_id, desc)
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", "replace")
                if e.code != 429:
                    raise urllib.error.HTTPError(e.url, e.code, body[:200], e.headers, None)
                hit = re.findall(r"limit reached for: (\w+)", body) or [p for p, _ in go]  # Zernio names the full platform; leave it out for the rest of today
                state["capped"] = {"date": now.strftime("%Y-%m-%d"), "platforms": sorted(set(hit) | set(state.get("capped", {}).get("platforms", []) if state.get("capped", {}).get("date") == now.strftime("%Y-%m-%d") else []))}
                print(f"daily limit reached on {', '.join(hit)}; continuing with the others")
                continue
            post = res.get("post") or {}
            urls = {x.get("platform"): x.get("platformPostUrl", "") for x in post.get("platforms", []) if isinstance(x, dict)}
            at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            old = state["shared"].get(wp_id, {})
            state["shared"][wp_id] = {"at": at, "post": post.get("_id", "") or old.get("post", ""), "title": title, "link": link,
                                      "platforms": [{"platform": p, "url": u, "at": a} for p, u, a in
                                                    [(q["platform"], q.get("url", ""), q.get("at") or old.get("at", "")) for q in old.get("platforms", []) if isinstance(q, dict)] +
                                                    [(p, urls.get(p, ""), at) for p, _ in go]]}
            state["log"] = (state["log"] + [at])[-200:]
            state.pop("error", None)
            STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
            shared_now += 1
            print(f"shared {stem} -> {', '.join(p for p, _ in accts)}")
    except urllib.error.HTTPError as e:
        state["error"] = f"Zernio HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:200]}"
        print(state["error"], file=sys.stderr)
    except Exception as e:  # never break the publish workflow
        state["error"] = str(e)[:200]
        print(f"social sharing failed: {e}", file=sys.stderr)
    if not dry:
        STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
    set_output(more="true" if more and not state.get("error") else "false", shared=shared_now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
