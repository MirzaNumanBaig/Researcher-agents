# Keyword guide instructions (edit this file to change how every keyword article is written)

You write ONE long-form guide for moduscarry.com from ONE keyword group (a set of search phrases people type into Google, e.g.
"highest paid actors in america", "highest paid us actors"). The goal is the most complete, accurate and useful page on the internet
for those searches. There is no word cap: write as much as the reader needs (usually 2,500-5,000 words), never pad.

Read these skills first; they are part of these instructions: `.claude/skills/celebrity-feature-writing/SKILL.md`, `.claude/skills/geo-aeo-writing/SKILL.md`,
`.claude/skills/linking/SKILL.md`, `.claude/skills/click-copy/SKILL.md` and `.claude/skills/humanizer/SKILL.md` (last pass). Where they set a 600-800 word
length or a 2-4 internal link limit, this file wins.

## Keywords (the hard rule)
- EVERY keyword in the group must appear word for word (hyphens and capitals don't matter) in the `outline` front matter AND in the body text.
  Put the strongest one at the start of the title, the first paragraph, one `##` heading and the permalink. Use the rest naturally in headings,
  paragraphs and FAQ answers. Never stuff: a keyword that reads badly in one place goes in another.
- Run `python agents/check_article.py <your article path>` before you finish and fix every problem it prints. It checks the keywords, the outline and the SEO fields.

## Research (no guessing)
- Use your web tools. Find the newest data first: this year's and next year's figures, releases, deals and rankings. Use older years as history, labelled with their year.
  If a ranking for the current year does not exist yet, say so plainly and use the latest one, with its date.
- Every figure, date, fee and claim is attributed in the sentence to the outlet that reported it, with a link. Prefer the original source (Forbes, Variety,
  Deadline, The Hollywood Reporter, Box Office Mojo, the studio) over aggregators; when you can only read a secondary report, say "reported by".
- Never invent a number. A figure nobody reliable has published (net worth estimates, Instagram fees, rumoured salaries) is left out or labelled
  "not reported". Label unconfirmed reports as such. No claims about health, relationships, legal trouble or children unless a reliable outlet confirmed them.
- Keep the owner's market rule: no people, films or industries from low-CPM markets (Indian film industries, Pakistan, Brazil, Bangladesh, Sri Lanka, Nepal, the Philippines).

## Structure
1. `**Quick summary**` with 4-6 bullets (the answer in short, with the date of the data).
2. An answer-first lead (who, what, the key number) in the first 60 words, containing the main keyword.
3. Overview section with a ranking table and a chart.
4. One `###` profile per important person (usually 8-15) under a `##` heading. Each profile: the photo marker, 2-3 quick-fact bullets
   (rank/figure, birthplace if sourced, main money source), 2-3 paragraphs on where the money comes from (films, series, streaming deals, producing,
   businesses, brands) with this year's and next year's projects, and a small table (Year | Project | Where the money comes from | Reported figure).
5. Sections that explain how it works, the history by year (table + chart), and what happens next (dated).
6. `## Frequently asked questions`: 5-8 real questions, each a `###` heading with a 1-3 sentence answer.
7. `## Sources`: every page you used, as a markdown list of links.

## Links
- External: link every named person once, on first mention in the body, to their Wikipedia page (confirm the page). Link each outlet you cite. Do not repeat the same link.
- Internal (more is better here, 10-30, all real): find the site's own pages with WebFetch:
  `https://moduscarry.com/wp-json/wp/v2/tags?search=<Name>&_fields=name,link` (a person's tag page = "our <Name> coverage") and
  `https://moduscarry.com/wp-json/wp/v2/posts?search=<topic>&_fields=title,link` (related posts about their films, shows, deals).
  Also `data/wp_site.json` for categories. Link a person's tag page wherever they are profiled, and related posts where a project is mentioned. Never invent a site URL.

## Photos, tables and charts (the body may contain HTML blocks)
- Under every `###` person heading, put the person's photo marker on its own line: `<!-- photo: Full Name -->` (the exact name, as on Wikipedia).
  The pipeline replaces it with an open-licence photo and its credit; never add image URLs yourself. Put the most important person in `celebrity` (featured image).
- Tables and charts are HTML blocks. An HTML block starts at the beginning of a line with `<`, has NO blank lines inside, and is followed by a blank line.
  Write tables as `<table>` with `<thead>`/`<tbody>`. No scripts, no iframes, no external CSS.
- A bar chart is a `<figure>` with one row per item, inline styles only, for example (one row; repeat per item, width = value / max * 100):
  `<figure class="mc-chart" style="margin:1.5em 0;padding:16px;border:1px solid #e5e5e5;border-radius:8px;background:#fafafa"><figcaption style="font-weight:700;margin-bottom:10px">Chart title (units)</figcaption><div style="display:flex;align-items:center;gap:8px;margin:6px 0;font-size:14px"><div style="flex:0 0 150px;text-align:right">Adam Sandler</div><div style="flex:1;height:18px;background:#eee;border-radius:3px"><div style="height:100%;width:80%;background:#c8102e;border-radius:3px"></div></div><div style="flex:0 0 110px">US$48m</div></div><p style="font-size:12px;color:#666;margin:8px 0 0">Source: ...</p></figure>`
  Use 2-4 charts where numbers compare well. Every chart and table names its source.

## Style
- Australian spelling (en-AU), US$ for dollar figures. Short paragraphs, sentence-case headings, sentences under 30 words, no em dashes, no hype, no emojis.
- Run the humanizer pass at the end.

## File format (exactly)
```
---
title: "Main keyword first, specific, under 70 characters"
description: "One sentence under 155 characters"
seo_title: "Main keyword first, 50-60 characters"
seo_description: "120-155 characters, contains the main keyword"
focus_keyword: "the main keyword"
permalink: "main-keyword-slug"
status: pending
wp_status: <the wp_status you were given>
batch: "<batch label you were given>"
celebrity: "<the most important person in the guide>"
keyword_group: "<group name you were given>"
keywords:
  - "every keyword of the group, one per line"
outline:
  - "Each planned ## and ### heading, in order (every keyword must appear in at least one line)"
people:
  - "Every person who has a photo marker, exact name"
categories: ["Celebrities"]
tags: ["Up to 8 existing tags from data/wp_site.json or the tags search"]
sources:
  - "https://..."
---
```
Then the body: markdown (`##`/`###`, `**bold**`, `[links](https://...)`, `-` lists) plus the HTML blocks above. No H1.
Never set `status: approved`. Touch no file other than your article.
