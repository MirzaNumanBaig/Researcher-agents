"""Google Trends parsing and matching: python3 -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agents"))
import google_trends as g  # noqa: E402

XML = """<rss xmlns:ht="https://trends.google.com/trending/rss"><channel>
<item><title>nicole kidman</title><ht:approx_traffic>20,000+</ht:approx_traffic>
<ht:news_item><ht:news_item_title>Big night</ht:news_item_title><ht:news_item_url>https://x.test/a</ht:news_item_url><ht:news_item_source>BBC</ht:news_item_source></ht:news_item></item>
<item><title>spotify</title><ht:approx_traffic>200+</ht:approx_traffic></item></channel></rss>"""


class T(unittest.TestCase):
    def test_parse_and_merge(self):
        items = g.parse(XML)
        self.assertEqual((items[0]["term"], items[0]["traffic"], items[0]["news"][0]["source"]), ("nicole kidman", 20000, "BBC"))
        terms = g.collect(lambda geo: XML if geo in ("AU", "GB") else "<bad")  # a broken feed is skipped
        self.assertEqual(terms[0]["countries"], ["Australia", "UK"])

    def test_match_needs_the_full_name(self):
        terms = g.collect(lambda geo: XML if geo == "AU" else "<bad")
        self.assertEqual(g.for_name("Nicole Kidman", terms)["countries"], ["Australia"])
        self.assertIsNone(g.for_name("Kidman Nicole", terms))


if __name__ == "__main__":
    unittest.main()
