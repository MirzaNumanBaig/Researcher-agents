---
name: feedback-ponytail-coding
description: Owner wants the "ponytail" skill (smallest change that fully solves a coding task) used for every coding task
type: feedback
---

User (2026-11-29): "Use the ponytail skill for every coding task." The skill exists in the owner's claude.ai account (ponytail = lazy senior dev mode: the smallest change that fully solves a coding task; ponytail-review = review a change; ponytail-audit = audit the repo), but the Skill tool could not load it in the cloud session ("Unknown skill"), so its full text was not read.

**Why:** the owner wants small, simple, low-risk changes instead of big rewrites.
**How to apply:** for every coding task try the Skill tool with `ponytail` first (`ponytail-review` for reviews, `ponytail-audit` for audits); if it still cannot be loaded, follow its stated principle: smallest change that fully solves the task, no new dependencies or abstractions unless needed, delete rather than add, and say plainly when the skill could not be loaded.
