"""Runs agents/publish_wordpress.py against a mock WordPress REST API (stdlib only): python3 -m unittest discover tests"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO = Path(__file__).resolve().parent.parent
ARTICLE = ('---\ntitle: "Test"\nstatus: approved\nwp_status: draft\npermalink: "test-story"\ntags: ["Zz Late Tag", "Brand New"]\ncategories: ["News"]\n'
           'sources:\n  - "https://one.test/news/a-long-story-path"\n  - "https://two.test/news/another-long-story-path"\n---\n\nHello **world**. ' + "More real content here. " * 160 + "\n")


class Mock(BaseHTTPRequestHandler):
    tags = {f"Tag {i:03}": i for i in range(1, 123)}  # 122 tags: more than one page
    tags["Zz Late Tag"] = 500
    posts = []
    reject_taxonomy = False
    down = False  # every read fails: the gate must fail closed

    def log_message(self, *a):
        pass

    def send(self, code, body, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if self.down and "/posts" in self.path:
            return self.send(500, {"code": "down"})
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path.endswith("/tags"):
            names = sorted(self.tags.items())
            per, page = int(q.get("per_page", ["10"])[0]), int(q.get("page", ["1"])[0])
            return self.send(200, [{"id": i, "name": n} for n, i in names[(page - 1) * per:page * per]])
        if u.path.endswith("/categories"):
            return self.send(200, [{"id": 9, "name": "News"}])
        self.send(200, [], {"X-WP-Total": "0"})

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.endswith("/tags"):
            if data["name"] in self.tags:
                return self.send(400, {"code": "term_exists", "message": "A term with the name provided already exists.",
                                       "data": {"status": 400, "term_id": self.tags[data["name"]]}})
            self.tags[data["name"]] = 1000 + len(self.tags)
            return self.send(201, {"id": self.tags[data["name"]]})
        if self.reject_taxonomy and "tags" in data:
            return self.send(400, {"code": "rest_invalid_param", "message": "Invalid parameter(s): tags"})
        self.posts.append(data)
        self.send(201, {"id": 77, "link": "https://example.test/?p=77"})


def run_publisher(reject_taxonomy, log=None, down=False):
    Mock.posts, Mock.reject_taxonomy, Mock.down = [], reject_taxonomy, down
    server = HTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "agents").mkdir()
        (root / "articles").mkdir()
        (root / "config.json").write_text("{}")
        (root / "agents" / "publish_wordpress.py").write_text((REPO / "agents" / "publish_wordpress.py").read_text())
        (root / "agents" / "publish_gate.py").write_text((REPO / "agents" / "publish_gate.py").read_text())
        (root / "data").mkdir()
        (root / "data" / "published.json").write_text(json.dumps({"posts": log or []}))
        (root / "articles" / "a.md").write_text(ARTICLE)
        env = dict(os.environ, WP_URL=f"http://127.0.0.1:{server.server_port}", WP_USER="u", WP_APP_PASSWORD="p")
        res = subprocess.run([sys.executable, str(root / "agents" / "publish_wordpress.py")], env=env, capture_output=True, text=True)
        out = (root / "articles" / "a.md").read_text()
        Mock.log = json.loads((root / "data" / "published.json").read_text())["posts"]
    server.shutdown()
    return res, out


class PublishTests(unittest.TestCase):
    def test_existing_tag_beyond_first_page_is_reused(self):
        res, out = run_publisher(False)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn(500, Mock.posts[0]["tags"])  # found on page 2, not re-created
        self.assertIn("status: sent", out)

    def test_rejected_taxonomy_does_not_block_the_article(self):
        res, out = run_publisher(True)
        self.assertIn("status: sent", out)
        self.assertNotIn("tags", Mock.posts[0])


    def test_published_post_is_added_to_the_log(self):
        res, out = run_publisher(False)
        self.assertEqual([(e["wp_id"], e["slug"]) for e in Mock.log], [(77, "test-story")])
        self.assertIn("one.test/news/a-long-story-path", Mock.log[0]["sources"][0])

    def test_story_already_in_the_log_is_not_sent_again(self):
        seen = {"slug": "other", "title": "Other", "entity": "", "sources": ["https://www.one.test/news/a-long-story-path/?utm=1"], "wp_id": 5, "time": "2026-12-18T00:00:00Z"}
        res, out = run_publisher(False, log=[seen])
        self.assertEqual(Mock.posts, [])  # nothing created
        self.assertIn("status: skipped", out)
        self.assertIn("publish gate rule 4", out)

    def test_nothing_is_sent_when_the_site_cannot_be_read(self):
        res, out = run_publisher(False, down=True)
        self.assertEqual(Mock.posts, [])
        self.assertIn("status: approved", out)  # kept for the next run


if __name__ == "__main__":
    unittest.main()
