"""Create one featured image per article with Cloudflare Workers AI (standard library only).

Env (GitHub Actions secrets): CF_ACCOUNT_ID, CF_API_TOKEN.  The model is MODEL below (FLUX.1 schnell). CF_IMAGE_MODEL overrides it only where it is set explicitly (the test-image-model workflow, local runs); the sending workflows do not pass it.
For every article whose status is pending/approved/sent and that has no `image:` yet, it reads the front matter `image_prompt`
(a scene description the writer produced; never a real person), asks Cloudflare for an image, resizes and centre-crops it to exactly 1600x900 (config: OUT_WIDTH/OUT_HEIGHT), converts it to WebP (Pillow) and saves it as
articles/images/<article-name>.webp (git-ignored; the publish step uploads it in the same run) and adds `image:` and `image_alt:` to the front matter. publish_wordpress.py uploads it
and sets it as the post's featured image. Without the secrets, or with "ai_images": false in config.json, this does nothing, so the pipeline keeps working.
Only articles that are about to be (or were just) sent get an image, so no request is wasted on a drafts waiting for a human:
  approved                         always
  pending                          only with --include-pending (the writer workflow, which auto-approves and sends right after)
  sent without wp_media_id         only when the article is at most RETRY_HOURS old (retries a failed upload; never backfills old posts)
usage: generate_images.py [--max N] [--include-pending]
       generate_images.py --sample "scene" [--out file.webp]   one test image with CF_IMAGE_MODEL (nothing is saved to articles or WordPress)
Models (to change the live model, edit the MODEL default below), all inside Cloudflare's free 10,000 neurons/day at your volume (neurons per 1536x896 image, 6 tiles, rounded up):
  @cf/black-forest-labs/flux-2-klein-4b   ~156 (about 60 images/day free; multipart request, 1024x576 as proven in PR #5)
  @cf/black-forest-labs/flux-1-schnell    DEFAULT. ~70-110 (about 90+ images/day free; JSON, size not selectable)
  @cf/lykon/dreamshaper-8-lcm             the old default (its sample pictures were poor; price not in Cloudflare's table)
Each has its own request settings in MODEL_SETTINGS below. Leonardo Lucid/Phoenix cost 3,400-4,100 neurons per image (2-3 images/day free), so they are not offered.
"""
import base64
import io
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
import cf_accounts  # noqa: E402  several Cloudflare accounts: CF_ACCOUNT_ID/CF_API_TOKEN, then _2, _3 ...
ACCOUNT, TOKEN = (cf_accounts.load() or [("", "")])[0]
MODEL = os.environ.get("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")
BASE = os.environ.get("CF_API_BASE", "https://api.cloudflare.com/client/v4").rstrip("/")
_style = os.environ.get("CF_STYLE", "").strip()  # only the sample/test workflow sets it: "none" sends the scene as written
STYLE = "" if _style.lower() == "none" else (_style or "editorial photograph, cinematic lighting, shallow depth of field, rich colour, no text, no logos, no watermark, no people's faces")
FALLBACK = {  # used only when the writer gave no image_prompt; scenes, never people
    "movies": "a empty cinema auditorium with red seats and a bright projector beam",
    "tv": "a cosy living room with a glowing television in the evening",
    "music": "a concert stage with warm spotlights and an empty microphone stand",
    "fashion": "a runway with soft spotlights and rows of empty chairs",
}
# Final file: 1600x900 WebP. The model is asked for a canvas near that size (see gen_size)
# and the result is cover-cropped to the exact size, so the picture is never stretched.
OUT_W, OUT_H = int(os.environ.get("OUT_WIDTH", "1600")), int(os.environ.get("OUT_HEIGHT", "900"))
WEBP_QUALITY = int(os.environ.get("WEBP_QUALITY", "82"))
RETRY_HOURS = 168  # sent posts without a picture keep getting one for a week (a post with no image is held back from the site)
REDO_DAYS = 30  # how far back posts get the real photo added
DEFAULT_SCENE = "a red carpet at night with camera flashes and velvet ropes, no people"


def split(text):
    m = re.match(r"---\n(.*?)\n---\n\n?(.*)", text, re.S)
    return (m.group(1), m.group(2)) if m else ("", text)


def field(front, key):
    m = re.search(rf"^{key}: ?(.*)$", front, re.M)
    if not m:
        return ""
    v = m.group(1).strip()
    try:
        return json.loads(v) if v.startswith('"') else v
    except ValueError:
        return v.strip('"')


def set_field(front, key, value):
    line = f"{key}: {json.dumps(value)}"
    if re.search(rf"^{key}: ?.*$", front, re.M):
        return re.sub(rf"^{key}: ?.*$", lambda _: line, front, count=1, flags=re.M)
    return front + "\n" + line


def scene_for(front):
    p = field(front, "image_prompt").strip()
    if p:
        return p
    cats = (field(front, "categories") or "").lower()
    for k, v in FALLBACK.items():
        if k in cats:
            return v
    return DEFAULT_SCENE


# Request settings per model (Workers AI REST). A model not listed gets the dreamshaper-style defaults.
#   steps_key/steps: diffusion steps parameter (None: the model takes none)   multipart: FLUX.2 wants multipart form data, not JSON
#   size: (width, height) to ask for when CF_GEN_WIDTH/HEIGHT are not set     no_size: the model has no width/height input
MODEL_SETTINGS = {
    "@cf/lykon/dreamshaper-8-lcm": {"steps_key": "num_steps", "steps": 8},
    "@cf/black-forest-labs/flux-2-klein-4b": {"steps_key": None, "multipart": True, "size": (1024, 576)},
    "@cf/black-forest-labs/flux-1-schnell": {"steps_key": "steps", "steps": 4, "no_size": True},
}


def settings(model):
    return MODEL_SETTINGS.get(model, MODEL_SETTINGS["@cf/lykon/dreamshaper-8-lcm"])


def gen_size(model):
    """Size requested from the model: env override, else the model's own proven size, else 1536x896."""
    w, h = settings(model).get("size", (1536, 896))
    return int(os.environ.get("CF_GEN_WIDTH") or w), int(os.environ.get("CF_GEN_HEIGHT") or h)


def build_body(model, prompt, width, height):
    """Request fields for one image. CF_IMAGE_STEPS overrides the step count."""
    cfg = settings(model)
    body = {"prompt": f"{prompt}, {STYLE}" if STYLE else prompt}
    if not cfg.get("no_size"):
        body.update(width=width, height=height)
    if cfg.get("steps_key"):
        body[cfg["steps_key"]] = int(os.environ.get("CF_IMAGE_STEPS") or cfg["steps"])
    return body


def encode(model, fields):
    """(bytes, content-type): multipart form data for FLUX.2, JSON for the others."""
    if settings(model).get("multipart"):
        boundary = "----ra" + os.urandom(8).hex()
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
        return b"".join(parts) + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"
    return json.dumps(fields).encode(), "application/json"


def wants_image(status, stem, include_pending, now):
    """Whether an article of this status should get an image now. stem is the file name: YYYY-MM-DD-HH-MM-celebrity."""
    if status == "approved":
        return True
    if status == "pending":
        return include_pending
    if status == "sent":
        try:
            made = datetime.strptime(stem[:16], "%Y-%m-%d-%H-%M").replace(tzinfo=timezone.utc)
        except ValueError:
            return False
        return now - made <= timedelta(hours=RETRY_HOURS)
    return False


def render(prompt):
    body, ctype_in = encode(MODEL, build_body(MODEL, prompt, *gen_size(MODEL)))
    while True:
        creds = cf_accounts.active()
        if creds is None:
            raise RuntimeError(cf_accounts.none_left_message())
        req = urllib.request.Request(f"{BASE}/accounts/{creds[0]}/ai/run/{MODEL}", data=body, method="POST",
                                     headers={"Authorization": f"Bearer {creds[1]}", "Content-Type": ctype_in, "User-Agent": "researcher-agents"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw, ctype = r.read(), r.headers.get("Content-Type", "")
            cf_accounts.record(creds[0], cf_accounts.cost("image", MODEL))  # estimated neurons for the daily budget
            break
        except urllib.error.HTTPError as e:
            body_bytes = e.read()
            text = body_bytes.decode("utf-8", "replace")
            if cf_accounts.is_quota_error(text):
                cf_accounts.mark_spent(creds[0])  # this account is spent for today: the next one takes over
                if cf_accounts.active() is not None:
                    continue
            raise urllib.error.HTTPError(e.url, e.code, e.msg, e.headers, io.BytesIO(body_bytes))  # callers read the body to print the reason
    if ctype.startswith("image/"):
        return raw
    j = json.loads(raw)
    if not j.get("success", True):
        raise RuntimeError(str(j.get("errors"))[:200])
    img = (j.get("result") or {}).get("image")
    if not img:
        raise RuntimeError("no image in the response")
    return base64.b64decode(img)


def to_webp(raw):
    """Cover-crop the generated image to OUT_W x OUT_H and encode it as WebP. Returns (bytes, extension)."""
    try:
        from PIL import Image
    except ImportError:
        print("::warning::Pillow is not installed; keeping the original image format (pip install pillow)", file=sys.stderr)
        return raw, "png"
    img = Image.open(io.BytesIO(raw)).convert("RGB")
    scale = max(OUT_W / img.width, OUT_H / img.height)
    img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    left, top = (img.width - OUT_W) // 2, (img.height - OUT_H) // 2
    img = img.crop((left, top, left + OUT_W, top + OUT_H))
    out = io.BytesIO()
    img.save(out, "WEBP", quality=WEBP_QUALITY, method=6)
    return out.getvalue(), "webp"


def sample():
    """One test image with the configured model, to compare models before switching the pipeline over."""
    if not (ACCOUNT and TOKEN):
        sys.exit("CF_ACCOUNT_ID / CF_API_TOKEN are not set.")
    scene = sys.argv[sys.argv.index("--sample") + 1]
    out = Path(sys.argv[sys.argv.index("--out") + 1]) if "--out" in sys.argv else Path("sample.webp")
    try:
        data, ext = to_webp(render(scene))
    except urllib.error.HTTPError as e:
        sys.exit(f"{MODEL}: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:300]}")
    out.write_bytes(data)
    print(f"ok {MODEL}: {out} ({len(data) // 1024} KB, {OUT_W}x{OUT_H} {ext})")


def usage_file():
    return cf_accounts.usage_path()  # articles/image-meta/_usage.json (IMG_META_DIR moves it); also holds the per-account neuron estimates


def used_today(today):
    u = cf_accounts.read_today()
    return u.get("images", 0) if u.get("date") == today else 0


def add_used(today, n):
    """Count image attempts for today; the per-account neuron estimates and the history kept by cf_accounts in the same file are preserved."""
    u = cf_accounts.read_today()
    u["images"] = u.get("images", 0) + n
    cf_accounts.write(u)


def brief_image(front):
    """The news photo link in this article's brief (only used when image_pipeline.reference_images is on), else ''."""
    slug = lambda t: re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")  # noqa: E731
    try:
        brief = json.loads((ROOT / "briefs" / slug(field(front, "batch")) / f"{slug(field(front, 'celebrity'))}.json").read_text())
        return next((st["image"] for st in brief["stories"] if st.get("image")), "")
    except (OSError, ValueError, KeyError):
        return ""


def face_top(img, height):
    """Top edge of an OUT_H-high window (img is already scaled to cover) that keeps the faces in frame, else None. Needs opencv (optional)."""
    try:
        import cv2
        import numpy as np
        gray = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
        k = 800 / max(gray.shape)
        small = cv2.resize(gray, None, fx=k, fy=k) if k < 1 else gray
        k = min(k, 1)
        det = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        faces = det.detectMultiScale(small, 1.1, 5, minSize=(max(30, int(small.shape[0] * 0.04)),) * 2)
        if not len(faces):
            return None
        top = min(y for _, y, _, h in faces) / k
        bottom = max(y + h for _, y, _, h in faces) / k
        want = top - 0.25 * (bottom - top) if bottom - top > height * 0.5 else (top + bottom) / 2 - height * 0.4  # close-up: keep the hair; else faces sit in the upper-middle
        return int(min(max(want, 0), img.height - height))
    except Exception:
        return None


def licensed_photo(front):
    """(webp bytes, alt, credit html) from data/licensed_images.json when the post's title or tags match one of the licensed images, else None.
    The image is cover-cropped to 1600x900 (image `focus`: top / center / bottom picks the strip that is kept)."""
    path = ROOT / "data" / "licensed_images.json"
    if not ((json.loads((ROOT / "config.json").read_text()).get("image_pipeline") or {}).get("licensed_images") and path.exists()):
        return None
    try:
        from PIL import Image
        import html as _h
        text = (field(front, "title") + " " + " ".join(re.findall(r'"([^"]+)"', (re.search(r"^tags: ?(\[.*\])$", front, re.M) or [None, ""])[1]))).lower()
        for src in json.loads(path.read_text()).get("sources", []):
            for im in src.get("images", []):
                if not any(k.lower() in text for k in im.get("keywords", [])):
                    continue
                req = urllib.request.Request(im["url"], headers={"User-Agent": "Mozilla/5.0 (ModusCarry image fetch)"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    img = Image.open(io.BytesIO(r.read())).convert("RGB")
                scale = max(OUT_W / img.width, OUT_H / img.height)
                img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
                focus = im.get("focus", "auto")  # auto: keep the faces in frame; else top / center / bottom
                top = face_top(img, OUT_H) if focus == "auto" else None
                if top is None:
                    top = {"top": 0, "bottom": img.height - OUT_H}.get(focus, (img.height - OUT_H) // 3)
                left = (img.width - OUT_W) // 2
                out = io.BytesIO()
                img.crop((left, top, left + OUT_W, top + OUT_H)).save(out, "WEBP", quality=WEBP_QUALITY, method=6)
                rel = "nofollow noopener" if src.get("nofollow") else "noopener"
                credit = f'Image: <a href="{_h.escape(src["credit_url"])}" rel="{rel}">{_h.escape(src["credit_text"])}</a>'
                return out.getvalue(), im.get("alt") or field(front, "title"), credit
    except Exception as e:
        print(f"licensed image unavailable for {field(front, 'title')} ({e})", file=sys.stderr)
    return None


def used_photo_pages():
    """Commons page URLs of the real photos already used by articles, OLDEST use first (a photo used again moves to the end)."""
    import html as _h
    order = []
    for f in sorted((ROOT / "articles").glob("*.md")):  # file names start with the date, so this is chronological
        credit = _h.unescape(field(split(f.read_text())[0], "image_credit"))
        m = re.match(r'Photo: <a href="(https?://[^"]+)"', credit)  # real-photo credits start with a link to the photo's page (Commons or Flickr)
        if m:
            u = m.group(1)
            if u in order:
                order.remove(u)
            order.append(u)
    return order


def _topic_words(title, name=""):
    skip = {w.lower() for w in name.split()} | set("the and with from after before this that over into about more than just says say".split())
    return [w for w in re.findall(r"[a-z0-9]{4,}", (title or "").lower()) if w not in skip]


def recency(p, now_year=None):
    """Sort value for how recent a photo is: its year; an undated photo (Flickr gives none) counts as 10 years old, so it beats truly old ones."""
    now_year = now_year or datetime.now(timezone.utc).year
    y = (p.get("date") or "")[:4]
    return int(y) if y.isdigit() else now_year - 10


def pick_latest(photos, used, title=""):
    """Owner 2026-12-23: the featured image is the celebrity's LATEST photo. Newest year first; within that year an unused photo first, then one
    that matches the headline. A photo already used elsewhere is still taken when nothing newer exists (the latest face beats a fresh old one)."""
    photos = [p for p in photos or [] if p.get("page")]
    if not photos:
        return None
    used, words = set(used), _topic_words(title)
    hay = lambda p: f"{p.get('file', '')} {p.get('description', '')} {p.get('category', '')}".lower()
    return max(photos, key=lambda p: (recency(p), (p.get("date") or ""), p["page"] not in used, sum(1 for w in words if w in hay(p)), -photos.index(p)))


def pick_photo(photos, used, title="", reuse=False):
    """The photo for this article. Unused photos first: the best-ranked one, unless the headline matches another better (premiere, Cannes, the film's name).
    When every photo of the person is used: None (so the caller can use something else), or with reuse=True the LEAST recently used one."""
    photos = [p for p in photos or [] if p.get("page")]
    if not photos:
        return None
    used = list(used)
    words = _topic_words(title)

    def topic(p):
        hay = f"{p.get('file', '')} {p.get('description', '')} {p.get('category', '')}".lower()
        return min(4.0, 1.5 * sum(1 for w in words if w in hay))

    fresh = [p for p in photos if p["page"] not in used]
    if fresh:
        return max(fresh, key=lambda p: (topic(p), -fresh.index(p)))
    if not reuse:
        return None
    return min(photos, key=lambda p: (used.index(p["page"]), -topic(p)))


def compose(img):
    """WebP bytes of a 1600x900 featured image from a PIL image. Portrait photos are centred on a blurred copy of themselves so the face is never cropped."""
    from PIL import Image, ImageFilter
    scale = max(OUT_W / img.width, OUT_H / img.height)
    if img.width / img.height >= OUT_W / OUT_H * 0.85:  # landscape-ish: plain cover crop
        big = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
        left, top = (big.width - OUT_W) // 2, (big.height - OUT_H) // 6
        canvas = big.crop((left, top, left + OUT_W, top + OUT_H))
    else:
        bg = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
        top = max(0, (bg.height - OUT_H) // 5)
        canvas = bg.crop(((bg.width - OUT_W) // 2, top, (bg.width - OUT_W) // 2 + OUT_W, top + OUT_H)).filter(ImageFilter.GaussianBlur(40))
        fg = img.resize((round(img.width * OUT_H / img.height), OUT_H), Image.LANCZOS)
        canvas.paste(fg, ((OUT_W - fg.width) // 2, 0))
    out = io.BytesIO()
    canvas.save(out, "WEBP", quality=WEBP_QUALITY, method=6)
    return out.getvalue()


def news_candidates(front):
    """[(image url, outlet, article url)] from this article's brief: the news stories' own pictures, best-looking first (no Google thumbnails or logos)."""
    slug = lambda t: re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")  # noqa: E731
    try:
        brief = json.loads((ROOT / "briefs" / slug(field(front, "batch")) / f"{slug(field(front, 'celebrity'))}.json").read_text())
    except (OSError, ValueError):
        return []
    out = []
    for st in brief.get("stories", []):
        for o in st.get("outlets") or []:
            img, page = o.get("image") or "", o.get("article_url") or ""
            if img.startswith("http") and page.startswith("http") and not re.search(r"gstatic|googleusercontent|google\.com|logo|favicon|avatar|placeholder", img, re.I):
                out.append((img, o.get("source") or urllib.parse.urlparse(page).netloc, page))
    return list(dict.fromkeys(out))


def news_photo(front, tries=4):
    """(webp bytes, alt, credit) from a news story's own picture, credited to the outlet with a link to the story (image_pipeline.credited_news_images).
    LAST resort, after the free-licence photo pool. The picture must show one clear face (same OpenCV check as the pool) and be at least 800 px wide.
    Crediting a source does not make a picture free to use; this is for owners who accept that and remove a picture when its owner asks."""
    if not (json.loads((ROOT / "config.json").read_text()).get("image_pipeline") or {}).get("credited_news_images"):
        return None
    try:
        from PIL import Image
        import html as _h
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import commons_photos as cp
        try:
            ban = set(json.loads((ROOT / "data" / "photo_blocklist.json").read_text()).get("files", []))
        except (OSError, ValueError):
            ban = set()
        for img_url, outlet, page in news_candidates(front)[:tries]:
            if img_url in ban or page in ban:
                continue
            try:
                req = urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0 (ModusCarry image fetch)", "Referer": page})
                with urllib.request.urlopen(req, timeout=40) as r:
                    raw = r.read()
                img = Image.open(io.BytesIO(raw)).convert("RGB")
            except Exception:
                continue
            if img.width < 800 or img.height < 450:
                continue
            res = cp.detect_faces(raw)
            if res is None:
                print("news photo skipped: OpenCV is not installed, so the face check cannot run", file=sys.stderr)
                return None
            if not cp.judge_faces(*res)[0]:
                continue
            credit = f'Image: <a href="{_h.escape(page)}" rel="nofollow noopener">{_h.escape(outlet)}</a> (cropped)'
            return compose(img), f"{field(front, 'celebrity')}: {field(front, 'title')}"[:200], credit
    except Exception as e:
        print(f"news photo unavailable for {field(front, 'celebrity')} ({e})", file=sys.stderr)
    return None


def source_photo(front, tries=6):
    """(webp bytes, alt, credit) from the lead picture (og:image) of the pages the article itself cites, credited to the outlet with a link.
    Used when nothing else gave a picture, so a post never has to stay without one. No face check (the owner chose this: every post gets its reference image);
    at least 400 px wide. Same rules as news_photo: credited, never claimed as free, removed when its owner asks."""
    if not (json.loads((ROOT / "config.json").read_text()).get("image_pipeline") or {}).get("credited_news_images"):
        return None
    try:
        from PIL import Image
        import html as _h
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import fetch_images as fi
        try:
            ban = set(json.loads((ROOT / "data" / "photo_blocklist.json").read_text()).get("files", []))
        except (OSError, ValueError):
            ban = set()
        block = re.search(r"^sources:\s*\n((?:[ \t]+-.*\n?)+)", front + "\n", re.M)
        pages = re.findall(r'https?://[^\s"\']+', block.group(1)) if block else []
        pages = list(dict.fromkeys(pages + [c[2] for c in news_candidates(front)]))
        if len(pages) < 3:  # the brief's own outlet links (Google News links are resolved to the publisher page)
            slug = lambda t: re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")  # noqa: E731
            try:
                brief = json.loads((ROOT / "briefs" / slug(field(front, "batch")) / f"{slug(field(front, 'celebrity'))}.json").read_text())
                for st in brief.get("stories", []):
                    for o in st.get("outlets") or []:
                        u = o.get("article_url") or o.get("url") or ""
                        if u.startswith("http"):
                            try:
                                pages.append(fi.fs.resolve(u))
                            except Exception:
                                pages.append(u)
            except (OSError, ValueError):
                pass
            pages = list(dict.fromkeys(pages))
        for page in pages[:tries]:
            if page in ban:
                continue
            try:
                html_, final = fi.fetch_head(page)
                img_url = fi.page_image(html_, final)
                if not img_url or img_url in ban or re.search(r"gstatic|googleusercontent|google\.com|logo|favicon|avatar|placeholder", img_url, re.I):
                    continue
                req = urllib.request.Request(img_url, headers={"User-Agent": "Mozilla/5.0 (ModusCarry image fetch)", "Referer": final})
                with urllib.request.urlopen(req, timeout=40) as r:
                    img = Image.open(io.BytesIO(r.read())).convert("RGB")
            except Exception:
                continue
            if img.width < 400 or img.height < 225:
                continue
            outlet = urllib.parse.urlparse(final).netloc.removeprefix("www.")
            credit = f'Image: <a href="{_h.escape(final)}" rel="nofollow noopener">{_h.escape(outlet)}</a> (cropped)'
            return compose(img), f"{field(front, 'celebrity')}: {field(front, 'title')}"[:200], credit
    except Exception as e:
        print(f"source photo unavailable for {field(front, 'celebrity')} ({e})", file=sys.stderr)
    return None


def real_photo(front, body=""):
    """(webp bytes, alt, credit) from data/character-sheet.json (newest free-licence Commons photo of the article's celebrity), else None.
    Portrait photos are centred on a blurred copy of themselves so the face is never cropped. Needs image_pipeline.real_photos true."""
    if not (json.loads((ROOT / "config.json").read_text()).get("image_pipeline") or {}).get("real_photos"):
        return None
    try:
        from PIL import Image, ImageFilter
        sheet = json.loads((ROOT / "data" / "character-sheet.json").read_text())
        who = field(front, "celebrity")
        entry = sheet.get(who) or {}
        if not entry.get("photos") and body:
            # a film or show has no photo of its own (Dune: Part Three, Dec 29): use the person the article names most who has one
            low = body.lower()
            named = sorted(((low.count(n.lower()), n) for n, e in sheet.items() if e.get("photos") and n.lower() in low), reverse=True)
            if named:
                who, entry = named[0][1], sheet[named[0][1]]
        reuse = (json.loads((ROOT / "config.json").read_text()).get("image_pipeline") or {}).get("reuse_real_photos", True)
        try:
            ban = set(json.loads((ROOT / "data" / "photo_blocklist.json").read_text()).get("files", []))  # photos the owner banned
        except (OSError, ValueError):
            ban = set()
        pool = [p for p in entry.get("photos") or [] if p.get("file") not in ban]
        big = [p for p in pool if (p.get("width") or 0) >= 1200]  # owner 2026-12-20: featured source at least 1200 px wide when the person has one
        photo = pick_latest(pool, used_photo_pages(), field(front, "title"))  # the newest photo of the person
        if photo and (photo.get("width") or 0) < 1200:  # owner 2026-12-20: at least 1200 px when a photo of the same year has it
            same_year = [p for p in big if recency(p) == recency(photo)]
            photo = pick_latest(same_year, used_photo_pages(), field(front, "title")) or photo
        if not reuse and photo and photo["page"] in used_photo_pages():
            photo = pick_photo(pool, used_photo_pages(), field(front, "title"), False) or photo
        if not photo:
            return None  # this person has no free photo at all (or reuse is off and every one is used)
        req = urllib.request.Request(photo.get("thumb") or photo["url"], headers={"User-Agent": "Researcher-agents/1.0 (news site photo credits; https://github.com/MirzaNumanBaig/Researcher-agents)"})
        with urllib.request.urlopen(req, timeout=60) as r:
            img = Image.open(io.BytesIO(r.read())).convert("RGB")
        data = compose(img)
        import html; desc = html.unescape(photo.get("description") or "photographed in 2026")
        import html as _h
        credit = (f'Photo: <a href="{_h.escape(photo["page"])}" rel="noopener">{_h.escape(photo.get("author") or "Wikimedia Commons contributor")}</a>, '
                  f'<a href="{_h.escape(photo.get("license_url") or photo["page"])}" rel="noopener">{_h.escape(photo["license"])}</a>, '
                  f'via <a href="{_h.escape(photo["page"])}" rel="noopener">{_h.escape(photo.get("provider") or "Wikimedia Commons")}</a> (cropped)')
        return data, f"{who}: {desc}"[:200], credit
    except Exception as e:
        print(f"real photo unavailable for {field(front, 'celebrity')} ({e}); using an AI scene", file=sys.stderr)
        return None


def main():
    if "--sample" in sys.argv:
        return sample()
    cfg_ = json.loads((ROOT / "config.json").read_text())
    pipe_ = cfg_.get("image_pipeline") or {}
    ai_on = cfg_.get("ai_images", True) is not False and bool(ACCOUNT and TOKEN)  # AI pictures need Cloudflare; real photos do not
    if not ai_on and not (pipe_.get("real_photos") or pipe_.get("licensed_images") or pipe_.get("credited_news_images")):
        print("AI images are off (or Cloudflare is not configured) and real photos are not enabled; no images generated.")
        return
    limit = int(sys.argv[sys.argv.index("--max") + 1]) if "--max" in sys.argv else 20
    out_dir = ROOT / "articles" / "images"
    now = datetime.now(timezone.utc)
    real_on = bool(any((json.loads((ROOT / "config.json").read_text()).get("image_pipeline") or {}).get(k) for k in ("real_photos", "licensed_images", "credited_news_images")))
    done = failed = 0
    today = now.strftime("%Y-%m-%d")
    try:
        cap = max(1, cf_accounts.count()) * int(os.environ.get("IMG_DAILY_IMAGE_CAP") or (json.loads((ROOT / "config.json").read_text()).get("image_pipeline") or {}).get("daily_image_cap", 40))  # the cap is per account: two accounts, twice the attempts
    except (OSError, ValueError):
        cap = 40
    try:  # the Article -> Image pipeline (agents/imagegen); any problem falls back to the writer's scene prompt below
        from imagegen import config as icfg, llm as illm, pipeline as ipipe
        use_pipeline, llm = icfg.get("enabled"), illm.get_llm()
    except Exception as e:
        print(f"image pipeline unavailable ({e}); using the writer's scene prompt", file=sys.stderr)
        use_pipeline, llm = False, None
    for f in sorted((ROOT / "articles").glob("*.md"), reverse=True):
        if done >= limit:
            break
        front, body = split(f.read_text())
        have = field(front, "image") and (ROOT / "articles" / field(front, "image")).exists()
        # images are not stored in git: an article needs one until WordPress has it (wp_media_id) or the file exists in this run
        # redo: a post made earlier with one of OUR AI pictures (file name = article name) gets the real photo too; hand-picked images are never touched
        redo = bool(real_on and field(front, "status") == "sent" and field(front, "wp_media_id") and not field(front, "image_credit")
                    and f.stem in field(front, "wp_image") and now - datetime.strptime(f.stem[:16], "%Y-%m-%d-%H-%M").replace(tzinfo=timezone.utc) <= timedelta(days=REDO_DAYS))
        if (field(front, "wp_media_id") and not redo) or have or (not redo and not wants_image(field(front, "status"), f.stem, "--include-pending" in sys.argv, now)):
            continue
        rp = licensed_photo(front) or real_photo(front, body) or (None if redo else (news_photo(front) or source_photo(front)))  # licensed press image, then a free-licence photo, then (if allowed) a credited news picture
        if redo and not rp:
            continue
        if rp:  # a real, free-licence photo of the person beats any AI picture; no Cloudflare neurons used
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{f.stem}.webp").write_bytes(rp[0])
            front = set_field(set_field(set_field(front, "image", f"images/{f.stem}.webp"), "image_alt", rp[1]), "image_credit", rp[2])
            front = re.sub(r"^wp_media_id: ?.*\n?", "", front, flags=re.M).strip("\n")  # the publish step then uploads the new picture and sets it as the featured image
            f.write_text(f"---\n{front}\n---\n\n{body}")
            done += 1
            print(f"ok {f.name} -> real photo")
            continue
        if not ai_on:
            continue  # no real photo exists for this person and AI pictures are off: the post goes out without a featured image
        if used_today(today) >= cap:
            print(f"daily image cap reached ({cap} attempts today, UTC); the remaining AI pictures wait until tomorrow so the free allowance is not used up")
            break
        res = None
        if use_pipeline:
            try:
                res = ipipe.run(ipipe.article_from_front(front, body, f.stem, field, brief_image(front) if icfg.get("reference_images") else ""), llm=llm)
            except Exception as e:
                print(f"pipeline error for {f.name}: {e}; using the writer's scene prompt", file=sys.stderr)
        if res is not None:
            add_used(today, max(1, len(res["attempts"])))
            if not res["ok"]:  # rejected by the quality check on every attempt, or the API failed: better no image than a bad one
                failed += 1
                why = res["error"] or "; ".join(r for a in res["attempts"] for r in a["reasons"]) or "unknown"
                print(f"FAIL {f.name}: no usable image ({why})", file=sys.stderr)
                if any(c in res["error"] for c in ("HTTP 401", "HTTP 403", "HTTP 429")):
                    break  # bad key or rate limit: stop instead of hammering the API
                continue
            data, ext = res["image"], res["ext"]
            front = set_field(front, "image_alt", res["alt"])
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{f.stem}.{ext}").write_bytes(data)
            front = set_field(front, "image", f"images/{f.stem}.{ext}")
            f.write_text(f"---\n{front}\n---\n\n{body}")
            done += 1
            print(f"ok {f.name} -> images/{f.stem}.{ext} ({len(data)//1024} KB, {res['analysis']['story_type']}, {res['prompt_source']} prompt)")
            continue
        scene = scene_for(front)
        add_used(today, 1)
        try:
            data, ext = to_webp(render(scene))
        except urllib.error.HTTPError as e:
            failed += 1
            print(f"FAIL {f.name}: HTTP {e.code} {e.read().decode('utf-8', 'replace')[:160]}", file=sys.stderr)
            if e.code in (401, 403, 429):
                break  # bad key or rate limit: stop instead of hammering the API
            continue
        except Exception as e:
            failed += 1
            print(f"FAIL {f.name}: {e}", file=sys.stderr)
            continue
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{f.stem}.{ext}").write_bytes(data)
        front = set_field(front, "image", f"images/{f.stem}.{ext}")
        front = set_field(front, "image_alt", f"AI-generated illustration for: {field(front, 'title')}")
        f.write_text(f"---\n{front}\n---\n\n{body}")
        done += 1
        print(f"ok {f.name} -> images/{f.stem}.{ext} ({len(data)//1024} KB)")
    print(f"{done} image(s) created, {failed} failed")


if __name__ == "__main__":
    main()
