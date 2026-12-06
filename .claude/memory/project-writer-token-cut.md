---
name: project-writer-token-cut
description: 2026-12-06 writer cost cut: one-message prompt, hidden project instructions, Sonnet pinned, 12 turns; before/after numbers
type: project
---

Dashboard "cached tokens" = prompt-cache re-reads: each writer turn re-sends the whole context. Before: 1,500 runs/30 days, 7.6 turns, ~151k cache read, ~25k cache write, ~$0.20 per article (output ~2.7k). Model was never set (cost matched Sonnet class).
Change (branch `claude/researcher-agents-cache-memory-ei75ra`, not yet merged): `agents/build_writer_prompt.py` puts article.md, 4 skills, category/tag names, profile, brief, links and sources into ONE prompt (`WRITER_PROMPT`); `write-articles.yml` hides CLAUDE.md/AGENTS.md/.claude from the Claude writers (restored after), `--model sonnet --max-turns 12`, tools Read/Write/Edit only (no web tools). Test article: 2 turns, 59k cache read, $0.17 (thin one-source brief), same format.
**Why:** owner's weekly Claude limit hit fast (~20% in 2 days); wants the same article volume, so cut context and turns, not articles.
**How to apply:** compare the Usage tab a day after merging; if quality drops on thin stories, re-add WebSearch/WebFetch. Owner must approve the merge to main.

**Update 2026-12-06 (branch, not yet on main):** full run of 18 briefs on main: 2.1 turns, 49k cache read, $0.12/article (was 6.9 turns, 138k, ~$0.20). Branch adds: web tools only when `fetch_sources` says exactly 1 readable source (16 turns, WebSearch/WebFetch, max 3 calls), a FINAL CHECKLIST at the end of the prompt (focus keyword in title/description/first paragraph, 600-800 words, internal links), and `link_candidates.earlier_posts` (the person's own earlier live posts from `articles/*-<slug>.md`). Test: checker clean, earlier posts linked; web path used 4 turns/155k read and found no extra source on that one thin story. Planned, not built: update a live post when a later run adds outlets (max 1 update per story, only <24h old and 2+ new outlets); skip single-source stories for one cycle.
