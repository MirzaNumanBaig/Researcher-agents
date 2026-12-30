"""One test per rule of the pre-publish gate, the event clustering and the duplicate cleanup (standard library only): python3 -m unittest discover tests"""
import csv
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "agents"))
import cluster_stories  # noqa: E402
import publish_gate as g  # noqa: E402

NOW = datetime(2026, 12, 19, 10, 0, tzinfo=timezone.utc)
CFG = {"celebrities": ["Kylie Minogue", "Sylvester Stallone", "Warren Buffett", "Scarlett Johansson"], "movies": ["Ray Gunn"]}
BODY = ("Kylie Minogue spoke about a stadium tour in a new interview. " * 60)  # 540 words
SRC = ["https://www.theguardian.com/music/2026/dec/18/kylie-stadium", "https://www.bbc.com/news/entertainment-123456"]


def post(title, slug, **kw):
    p = {"name": slug + ".md", "title": title, "slug": slug, "celebrity": "Kylie Minogue", "focus": "", "sources": list(SRC), "body": BODY, "readable": ""}
    p.update(kw)
    return p


class FakeSite:
    """The bits of the WordPress REST API the gate reads. `posts` is every post in any status (trash included)."""
    partial = False

    def __init__(self, posts=(), down=False):
        self.posts, self.down, self.calls = list(posts), down, []

    def statuses(self):
        return g.ALL_STATUSES

    def get(self, path):
        self.calls.append(path)
        if self.down:
            raise OSError("connection refused")
        q = parse_qs(urlparse(path).query)
        hits = list(self.posts)
        if "slug" in q:
            hits = [p for p in hits if p["slug"] == q["slug"][0]]
        if "search" in q:
            words = q["search"][0].lower().split()
            hits = [p for p in hits if any(w in p["title"]["rendered"].lower() for w in words)]
        return hits, {"X-WP-Total": str(len(hits))}


def wp_post(i, title, slug, status="publish"):
    return {"id": i, "slug": slug, "title": {"rendered": title}, "status": status, "date": "2026-12-18T10:00:00"}


def gate(site=None, log=(), **cfg):
    return g.Gate(site or FakeSite(), {**CFG, **cfg}, list(log), now=NOW)


class GateRules(unittest.TestCase):
    def test_clean_post_passes(self):
        d = gate().can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour"))
        self.assertTrue(d.ok, d.reason)

    def test_rule1_two_near_identical_posts_in_one_batch(self):
        gt = gate()
        self.assertTrue(gt.can_publish(post("Kylie Minogue says a stadium tour would be amazing", "kylie-stadium-tour")).ok)
        d = gt.can_publish(post("Kylie Minogue: a first stadium tour would be amazing", "kylie-first-stadium-tour", sources=["https://www.nme.com/news/kylie-1", "https://www.abc.net.au/news/kylie-2"]))
        self.assertEqual((d.ok, d.rule), (False, 1), d.reason)

    def test_rule2_slug_that_exists_only_in_trash(self):
        site = FakeSite([wp_post(1, "Something old", "kylie-minogue-stadium-tour", "trash")])
        d = gate(site).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour"))
        self.assertEqual((d.ok, d.rule), (False, 2), d.reason)
        self.assertIn("trash", site.calls[0])  # the lookup asks for every status, trash included

    def test_rule3_story_whose_copies_were_trashed(self):
        site = FakeSite([wp_post(7, "Warren Buffett’s will: $100m for Astrid, $20m for each child", "warren-buffett-will", "trash")])
        d = gate(site).can_publish(post("Warren Buffett's will: $100m for Astrid and $20m for each child", "buffett-will-astrid", celebrity="Warren Buffett"))
        self.assertEqual((d.ok, d.rule), (False, 3), d.reason)

    def test_rule3_same_person_different_event_passes(self):
        site = FakeSite([wp_post(7, "Kylie Minogue announces new album in March", "kylie-new-album")])
        self.assertTrue(gate(site).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium")).ok)

    def test_real_dec18_headlines_are_caught(self):  # titles of the repeats that were live on moduscarry.com
        for first, second in [("Kylie Minogue: a first stadium tour would be ‘amazing’", "Kylie Minogue says a stadium tour ‘would be amazing’"),
                              ("Stallone gets DeMille Award at Golden Eve, airing 5 January", "Stallone, 80, gets Golden Globes DeMille Award: ‘I’ll blow it’"),
                              ("Denis Villeneuve calls Nathan Fielder a ‘terrifying’ Bond villain", "Nathan Fielder pitched as Bond villain to Denis Villeneuve"),
                              ("Denis Villeneuve and Lance Oppenheim gush over Robert Pattinson", "Villeneuve and Oppenheim swap Robert Pattinson stories")]:
            site = FakeSite([wp_post(1, first, "first-post")])
            names = g.Names({"celebrities": ["Kylie Minogue", "Sylvester Stallone", "Robert Pattinson", "Denis Villeneuve"]})
            self.assertTrue(g.same_story(g.story(first, names), g.story(second, names)), (first, second))

    def test_rule3_other_celebrity_same_event(self):  # Ray Gunn under Sam Rockwell and under Scarlett Johansson
        site = FakeSite([wp_post(5, "Sam Rockwell leads Ray Gunn on Netflix, Johansson calls songs daunting", "sam-rockwell-ray-gunn")])
        d = gate(site).can_publish(post("Scarlett Johansson Says Singing in Ray Gunn Was Daunting", "scarlett-ray-gunn", celebrity="Scarlett Johansson"))
        self.assertEqual((d.ok, d.rule), (False, 3), d.reason)

    def test_rule4_published_log_same_source_or_same_story(self):
        entry = {"slug": "old", "title": "Something unrelated entirely", "entity": "", "sources": [SRC[0] + "?utm=x"], "wp_id": 9, "time": "2026-11-01T00:00:00Z"}
        d = gate(log=[entry]).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium"))
        self.assertEqual((d.ok, d.rule), (False, 4), d.reason)
        entry = {"slug": "kylie-stadium-tour", "title": "Kylie Minogue says a stadium tour would be amazing", "entity": "Kylie Minogue", "sources": [], "wp_id": 9, "time": "2026-12-18T00:00:00Z"}
        d = gate(log=[entry]).can_publish(post("Kylie Minogue: a first stadium tour would be amazing", "kylie-first-tour"))
        self.assertEqual((d.ok, d.rule), (False, 4), d.reason)

    def test_rule5_slug_wordpress_would_change(self):
        self.assertEqual(gate().can_publish(post("Kylie Minogue open to a stadium tour", "Kylie Minogue!! tour")).rule, 5)
        self.assertEqual(gate().can_publish(post("Kylie Minogue open to a stadium tour", "")).rule, 5)
        site = FakeSite([wp_post(3, "Stallone gets DeMille Award", "stallone-demille-award")])
        d = gate(site).can_publish(post("Sly honoured with a lifetime award", "stallone-demille-award-2"))
        self.assertEqual((d.ok, d.rule), (False, 5), d.reason)

    def test_rule6_too_thin(self):
        caption = post("Rebel Wilson smiles at Cinderella press night", "rebel-wilson-cinderella", body="Rebel Wilson smiled at the press night. That's the extent of what the source says. " * 3)
        self.assertEqual(gate().can_publish(caption).rule, 6)  # a one-line caption turned into an article
        self.assertEqual(gate().can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium", sources=[SRC[0]])).rule, 6)  # one source
        self.assertEqual(gate().can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium", sources=[SRC[0], "https://en.wikipedia.org/wiki/Kylie"])).rule, 6)  # Wikipedia is background, not a second source
        admits = post("Kylie Minogue open to a stadium tour", "kylie-stadium", body=BODY + "\n\n## Sources\n- x")
        self.assertTrue(gate().can_publish(admits).ok)  # the Sources list does not count as content, a long body still passes

    def test_rule7_daily_cap(self):
        today = NOW.strftime("%Y-%m-%dT10:00:00")
        site = FakeSite([{**wp_post(i, f"Unrelated headline number {i}", f"unrelated-{i}"), "date_gmt": today} for i in range(15)])
        d = gate(site).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium"))
        self.assertEqual((d.ok, d.rule, d.permanent), (False, 7, False), d.reason)

    def test_rule7_counts_by_utc_day_not_the_sites_time_zone(self):
        # Dec 26: last night's midnight-PKT post (19:11 UTC the day before) was counted, so the 5th slot of the day was refused
        yesterday = (NOW - g.timedelta(days=1)).strftime("%Y-%m-%dT19:11:00")
        today = NOW.strftime("%Y-%m-%dT10:00:00")
        posts = [{**wp_post(1, "Last night's midnight slot post", "last-night"), "date_gmt": yesterday}]
        posts += [{**wp_post(i, f"Unrelated headline number {i}", f"unrelated-{i}"), "date_gmt": today} for i in range(2, 6)]
        d = gate(FakeSite(posts), daily_cap=5).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium"))
        self.assertTrue(d.ok, d.reason)

    def test_rule0_fails_closed_when_the_site_is_down(self):
        d = gate(FakeSite(down=True)).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium"))
        self.assertEqual((d.ok, d.rule, d.permanent), (False, 0, False), d.reason)

    def test_rule0_fails_closed_when_the_log_is_missing_or_damaged(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "published.json"
            with self.assertRaises(OSError):
                g.load_log(p)
            p.write_text("{not json")
            with self.assertRaises(ValueError):
                g.load_log(p)
        gt = gate()
        gt.log_error = True
        self.assertEqual(gt.can_publish(post("Kylie Minogue open to a stadium tour", "kylie-stadium")).rule, 0)

    def test_log_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "published.json"
            g.save_log([], p)
            g.add_to_log(g.log_entry(post("T", "t"), 5, NOW), p)
            g.add_to_log(g.log_entry(post("T", "t"), 5, NOW), p)  # the same post twice is one entry
            self.assertEqual([e["wp_id"] for e in g.load_log(p)], [5])


class CreatePostIsGated(unittest.TestCase):
    def test_wp_refuses_the_create_endpoint_and_create_post_needs_a_decision(self):
        import publish_wordpress as pw
        with self.assertRaises(RuntimeError):
            pw.wp("posts", {"title": "x"})
        with self.assertRaises(RuntimeError):
            pw.create_post({"title": "x"}, g.Decision(False, 2, "no"))
        with self.assertRaises(RuntimeError):
            pw.create_post({"title": "x"}, None)

    def test_no_other_script_posts_to_the_posts_endpoint(self):
        for f in (REPO / "agents").glob("*.py"):
            if f.name in ("publish_wordpress.py", "publish_gate.py"):
                continue
            text = f.read_text()
            self.assertNotIn('wp("posts"', text, f.name)
            self.assertNotIn("wp/v2/posts\", ", text, f.name) if "method=\"POST\"" in text and "wp/v2/posts\"" in text else None


def brief(celeb, *stories):
    return {"batch": "2026-12-19 12:00", "celebrity": celeb, "stories": [
        {"title": t, "url": u, "outlets": [{"source": s, "url": u, "article_url": a} for s, a in outs]} for t, u, outs in stories]}


class Clustering(unittest.TestCase):
    names = g.Names(CFG)

    def test_one_event_in_two_briefs_becomes_one_merged_brief(self):
        a = brief("Scarlett Johansson", ("Scarlett Johansson Says Singing in Ray Gunn Was Daunting", "u1", [("Vulture", "https://vulture.com/a-long-article-1")]))
        b = brief("Ray Gunn", ("Sam Rockwell leads Ray Gunn on Netflix, Johansson calls songs daunting", "u2", [("Tom's Guide", "https://tomsguide.com/b-long-article-2")]))
        out = cluster_stories.plan([("a", a), ("b", b)], [], self.names)
        led = [k for k, v in out.items() if v]
        self.assertEqual(len(led), 1)  # one event, one article
        merged = out[led[0]]
        self.assertEqual({o["source"] for s in merged["stories"] for o in s["outlets"]}, {"Vulture", "Tom's Guide"})  # and it cites both outlets
        self.assertEqual(sum(1 for v in out.values() if v is None), 1)

    def test_same_story_under_two_people_is_listed_once_with_all_outlets(self):
        s1 = ("Villeneuve on Pattinson as Bond", "u1", [("Vulture", "https://vulture.com/x-long-article")])
        s2 = ("Villeneuve on Pattinson as Bond", "u1", [("Variety", "https://variety.com/y-long-article")])
        out = cluster_stories.plan([("a", brief("Robert Pattinson", s1)), ("b", brief("Denis Villeneuve", s2))], [], self.names)
        stories = [s for v in out.values() if v for s in v["stories"]]
        self.assertEqual(len(stories), 1)
        self.assertEqual(len(stories[0]["outlets"]), 2)

    def test_a_story_already_covered_is_dropped(self):
        covered = [g.story("Kylie Minogue says a stadium tour would be amazing", self.names, "Kylie Minogue")]
        b = brief("Kylie Minogue", ("Kylie Minogue: a first stadium tour would be amazing", "u1", [("NME", "https://nme.com/kylie-long-article")]))
        self.assertEqual(cluster_stories.plan([("a", b)], covered, self.names), {"a": None})

    def test_different_events_stay_separate(self):
        a = brief("Kylie Minogue", ("Kylie Minogue open to a stadium tour", "u1", [("NME", "https://nme.com/kylie-long-article")]))
        b = brief("Kylie Minogue", ("Kylie Minogue announces new album in March", "u2", [("NME", "https://nme.com/kylie-album-article")]))
        out = cluster_stories.plan([("a", a), ("b", b)], [], self.names)
        self.assertTrue(out["a"] and out["b"])


# ---------- cleanup against a mock WordPress ----------

def html_post(i, title, slug, date, links, words=600):
    body = "<p>" + ("word " * words) + "</p>" + "".join(f'<p><a href="{u}">source</a></p>' for u in links)
    return {"id": i, "slug": slug, "title": {"rendered": title}, "date_gmt": date, "link": f"http://site.test/{slug}/", "status": "publish", "content": {"rendered": body}}


A, B = "https://www.theguardian.com/music/2026/dec/18/kylie-stadium-long", "https://www.bbc.com/news/entertainment-123456"
POSTS = [
    html_post(1, "Kylie Minogue: a first stadium tour would be amazing", "kylie-stadium-tour", "2026-12-18T10:00:00", [A, B]),
    html_post(2, "Kylie Minogue says a stadium tour would be amazing", "kylie-stadium-tour-west-end", "2026-12-18T20:00:00", [A, B]),
    html_post(3, "Kylie Minogue open to a stadium tour and a West End show", "kylie-stadium-tour-west-end-2", "2026-12-18T20:01:00", [A, B]),
    html_post(4, "Stallone gets DeMille Award", "stallone-demille-award", "2026-12-18T11:00:00", [A, B]),
    html_post(5, "A thin one-liner", "thin-one-liner", "2026-12-10T11:00:00", [A], words=40),
]


class Mock(BaseHTTPRequestHandler):
    calls = []
    redirected = {}
    redirect_works = True
    firewall = False

    def log_message(self, *a):
        pass

    def respond(self, code, body, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()  # links name the mock itself, so the cleanup's redirect check fetches the mock
        self.wfile.write(json.dumps(body).replace("http://site.test", f"http://127.0.0.1:{self.server.server_port}").encode())

    def do_GET(self):
        Mock.calls.append(("GET", self.path))
        if not self.path.startswith("/wp-json"):  # a public page: 301 once Rank Math has the redirect (the mock remembers it)
            slug = self.path.strip("/")
            if slug in Mock.redirected and Mock.redirect_works:
                self.send_response(301)
                self.send_header("Location", Mock.redirected[slug])
                self.end_headers()
                return
            return self.respond(200, {})
        q = parse_qs(urlparse(self.path).query)
        page = int(q.get("page", ["1"])[0])
        self.respond(200, POSTS[(page - 1) * 50:page * 50], {"X-WP-TotalPages": "1", "X-WP-Total": str(len(POSTS))})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        Mock.calls.append(("POST", self.path, body))
        if self.path.endswith("updateRedirection") and body["redirectionUrl"].startswith("http") and Mock.firewall:
            return self.respond(403, {"code": "access_denied"})  # the site's firewall refuses a full address in the body
        if self.path.endswith("updateRedirection"):
            old = next(p for p in POSTS if p["id"] == body["objectID"])
            Mock.redirected[old["slug"]] = body["redirectionUrl"]
        self.respond(200, {})

    def do_DELETE(self):
        Mock.calls.append(("DELETE", self.path))
        self.respond(200, {})


def run_cleanup(*args, creds=False, redirect_works=True):
    Mock.calls, Mock.redirected, Mock.redirect_works = [], {}, redirect_works
    server = HTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "report.csv"
        env = dict(os.environ, WP_URL=f"http://127.0.0.1:{server.server_port}", WP_USER="u" if creds else "", WP_APP_PASSWORD="p" if creds else "")
        res = subprocess.run([sys.executable, str(REPO / "agents" / "cleanup_duplicates.py"), "--out", str(out), *args], env=env, capture_output=True, text=True)
        rows = list(csv.DictReader(out.open())) if out.exists() else []
    server.shutdown()
    return res, rows


class Cleanup(unittest.TestCase):
    def test_groups_the_copies_keeps_the_earliest_and_lists_thin_posts_apart(self):
        res, rows = run_cleanup()
        self.assertEqual(res.returncode, 0, res.stderr)
        groups = [r for r in rows if r["kind"] == "duplicates"]
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["kept_id"], "1")  # the earliest
        self.assertEqual(set(groups[0]["duplicate_ids"].split(" | ")), {"2", "3", "4"})
        thin = [r for r in rows if r["kind"] == "thin"]
        self.assertEqual([r["kept_id"] for r in thin], ["5"])

    def test_dry_run_changes_nothing(self):
        res, rows = run_cleanup()
        self.assertIn("DRY RUN", res.stdout)
        self.assertTrue(rows)
        self.assertEqual({c[0] for c in Mock.calls}, {"GET"})  # no POST, no DELETE

    def test_apply_redirects_then_trashes_duplicates_and_never_the_kept_post(self):
        res, rows = run_cleanup("--apply", creds=True)
        deleted = sorted(int(c[1].split("/posts/")[1].split("?")[0]) for c in Mock.calls if c[0] == "DELETE" and "/posts/" in c[1])
        self.assertEqual(deleted, [2, 3, 4])
        self.assertFalse(any("force=true" in c[1] for c in Mock.calls if c[0] == "DELETE"))  # Trash, never a permanent delete
        redirects = [c[2] for c in Mock.calls if c[0] == "POST" and c[1].endswith("updateRedirection")]
        self.assertEqual({r["objectID"] for r in redirects}, {2, 3, 4})
        self.assertTrue(all(r["redirectionUrl"].endswith("/kylie-stadium-tour/") and r["redirectionType"] == "301" for r in redirects))
        first_delete = next(i for i, c in enumerate(Mock.calls) if c[0] == "DELETE" and "/posts/" in c[1])
        self.assertTrue(any(c[0] == "POST" for c in Mock.calls[:first_delete]))  # redirect first

    def test_firewall_that_refuses_full_addresses_gets_a_path(self):
        Mock.firewall = True
        try:
            res, rows = run_cleanup("--apply", creds=True)
        finally:
            Mock.firewall = False
        self.assertEqual(sorted(int(c[1].split("/posts/")[1]) for c in Mock.calls if c[0] == "DELETE" and "/posts/" in c[1]), [2, 3, 4])

    def test_redirects_done_elsewhere_are_verified_not_assumed(self):
        res, rows = run_cleanup("--apply", "--redirects-done", creds=True)  # no redirect exists in the mock: nothing may be trashed
        self.assertEqual([c for c in Mock.calls if c[0] == "DELETE" and "/posts/" in c[1]], [])
        self.assertFalse(any(c[0] == "POST" and c[1].endswith("updateRedirection") for c in Mock.calls))
        self.assertNotEqual(res.returncode, 0)

    def test_a_post_is_not_trashed_when_its_301_does_not_answer(self):
        res, rows = run_cleanup("--apply", creds=True, redirect_works=False)
        self.assertEqual([c for c in Mock.calls if c[0] == "DELETE" and "/posts/" in c[1]], [])  # no confirmed redirect, nothing trashed
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("NOT trashed", res.stderr)


if __name__ == "__main__":
    unittest.main()


class Stage1Rules(unittest.TestCase):
    """Owner 2026-12-20: posting slots, gap items, a source link next to every figure or quote."""

    def test_slots_one_post_per_slot(self):
        gt = gate(gate={"slots_utc": [11, 13]})  # NOW is 10:00 UTC
        d = gt.can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour"))
        self.assertEqual((d.ok, d.rule, d.permanent), (False, 8, False))
        gt.now = NOW.replace(hour=12)
        self.assertTrue(gt.can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour")).ok)
        d = gt.can_publish(post("Sylvester Stallone wins DeMille award", "stallone-demille-award", celebrity="Sylvester Stallone", sources=["https://variety.com/a", "https://deadline.com/b"]))
        self.assertEqual((d.rule, d.permanent), (8, False))  # the 11:00 slot already has its post

    def test_gap_items_need_two_with_cited_urls(self):
        gt = gate(gate={"min_gap_items": 2})
        one = [f"Timeline | {SRC[0]}", "Next date | https://elsewhere.test/x"]
        d = gt.can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour", gap_items=one))
        self.assertEqual((d.rule, d.permanent), (6, True))
        two = [f"Timeline | {SRC[0]}", f"Next date | {SRC[1]}"]
        self.assertTrue(gt.can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour", gap_items=two)).ok)

    def test_figure_without_link_blocks(self):
        bad = BODY + "\n\nThe tour sold 120,000 tickets.\n\n## Sources\n- x\n"
        d = gate(gate={"fact_links": True}).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour", body=bad))
        self.assertEqual(d.rule, 6)
        good = BODY + f"\n\nThe tour sold 120,000 tickets, [the Guardian]({SRC[0]}) reported.\n\n## Sources\n- 2026 list\n"
        self.assertTrue(gate(gate={"fact_links": True}).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour", body=good)).ok)


class BodyImageRule(unittest.TestCase):
    def test_post_needs_a_body_picture(self):
        d = gate(gate={"min_body_images": 1}).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour"))
        self.assertEqual((d.rule, d.permanent), (9, True))
        body = BODY + '\n\n<figure class="mc-person"><img src="x"></figure>\n'
        self.assertTrue(gate(gate={"min_body_images": 1}).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour", body=body)).ok)
        self.assertTrue(gate(gate={"min_body_images": 1}).can_publish(post("Kylie Minogue open to a stadium tour", "kylie-minogue-stadium-tour", embed='{"kind": "x"}')).ok)


class NetworkRetry(unittest.TestCase):
    def test_a_short_network_outage_is_waited_out(self):
        from unittest import mock
        import io, urllib.error

        class Resp(io.BytesIO):
            headers = {"X-WP-Total": "0"}
            def __enter__(self): return self
            def __exit__(self, *a): return False
        calls = []

        def fake(req, timeout=0):
            calls.append(1)
            if len(calls) < 3:
                raise urllib.error.URLError("[Errno 101] Network is unreachable")
            return Resp(b"[]")
        with mock.patch.object(g.urllib.request, "urlopen", fake), mock.patch.object(g.time, "sleep", lambda s: None):
            self.assertEqual(g.Site("https://example.test", "u", "p").get("posts")[0], [])
        self.assertEqual(len(calls), 3)
