import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agents"))
import embeds  # noqa: E402
import publish_gate  # noqa: E402

BODY = "Dacre Montgomery married Liv Pollock. Vogue Australia had the first pictures."


def ig(code, name, handle):
    return (f'<blockquote class="instagram-media" data-instgrm-permalink="https://www.instagram.com/p/{code}/">'
            f'<a href="https://www.instagram.com/p/{code}/">A post shared by {name} (@{handle})</a></blockquote>')


class EmbedTests(unittest.TestCase):
    def test_person_named_in_article_is_accepted(self):
        hits = embeds.scan_all(ig("DhPRKKrGZxd", "Liv Pollock", "liv.pollock"), set(), BODY)
        self.assertEqual([h["url"] for h in hits], ["https://www.instagram.com/p/DhPRKKrGZxd/"])
        self.assertEqual(hits[0]["who"], "Liv Pollock")

    def test_outlet_named_in_article_is_accepted(self):
        self.assertEqual(len(embeds.scan_all(ig("DhPOvdPknwg", "Vogue Australia", "vogueaustralia"), set(), BODY)), 1)

    def test_fan_and_unnamed_accounts_are_refused(self):
        page = ig("AAAAAAAAAAA", "Dacre Montgomery Fan", "dacrefan") + ig("BBBBBBBBBBB", "Random Person", "rando")
        self.assertEqual(embeds.scan_all(page, set(), BODY), [])

    def test_own_handle_still_accepted_without_name(self):
        page = '<blockquote class="instagram-media"><a href="https://www.instagram.com/p/CCCCCCCCCCC/">@dacremontgomery</a></blockquote>'
        self.assertEqual(len(embeds.scan_all(page, {"dacremontgomery"}, "")), 1)

    def test_tweet_by_named_person(self):
        page = ('<blockquote class="twitter-tweet"><p>Married!</p>&mdash; Liv Pollock (@livpollock) '
                '<a href="https://twitter.com/livpollock/status/1870000000000000000">Dec 21</a></blockquote>')
        hits = embeds.scan_all(page, set(), BODY)
        self.assertEqual(hits[0]["url"], "https://x.com/livpollock/status/1870000000000000000")

    def test_newest_first_and_capped(self):
        old = {"kind": "x", "url": "https://x.com/a/status/1000000000000000000"}
        new = {"kind": "x", "url": "https://x.com/a/status/1900000000000000000"}
        self.assertEqual(embeds.newest([old, new, old])[0], new)
        self.assertEqual(len(embeds.newest([old, new], limit=1)), 1)
        self.assertGreater(embeds.posted_ms({"kind": "instagram", "url": "https://www.instagram.com/p/DhPRKKrGZxd/"}),
                           embeds.posted_ms({"kind": "instagram", "url": "https://www.instagram.com/p/CCCCCCCCCCC/"}))

    def test_insert_all_spreads_and_skips_existing(self):
        html = "<ul><li>a</li></ul><p>intro</p><h2>One</h2><p>x</p><h2>Two</h2><p>y</p><h2>Three</h2><p>z</p><h2>Sources</h2>"
        e1 = {"kind": "instagram", "url": "https://www.instagram.com/p/AAAAAAAAAAA/", "who": "Liv Pollock"}
        e2 = {"kind": "instagram", "url": "https://www.instagram.com/p/BBBBBBBBBBB/"}
        out = embeds.insert_all(html, [e1, e2])
        self.assertLess(out.index("AAAAAAAAAAA"), out.index("<h2>One"))
        self.assertLess(out.index("<h2>Two"), out.index("BBBBBBBBBBB"))
        self.assertLess(out.index("BBBBBBBBBBB"), out.index("<h2>Three"))
        self.assertEqual(embeds.insert_all(out, [e1, e2]), out)

    def test_as_list_reads_old_and_new_fields(self):
        e = {"kind": "x", "url": "https://x.com/a/status/1"}
        self.assertEqual(embeds.as_list(json.dumps(e)), [e])
        self.assertEqual(embeds.as_list(json.dumps([e, e])), [e, e])
        self.assertEqual(embeds.as_list(""), [])

    def test_gate_counts_every_embed(self):
        e = {"kind": "x", "url": "https://x.com/a/status/1"}
        self.assertEqual(publish_gate.count_embeds(json.dumps([e, e])), 2)
        self.assertEqual(publish_gate.count_embeds(json.dumps(e)), 1)
        self.assertEqual(publish_gate.count_embeds(""), 0)


if __name__ == "__main__":
    unittest.main()


class NamedSourceLinkTests(unittest.TestCase):
    def test_plain_outlet_name_gets_the_link_the_article_already_uses(self):
        body = ("Intro [BuzzFeed says](https://b.test/x) a thing.\n\nBuzzFeed says the photo is from the 2025 show, which Billboard confirms.\n\n"
                "Later [per Billboard](https://bb.test/y).\n\n## Sources\n- [BuzzFeed](https://b.test/x)\n")
        out = publish_gate.link_named_sources(body)
        self.assertIn("[BuzzFeed](https://b.test/x) says the photo", out)
        self.assertEqual(publish_gate.unlinked_facts(out), [])

    def test_unknown_outlet_is_left_for_the_gate(self):
        body = "Intro [BuzzFeed](https://b.test/x).\n\nVariety says it made 90 million.\n"
        self.assertEqual(publish_gate.link_named_sources(body), body)
        self.assertEqual(len(publish_gate.unlinked_facts(body)), 1)


class HandleNameTests(unittest.TestCase):
    def test_linked_post_by_the_named_person_is_found(self):
        page = '<p>Momsen posted <a href="https://www.instagram.com/p/DhOX7FRn71q/">this</a> as @taylormomsen.</p>'
        hits = embeds.scan_all(page, set(), "Taylor Momsen shared a reel with Jim Carrey.")
        self.assertEqual(hits[0]["url"], "https://www.instagram.com/p/DhOX7FRn71q/")

    def test_linked_post_by_an_unnamed_account_is_refused(self):
        page = '<a href="https://www.instagram.com/p/DhOX7FRn71q/">x</a> @grinchfanpage'
        self.assertEqual(embeds.scan_all(page, set(), "Taylor Momsen shared a reel."), [])


class UpdateCapTests(unittest.TestCase):
    def test_no_cap_by_default(self):
        import pending_briefs as pb
        self.assertFalse(pb.update_cap_reached('updates: 9', {"max_per_article": 0}))
        self.assertTrue(pb.update_cap_reached('updates: 3', {"max_per_article": 3}))


class LatestPhotoTests(unittest.TestCase):
    def test_featured_photo_is_the_newest(self):
        import generate_images as g
        ph = lambda page, date, w=1600: {"page": page, "date": date, "width": w, "file": page}
        pool = [ph("old", "1985"), ph("new", "2025-09-25"), ph("mid", "2020-02-19"), ph("undated", "", 700)]
        self.assertEqual(g.pick_latest(pool, [], "")["page"], "new")
        self.assertEqual(g.pick_latest(pool, ["new"], "")["page"], "new")  # used before, still newest
        self.assertEqual(g.pick_latest([ph("old", "1985"), ph("undated", "", 700)], [], "")["page"], "undated")  # unknown date beats a 1985 photo


class GateRepairTests(unittest.TestCase):
    def test_same_report_gets_the_previous_source_link(self):
        body = "- Lead [The Guardian](https://g.test/a) says so.\n- She was 43, according to the same report.\n"
        out = publish_gate.link_named_sources(body)
        self.assertIn("[the same report](https://g.test/a)", out)
        self.assertEqual(publish_gate.unlinked_facts(out), [])

    def test_wikipedia_is_not_a_shared_story_source(self):
        names = publish_gate.Names({})
        st = publish_gate.story("Avengers hits $1 billion", names, sources=["https://en.wikipedia.org/wiki/Avengers:_Doomsday", "https://v.test/x"])
        self.assertEqual(st["sources"], {"v.test/x"})


class OutletEditionTests(unittest.TestCase):
    def test_country_editions_of_one_outlet_count_once(self):
        g = publish_gate.Gate.__new__(publish_gate.Gate)
        g.g = {**publish_gate.DEFAULTS, "min_words": 0}
        post = {"body": "word " * 10, "sources": ["https://www.aol.com/articles/x", "https://www.aol.co.uk/articles/x"]}
        self.assertIn("1 independent source", g.thin(post) or "")
