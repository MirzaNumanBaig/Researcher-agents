"""How many different outlets covered a story (standard library only). Used to decide what is worth an article and when a live post deserves an update."""


def story_outlets(story):
    return {o.get("source") for o in story.get("outlets", []) if o.get("source")}


def best(brief):
    """The largest number of different outlets that covered ONE story of the brief."""
    return max((len(story_outlets(s)) for s in brief.get("stories", [])), default=0)


def all_names(brief):
    return set().union(*(story_outlets(s) for s in brief.get("stories", [])), set())


def worth_writing(brief, cfg):
    """True when a story has `min_outlets` outlets (default 2), or an outlet from `single_source_ok` covered it."""
    ok = {n.lower() for n in cfg.get("single_source_ok", [])}
    return best(brief) >= cfg.get("min_outlets", 2) or any(n.lower() in ok for n in all_names(brief))
