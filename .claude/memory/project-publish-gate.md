---
name: project-publish-gate
description: 2026-12-19 pre-publish gate, published log, event clustering, duplicate cleanup (traffic fell to ~3 impressions/day)
type: project
---
Google impressions fell from ~1,400/day to 3 after Dec 13; repeated and thin auto-posts were the suspect. Owner asked for a gate, a published log and a one-time cleanup (branch + PR, no live changes until he approves the cleanup report).
**What exists:** `agents/publish_gate.py` (rules 0-7, only path to create a post), `data/published.json` (seed: `agents/seed_published.py`), `agents/cluster_stories.py` (one article per event, merged briefs in `briefs-merged/`), `agents/cleanup_duplicates.py` + `cleanup-duplicates.yml` (dry run default, `--apply`, `--only-high`), dry run `publish_wordpress.py --dry-run`. Details in AGENTS.md "Pre-publish gate".
**Why:** Write articles, Send approved articles and Publish keyword guides were all still enabled on Dec 19 (the Dec 15 disable did not hold); the three were disabled again until the PR is merged. Re-enable them after merge.
**How to apply:** never add another code path that POSTs to /wp/v2/posts; keep `data/published.json` committed after every post; single-source stories (config `single_source_ok`) are now rejected by gate rule 6 (2 independent sources needed); the cleanup report marks groups `high` (near-identical headlines or same source) or `check` (same subject, different angle) and thin posts are only listed.

**2026-12-20:** the three publish workflows were still disabled after the merge (no posts after Dec 19 07:37); re-enabled on the owner's word. Added follow-up updates (same topic within 24 h updates the live post; AGENTS.md "Follow-up updates").
