"""Keyword guides: HTML pass-through, keyword check, body photos."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agents"))
import body_photos  # noqa: E402
import check_article  # noqa: E402
import publish_wordpress  # noqa: E402


def test_to_html_passes_html_blocks_through():
    md = "## Top\nSome *text*\n\n<table>\n<tr><td>A</td></tr>\n</table>\n\n<!-- photo: A B -->\n\n- item"
    out = publish_wordpress.to_html(md)
    assert "<table>\n<tr><td>A</td></tr>\n</table>" in out and "&lt;" not in out
    assert "<p>Some <em>text</em></p>" in out and "<ul><li>item</li></ul>" in out


def test_keyword_check_needs_outline_and_body():
    front = 'keywords:\n  - "highest paid us actors"\n  - "highest-paid actors in usa"\noutline:\n  - "Highest paid US actors on TV"\n'
    probs = check_article.keyword_problems(front, "The <b>highest paid US actors</b> list. Highest paid actors in USA, explained.")
    assert probs == ["keyword missing from the outline: highest-paid actors in usa"]


def test_body_photos_fill_once_and_skip_featured_photo():
    sheet = {"Ann Lee": {"photos": [{"file": "File:1.jpg", "thumb": "https://x/1.jpg", "url": "https://x/1o.jpg", "page": "https://c/1", "license": "CC BY 4.0", "author": "Pat"},
                                    {"file": "File:2.jpg", "thumb": "https://x/2.jpg", "url": "https://x/2o.jpg", "page": "https://c/2", "license": "CC0", "author": "Sam"}]}}
    text = '---\ncelebrity: "Ann Lee"\nimage_credit: "Photo: <a href=\\"https://c/1\\">Pat</a>"\n---\n\n### Ann Lee\n<!-- photo: Ann Lee -->\n\n### Bo\n<!-- photo: Bo Zed -->\n'
    new, missing = body_photos.fill(text, sheet, set())
    assert 'src="https://x/2.jpg"' in new and "Sam" in new and missing == []  # featured photo skipped; Bo Zed is not a tracked person, so no photo is looked for
    assert body_photos.fill(new, sheet, set())[0] == new  # already filled: unchanged
    new2, _ = body_photos.fill(text.replace(text.split("\n")[2] + "\n", ""), sheet, {"File:2.jpg"})  # no featured credit
    assert 'src="https://x/1.jpg"' in new2  # blocklist honoured
