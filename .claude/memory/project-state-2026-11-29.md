---
name: project-state-2026-11-29
description: State on 2026-11-29 - audience countries, countries tabs, Zernio social sharing (Pinterest + Threads), Live posts tab, dashboard speed, footer links, what is still open
type: project
---

Everything below is on `main` (owner authorised pushing these to main).

- **Audience:** Australia, UK, Norway, Denmark, Canada (high CPM). `config.json` `countries` maps each tracked name to a country; dashboard country buttons filter people, stories and Live posts. `agents/countries.py` finds hot people per country (film in the window + 30-day Wikipedia views); `discover.py` / Find trending uses it. Indian/Tamil and other low-CPM people are in `blocked` (see feedback-blocked-markets). UK discovery often fails because Wikidata rate-limits; retry via the Find trending button.
- **Social sharing (Zernio):** `social_post.py`, workflows `social-share.yml` (self-restarting, one post per 12 min, 30 a day, Pinterest + Threads, enabled since 2026-11-28) and `social-analyst.yml` (best hours, learning until 20 posts per network). Secret `ZERNIO_API_KEY`; accounts "moduscarry" on Pinterest and Threads. GitHub's own cron fires only a few times a day, so never rely on it for timing. Dashboard: Social tab (Pinterest / Threads sub-tabs) and Setup switch.
- **Dashboard:** Live posts tab (cards / table), speed work (archive in `docs/archive.json`, 30-item pages, lazy images; page 2.6 MB).
- **Website:** footer (Elementor template 58) links Pinterest and Threads; "Lollywood/Bollywood" removed from footer, About page and its SEO text. Other footer icons (Instagram, YouTube, TikTok, Facebook, X) still link to `#`.
- **Open:** git history grows from hourly commits of `docs/archive.json` / `docs/index.html` (65 MB; squash or deploy Pages without committing); `test.yml` has no `permissions`; posts published by hand in WordPress reach social only after the hourly site sync; the ponytail skill could not be loaded in the cloud session.

**Why:** lets a new session continue without re-deriving this.
**How to apply:** read before touching social sharing, country logic, the dashboard or the site footer.
