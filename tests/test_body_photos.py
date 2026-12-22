"""body_photos: markers added when the writer put none, the featured photo is never repeated, the person's own Commons photos fill a gap, places never get a picture."""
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
        new, missing = bp.fill(bp.add_markers(ART), sheet, set(), {})
        self.assertNotIn('src="https://x.test/featured"', new)
        self.assertIn("x.test/p2", new)
        self.assertIn("x.test/p3", new)
        self.assertEqual(missing, [])

    def test_person_photos_when_pool_has_nothing_and_places_stay_empty(self):
        with mock.patch.object(bp, "person_photos", return_value=[PH("https://c.test/zed")]) as s:
            text = ART.replace("## One\n", "## One\n\n<!-- photo: Zed Star -->\n").replace("## Two\n", "## Two\n\n<!-- photo: Some Pool -->\n")
            new, missing = bp.fill(text, {}, set(), {"profiles": {"Zed Star": {"photo_credit": "https://commons.wikimedia.org/wiki/File:Zed.jpg"}}})
        s.assert_called_once_with("Zed Star", {"photo_credit": "https://commons.wikimedia.org/wiki/File:Zed.jpg"})
        self.assertIn("c.test/zed", new)
        self.assertIn("<!-- photo: Some Pool -->\n\nText", new)  # a place gets no picture

    def test_photo_by_featured_photographer_is_skipped(self):
        art = ART.replace('status: pending\n', 'status: pending\nwp_image: "https://s.test/feat.webp"\n')
        sheet = {"Zed Star": {"photos": [dict(PH("https://x.test/dup"), author="A"), dict(PH("https://x.test/other"), author="B")]}}
        new, _ = bp.fill(art.replace("## One\n", "## One\n\n<!-- photo: Zed Star -->\n"), sheet, set(), {})
        self.assertNotIn("x.test/dup", new)
        self.assertIn("x.test/other", new)

if __name__ == "__main__":
    unittest.main()
