"""body_photos: markers added when the writer put none, the featured photo is never repeated, Commons search fills a name the pool lacks."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agents"))
import body_photos as bp  # noqa: E402

ART = ('---\ntitle: "T"\ncelebrity: "Zed Star"\nstatus: pending\nimage_credit: "Photo: <a href=\\"https://x.test/featured\\">A</a>"\n---\n\n'
       "Lead.\n\n## One\n\nText.\n\n## Two\n\nText.\n\n## Three\n\nText.\n\n## Four\n\nText.\n\n## Sources\n- a\n")
PH = lambda page: {"file": page, "page": page, "url": page, "license": "CC BY 2.0", "author": "A", "description": "Zed Star", "width": 1600, "height": 1000}


class BodyPhotoTests(unittest.TestCase):
    def test_markers_added_under_first_and_last_content_heading(self):
        out = bp.add_markers(ART)
        self.assertEqual(out.count("<!-- photo: Zed Star -->"), 2)
        self.assertIn("## One\n\n<!-- photo: Zed Star -->", out)
        self.assertIn("## Four\n\n<!-- photo: Zed Star -->", out)
        self.assertEqual(bp.add_markers(out), out)

    def test_featured_photo_not_repeated_and_two_different_photos(self):
        sheet = {"Zed Star": {"photos": [PH("https://x.test/featured"), PH("https://x.test/p2"), PH("https://x.test/p3")]}}
        new, missing = bp.fill(bp.add_markers(ART), sheet, set())
        self.assertNotIn('src="https://x.test/featured"', new)
        self.assertIn("x.test/p2", new)
        self.assertIn("x.test/p3", new)
        self.assertEqual(missing, [])

    def test_commons_search_when_pool_has_nothing(self):
        with mock.patch.object(bp, "search_commons", return_value=[PH("https://c.test/place")]) as s:
            new, missing = bp.fill(ART.replace("## One\n", "## One\n\n<!-- photo: Some Pool -->\n"), {}, set())
        s.assert_called_with("Some Pool")
        self.assertIn("c.test/place", new)


if __name__ == "__main__":
    unittest.main()
