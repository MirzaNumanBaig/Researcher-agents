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


class Add(unittest.TestCase):
    def test_excluded_countries_are_never_added(self):
        import countries
        import discover
        import trending_people as tp
        from datetime import date
        people = {"Q1": {"page": "Ana Silva", "name": "Ana Silva"}, "Q2": {"page": "Tom Hale", "name": "Tom Hale"}, "Q3": {"page": "Raj Rao", "name": "Raj Rao"}}
        cit = {"Q1": ["Q155"], "Q2": ["Q34"], "Q3": []}  # Brazil, Sweden, unknown
        old = tp.people_for, countries.countries_of
        tp.people_for = lambda titles: people
        countries.countries_of = lambda q, ids_out=None: (ids_out.update(cit), {"Q2": "Other"})[1]
        try:
            terms = [{"term": t, "traffic": 9000} for t in ("ana silva", "tom hale", "raj rao")]
            cfg = {"celebrities": [], "blocked": []}
            self.assertEqual(discover.add_trending(cfg, terms, date(2026, 12, 2), limit=5), ["Tom Hale"])
        finally:
            tp.people_for, countries.countries_of = old


if __name__ == "__main__":
    unittest.main()
