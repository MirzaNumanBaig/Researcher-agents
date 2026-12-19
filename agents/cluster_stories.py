"""Group the collected stories by EVENT, not by source, before anything is written (standard library only).

Stories of different briefs (one brief = one celebrity in one batch) that cover the same event (publish_gate.same_story, or the same page) are merged:
the earliest-named brief with the most stories of the event leads and gets every outlet of the event in a merged brief, so ONE article cites all
sources. Stories already covered by an article or a published post (briefs with an article, data/published.json) are dropped.
`plan(candidates, covered, names)` is pure: the caller (pending_briefs.py) reads and writes the files.
"""
import publish_gate as g


def keys(story_data, names, celebrity=""):
    urls = [story_data.get("url", "")] + [o.get("article_url", "") or o.get("url", "") for o in story_data.get("outlets", [])]
    return g.story(story_data.get("title", ""), names, celebrity, sources=urls)


def related(a, b):
    return bool(a["sources"] & b["sources"]) or bool(g.same_story(a, b))


def plan(candidates, covered, names):
    """candidates: [(brief_id, brief_dict)], covered: [story_key dicts of stories that already have an article or post].
    Returns {brief_id: merged brief dict, or None when every story of the brief belongs to an event another brief leads or that is already covered}."""
    nodes = []  # (brief_id, story_dict, key)
    for bid, brief in candidates:
        for s in brief.get("stories", []):
            k = keys(s, names, brief.get("celebrity", ""))
            if not any(related(k, c) for c in covered):
                nodes.append((bid, s, k))
    parent = list(range(len(nodes)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            if nodes[i][0] != nodes[j][0] and related(nodes[i][2], nodes[j][2]):
                parent[find(i)] = find(j)
    clusters = {}
    for i in range(len(nodes)):
        clusters.setdefault(find(i), []).append(i)
    out = {bid: [] for bid, _ in candidates}
    for members in clusters.values():
        count = {}
        for i in members:
            count[nodes[i][0]] = count.get(nodes[i][0], 0) + 1
        lead = sorted(count, key=lambda b: (-count[b], str(b)))[0]
        seen = {}
        for i in members:
            s = nodes[i][1]
            if s["url"] in seen:  # the same story listed under two people: its outlets are unioned
                have = {o.get("source") for o in seen[s["url"]]["outlets"]}
                seen[s["url"]]["outlets"] += [o for o in s.get("outlets", []) if o.get("source") not in have]
            else:
                seen[s["url"]] = {**s, "outlets": list(s.get("outlets", [])), **({"also_from": nodes[i][0]} if nodes[i][0] != lead else {})}
        out[lead] += list(seen.values())
    result = {}
    for bid, brief in candidates:
        result[bid] = {**brief, "stories": out[bid]} if out[bid] else None
    return result
