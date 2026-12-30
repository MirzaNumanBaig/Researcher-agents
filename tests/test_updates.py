"""Single-source gate, live-post updates (pending_briefs, stamp_article, publish_wordpress): python3 -m unittest discover tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "agents"))
import outlets  # noqa: E402


def brief(batch, names, celeb="Zed Star"):
    return {"batch": batch, "celebrity": celeb, "stories": [{"title": "t", "url": "u", "outlets": [{"source": n, "url": "x"} for n in names]}]}


def live_article(batch, outlets_n, extra=""):
    return (f'---\ntitle: "Live"\nstatus: sent\nwp_status: publish\nbatch: "{batch}"\ncelebrity: "Zed Star"\noutlets_n: {outlets_n}\n'
            f'wp_id: 77\nwp_link: "https://example.test/live/"\nwp_synced: publish\nimage: "images/a.webp"\nembed: {{"url": "https://x.test/1"}}\nseo_synced: 1\n{extra}---\n\nOld text.\n')


def workspace(tmp, cfg, briefs, articles):
    root = Path(tmp)
    (root / "agents").mkdir()
    for n in ("pending_briefs.py", "outlets.py", "stamp_article.py", "publish_wordpress.py", "embeds.py", "publish_gate.py", "cluster_stories.py"):
        if (REPO / "agents" / n).exists():
            shutil.copy(REPO / "agents" / n, root / "agents" / n)
    (root / "config.json").write_text(json.dumps(cfg))
    (root / "data").mkdir()
    (root / "data" / "published.json").write_text('{"posts": []}')  # the publish gate's log
    for rel, data in briefs.items():
        p = root / "briefs" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data))
    (root / "articles").mkdir()
    for name, text in articles.items():
        (root / "articles" / name).write_text(text)
    return root


def queue(root):
    res = subprocess.run([sys.executable, str(root / "agents" / "pending_briefs.py")], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)


class GateTests(unittest.TestCase):
    def test_worth_writing(self):
        self.assertFalse(outlets.worth_writing(brief("b", ["A"]), {}))
        self.assertTrue(outlets.worth_writing(brief("b", ["A", "B"]), {}))
        self.assertTrue(outlets.worth_writing(brief("b", ["A"]), {"single_source_ok": ["a"]}))
        self.assertFalse(outlets.worth_writing(brief("b", ["A", "A"]), {}))  # the same outlet twice is one outlet

    def test_single_source_waits_and_multi_source_is_queued(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = workspace(tmp, {"article_batches_back": 2}, {
                "2026-12-06-07-00/one.json": brief("2026-12-06 07:00", ["A"], "One"),
                "2026-12-06-07-00/two.json": brief("2026-12-06 07:00", ["A", "B"], "Two")}, {})
            q = queue(root)
            self.assertEqual([x["celebrity"] for x in q], ["Two"])
            self.assertEqual(q[0]["update"], "")


class UpdateQueueTests(unittest.TestCase):
    CFG = {"article_batches_back": 2, "updates": {"enabled": True, "max_age_hours": 24, "min_new_outlets": 2, "max_per_run": 3, "max_per_article": 1}}

    def run_case(self, article, outlet_names, newest="2026-12-06 10:00", cfg=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = workspace(tmp, cfg or self.CFG, {
                "2026-12-06-07-00/zed-star.json": brief("2026-12-06 07:00", outlet_names),
                f"{newest[:10]}-{newest[11:13]}-00/other.json": brief(newest, ["A", "B"], "Other")},
                {"2026-12-06-07-00-zed-star.md": article, f"{newest[:10]}-{newest[11:13]}-00-other.md": "---\nstatus: pending\n---\n\nx\n"})
            return queue(root)

    def test_two_new_outlets_queue_an_update(self):
        q = self.run_case(live_article("2026-12-06 07:00", 1), ["A", "B", "C"])
        self.assertEqual([(x["celebrity"], x["update"]) for x in q], [("Zed Star", "1")])
        self.assertEqual(q[0]["article"], "articles/2026-12-06-07-00-zed-star.md")

    def test_one_new_outlet_is_not_enough(self):
        self.assertEqual(self.run_case(live_article("2026-12-06 07:00", 2), ["A", "B", "C"]), [])

    def test_old_post_already_updated_or_disabled(self):
        self.assertEqual(self.run_case(live_article("2026-12-06 07:00", 1), ["A", "B", "C"], newest="2026-12-07 10:00"), [])  # older than 24 h
        self.assertEqual(self.run_case(live_article("2026-12-06 07:00", 1, "updates: 1\n"), ["A", "B", "C"]), [])
        self.assertEqual(self.run_case(live_article("2026-12-06 07:00", 1), ["A", "B", "C"], cfg={"article_batches_back": 2}), [])

    def test_article_without_outlet_stamp_is_never_updated(self):
        self.assertEqual(self.run_case(live_article("2026-12-06 07:00", 1).replace("outlets_n: 1\n", ""), ["A", "B", "C"]), [])


class FollowupTests(unittest.TestCase):
    """A later story on the same topic as a post that went live in the last 24 hours updates that post; a different project gets its own post."""
    CFG = {"article_batches_back": 2, "celebrities": ["Zed Star"],
           "updates": {"enabled": True, "max_age_hours": 24, "min_new_outlets": 2, "max_per_run": 3, "max_per_article": 3}}
    TITLE = "Zed Star signs on for Moon Heist sequel"

    def st(self, title, url, *more):
        return {"title": title, "url": url, "outlets": [{"source": u.split("/")[2], "url": u, "article_url": u} for u in (url,) + more]}

    def run_case(self, new_batch="2026-12-06 10:00", extra_front=""):
        live = live_article("2026-12-06 07:00", 2, extra_front).replace('title: "Live"', f'title: "{self.TITLE}"')
        nb = new_batch.replace(" ", "-").replace(":", "-")
        with tempfile.TemporaryDirectory() as tmp:
            root = workspace(tmp, self.CFG, {
                "2026-12-06-07-00/zed-star.json": {"batch": "2026-12-06 07:00", "celebrity": "Zed Star", "stories": [self.st(self.TITLE, "https://a.test/1", "https://f.test/9")]},
                f"{nb}/zed-star.json": {"batch": new_batch, "celebrity": "Zed Star", "stories": [
                    self.st("Zed Star's Moon Heist sequel gets a director", "https://b.test/2", "https://c.test/3"),
                    self.st("Zed Star cast in new Netflix comedy series", "https://d.test/4", "https://e.test/5")]}},
                {"2026-12-06-07-00-zed-star.md": live})
            (root / "data" / "published.json").write_text(json.dumps({"posts": [{"slug": "zed-star-moon-heist-sequel", "title": self.TITLE, "entity": "Zed Star",
                "focus": "zed star moon heist", "sources": ["https://a.test/1", "https://f.test/9"], "wp_id": 77, "time": "2026-12-06T07:00:00Z"}]}))
            q = queue(root)
            briefs = {x["article"]: json.loads((root / x["brief"]).read_text()) for x in q}
            return q, briefs

    def test_same_topic_updates_the_live_post_and_new_topic_is_a_new_post(self):
        q, briefs = self.run_case()
        self.assertEqual([(x["article"], x["update"]) for x in q],
                         [("articles/2026-12-06-07-00-zed-star.md", "1"), ("articles/2026-12-06-10-00-zed-star.md", "")])
        upd = briefs["articles/2026-12-06-07-00-zed-star.md"]
        self.assertEqual([s["url"] for s in upd["stories"]], ["https://a.test/1", "https://b.test/2"])  # old story + the new outlet's story
        self.assertEqual(upd["batch"], "2026-12-06 07:00")
        self.assertEqual([s["url"] for s in briefs["articles/2026-12-06-10-00-zed-star.md"]["stories"]], ["https://d.test/4"])

    def test_same_event_in_other_words_updates_the_post_whose_headline_was_rewritten(self):
        # Dec 27: #5862 went live as "...The Rock's Blunt Moment Goes Viral"; the same clip told as "Dwayne Johnson uses racial slur" became #5870
        self.TITLE = "Zed Star clip goes viral"
        live = live_article("2026-12-06 07:00", 2).replace('title: "Live"', f'title: "{self.TITLE}"')
        with tempfile.TemporaryDirectory() as tmp:
            # one batch back: the live post's batch has left the search window, as #5862's had by the midnight slot
            root = workspace(tmp, {**self.CFG, "article_batches_back": 1}, {
                "2026-12-06-07-00/zed-star.json": {"batch": "2026-12-06 07:00", "celebrity": "Zed Star",
                                                   "stories": [self.st("Zed Star surprises Kay Lee with on-air slur", "https://a.test/1", "https://f.test/9")]},
                "2026-12-06-10-00/zed-star.json": {"batch": "2026-12-06 10:00", "celebrity": "Zed Star",
                                                   "stories": [self.st("On-air slur by Zed Star surprises Kay Lee", "https://b.test/2", "https://c.test/3")]}},
                {"2026-12-06-07-00-zed-star.md": live})
            (root / "data" / "published.json").write_text(json.dumps({"posts": [{"slug": "zed-star-clip", "title": self.TITLE, "entity": "Zed Star",
                "sources": ["https://a.test/1"], "wp_id": 77, "time": "2026-12-06T07:00:00Z"}]}))
            q = queue(root)
        self.assertEqual([(x["article"], x["update"]) for x in q], [("articles/2026-12-06-07-00-zed-star.md", "1")])

    def test_after_24_hours_it_is_not_an_update(self):
        q, _ = self.run_case(new_batch="2026-12-07 10:00")
        self.assertEqual([x["update"] for x in q], [""])  # the sequel story is covered by the post: dropped, the Netflix story is new

    def test_post_updated_three_times_is_left_alone(self):
        q, _ = self.run_case(extra_front="updates: 3\n")
        self.assertEqual([x["update"] for x in q], [""])


class DailyCapTests(unittest.TestCase):
    def test_strongest_new_briefs_first_and_room_left_today(self):
        from datetime import datetime
        cfg = {"article_batches_back": 2, "max_new_per_run": 2, "gate": {"daily_cap": 8}}
        b = {f"2026-12-06-07-00/p{i}.json": brief("2026-12-06 07:00", [chr(65 + k) for k in range(i)], f"P{i}") for i in (2, 5, 3)}
        with tempfile.TemporaryDirectory() as tmp:
            root = workspace(tmp, cfg, b, {})
            self.assertEqual([x["celebrity"] for x in queue(root)], ["P5", "P3"])
            today = datetime.utcnow().strftime("%Y-%m-%dT01:00:00Z")
            (root / "data" / "published.json").write_text(json.dumps({"posts": [{"slug": f"s{i}", "title": f"t{i}", "time": today} for i in range(7)]}))
            self.assertEqual([x["celebrity"] for x in queue(root)], ["P5"])  # 7 made today: room for one more


class SpareArticleTests(unittest.TestCase):
    def test_one_spare_is_kept_ready_and_updates_do_not_count(self):
        from datetime import datetime
        cfg = {"article_batches_back": 2, "max_new_per_run": 2, "gate": {"daily_cap": 8, "slots_utc": [0, 23]}}
        b = {f"2026-12-06-07-00/p{i}.json": brief("2026-12-06 07:00", [chr(65 + k) for k in range(i)], f"P{i}") for i in (2, 5, 3)}
        now = datetime.utcnow().strftime("%Y-%m-%d %H:%M")
        with tempfile.TemporaryDirectory() as tmp:
            root = workspace(tmp, cfg, b, {})
            self.assertEqual(len(queue(root)), 2)  # nothing waits: the next post and a spare
            (root / "articles" / "w1.md").write_text(f'---\ntitle: "W"\nstatus: approved\nbatch: "{now}"\n---\n\nx\n')
            self.assertEqual(len(queue(root)), 1)  # one waits: one more is written
            (root / "articles" / "w2.md").write_text(f'---\ntitle: "W2"\nstatus: pending\nbatch: "{now}"\n---\n\nx\n')
            self.assertEqual(queue(root), [])  # next post and spare both ready


class StampTests(unittest.TestCase):
    def stamp(self, tmp, new_text, previous):
        d = Path(tmp)
        b = d / "b.json"
        b.write_text(json.dumps(brief("x", ["A", "B", "C"])))
        art, prev = d / "a.md", d / "prev.md"
        art.write_text(new_text)
        args = [sys.executable, str(REPO / "agents" / "stamp_article.py"), str(art), str(b)]
        if previous:
            prev.write_text(previous)
            args += ["--previous", str(prev)]
        subprocess.run(args, check=True, capture_output=True)
        return art.read_text()

    def test_new_article_gets_outlet_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("outlets_n: 3", self.stamp(tmp, '---\ntitle: "T"\nstatus: pending\n---\n\nBody\n', ""))

    def test_update_keeps_the_live_post_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self.stamp(tmp, '---\ntitle: "New"\nstatus: pending\nwp_status: draft\nseo_title: "s"\n---\n\nNew text.\n', live_article("b", 1))
            for want in ("status: sent", "update_pending: 1", "updates: 1", "wp_id: 77", "wp_status: publish", "outlets_n: 3", 'image: "images/a.webp"', 'embed: {"url": "https://x.test/1"}'):
                self.assertIn(want, out)
            self.assertNotIn("seo_synced", out)
            self.assertIn("New text.", out)

    def test_skipped_update_restores_the_live_article(self):
        with tempfile.TemporaryDirectory() as tmp:
            live = live_article("b", 1)
            self.assertEqual(self.stamp(tmp, "---\ntitle: x\nstatus: skipped\nskip_reason: nothing new\n---\n", live), live)


class UpdateHandler(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def reply(self, code, body, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if "/posts" in self.path and "include=" in self.path:
            return self.reply(200, [{"id": 77, "status": "publish", "link": "https://example.test/live/", "featured_media": 5}], {"X-WP-Total": "1"})
        if "/media" in self.path:
            return self.reply(200, [{"id": 5, "source_url": "https://example.test/a.jpg"}])
        if self.path.split("?")[0].endswith(("/tags", "/categories")):
            return self.reply(200, [])
        self.reply(200, [], {"X-WP-Total": "1"})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        UpdateHandler.calls.append((self.path.split("?")[0], data))
        self.reply(200, {"id": 77, "link": "https://example.test/live/"})


class PublishUpdateTests(unittest.TestCase):
    def test_update_changes_the_live_post_in_place(self):
        UpdateHandler.calls = []
        server = HTTPServer(("127.0.0.1", 0), UpdateHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        text = live_article("2026-12-06 07:00", 1, "update_pending: 1\ndescription: \"New excerpt\"\n").replace("Old text.", "Brand new **text**.")
        with tempfile.TemporaryDirectory() as tmp:
            root = workspace(tmp, {}, {}, {"a.md": text})
            env = dict(os.environ, WP_URL=f"http://127.0.0.1:{server.server_port}", WP_USER="u", WP_APP_PASSWORD="p")
            res = subprocess.run([sys.executable, str(root / "agents" / "publish_wordpress.py")], env=env, capture_output=True, text=True)
            out = (root / "articles" / "a.md").read_text()
        server.shutdown()
        self.assertEqual(res.returncode, 0, res.stderr)
        posts = [c for c in UpdateHandler.calls if c[0].endswith("/posts/77")]
        self.assertTrue(posts, UpdateHandler.calls)
        self.assertIn("Brand new <strong>text</strong>", posts[0][1]["content"])
        self.assertEqual(posts[0][1]["excerpt"], "New excerpt")
        self.assertNotIn("slug", posts[0][1])  # the URL never changes
        self.assertIn("update_pending: 0", out)
        self.assertIn("status: sent", out)


if __name__ == "__main__":
    unittest.main()


class VarietyTests(unittest.TestCase):
    def test_person_posted_recently_comes_after_others(self):
        from datetime import datetime
        cfg = {"article_batches_back": 2, "max_new_per_run": 2, "gate": {"daily_cap": 8}}
        b = {"2026-12-06-07-00/big.json": brief("2026-12-06 07:00", ["A", "B", "C", "D"], "Big Star"),
             "2026-12-06-07-00/small.json": brief("2026-12-06 07:00", ["A", "B"], "Small Star")}
        with tempfile.TemporaryDirectory() as tmp:
            root = workspace(tmp, cfg, b, {})
            self.assertEqual([x["celebrity"] for x in queue(root)][0], "Big Star")
            now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:00Z")
            (root / "data" / "published.json").write_text(json.dumps({"posts": [{"slug": "s", "title": "Other news", "entity": "Big Star", "time": now}]}))
            self.assertEqual([x["celebrity"] for x in queue(root)][0], "Small Star")
