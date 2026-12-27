"""Threat intelligence lookup for actor, tool and CVE runs, through Microsoft Graph (app-only, ThreatIntelligence.Read.All).

Perception's 'Protect against a threat' and 'Extract threat intelligence' take a threat intelligence article.
Graph's article ID plus its exact title works: the Threat Intelligence agent finds the matching report in its
own catalogue by title (verified: Graph article 63dfca85 resolved to Threat Analytics report 274c8784).

Included with Defender XDR and Sentinel; no separate license.
"""
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from . import auth

GRAPH = "https://graph.microsoft.com/v1.0/security/threatIntelligence"
SEEN_KEY = "ti_articles_seen"


class TIUnavailable(RuntimeError):
    pass


def _get(path):
    req = urllib.request.Request(GRAPH + path, headers={"Authorization": "Bearer " + auth.graph_token.get()})
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:200]
        if e.code in (401, 403):
            raise TIUnavailable("Threat intelligence not available: approve ThreatIntelligence.Read.All for the "
                                "cockpit's app. The tenant also needs Defender XDR or Sentinel. " + body)
        if e.code == 404:
            return None
        raise RuntimeError(f"Graph threat intelligence {e.code}: {body}")


def search_articles(query, top=15):
    q = urllib.parse.quote(f'"{query}"')
    d = _get(f"/articles?$search={q}&$top={top}&$select=id,title,createdDateTime") or {}
    return sorted(d.get("value", []), key=lambda a: a.get("createdDateTime") or "", reverse=True)


def newest_articles(top=50):
    """The newest articles, whatever they are about. A search ranks by relevance and leaves some of the newest out."""
    d = _get(f"/articles?$orderby=createdDateTime%20desc&$top={top}&$select=id,title,createdDateTime") or {}
    return sorted(d.get("value", []), key=lambda a: a.get("createdDateTime") or "", reverse=True)


def newest_article(store, who=""):
    seen = _seen(store, who)
    art = next((a for a in newest_articles() if a["id"] not in seen), None)
    return (art, None) if art else (None, "no new threat intelligence article since the last run")


def profile(name):
    """The actor or tool profile for a name or alias: {'id','title','kind','aliases'} or None."""
    q = urllib.parse.quote(f'"{name}"')
    d = _get(f"/intelProfiles?$search={q}&$select=id,title,kind,aliases") or {}
    low = name.lower()
    for p in d.get("value", []):
        if p.get("title", "").lower() == low or low in [a.lower() for a in (p.get("aliases") or [])]:
            return p
    return None


def _keys(who):
    """Where a playbook's used articles are kept: each has its own list, and a dry run its own as well, so neither takes
    an article away from the other. The first key is the shared list of versions up to 1.0.0."""
    from .schedule import _dry
    own = f"{SEEN_KEY}:{who}" if who else SEEN_KEY
    return [SEEN_KEY, own] + ([own + ":dry"] if _dry() else [])


def _seen(store, who=""):
    return {s for k in _keys(who) for s in (store.meta(k) or "").split("\n") if s}


def mark_seen(store, article_id, who=""):
    key = _keys(who)[-1]
    seen = [s for s in (store.meta(key) or "").split("\n") if s][-500:]
    if article_id not in seen:
        store.meta(key, "\n".join(seen + [article_id]))


def newest_for(store, name, who=""):
    """Newest article about an actor or tool that this cockpit has not run yet.
    Prefers articles whose title names the actor (or an alias); falls back to the newest mention."""
    names = {name.lower()}
    p = profile(name)
    if p:
        names |= {a.lower() for a in (p.get("aliases") or [])}
    arts = search_articles(name)
    seen = _seen(store, who)
    fresh = [a for a in arts if a["id"] not in seen]
    titled = [a for a in fresh if any(n in a["title"].lower() for n in names)]
    pick = (titled or [None])[0]            # only articles about this actor or tool, not reports that merely mention it
    if not pick:
        return None, f"no new threat intelligence article about {name} since the last run"
    return pick, None


CVE_RE = re.compile(r"CVE-\d{4}-\d{4,}", re.I)


def newest_exploited_cve_article(store, who=""):
    """Newest unseen write-up about an exploited vulnerability: Graph marks its CVE as exploited, or its title says so."""
    seen = _seen(store, who)
    arts = newest_articles() + [a for q in ("actively exploited", "vulnerability", "Vulnerability Profile") for a in search_articles(q)]
    uniq, ids = [], set()
    for a in sorted(arts, key=lambda a: a.get("createdDateTime") or "", reverse=True):
        if a["id"] not in ids and a["id"] not in seen and re.search(r"vulnerab|CVE-|exploit", a["title"], re.I):
            ids.add(a["id"])
            uniq.append(a)
    for a in uniq:
        cves = CVE_RE.findall(a["title"])
        if not cves and re.search(r"exploit", a["title"], re.I) and re.search(r"vulnerab|zero.?day|flaw", a["title"], re.I):
            return a, None
        for c in cves:
            v = _get(f"/vulnerabilities/{c.upper()}?$select=id,activeExploitsObserved,priorityScore") or {}
            if v.get("activeExploitsObserved"):
                return a, None
    return None, "no new actively exploited vulnerability write-up since the last run"


def article_input(article):
    return [{"key": "article", "type": "defenderThreatIntelligenceId", "values": [article["id"]],
             "displayName": article["title"][:200]}]


def check():
    """For the setup wizard: is threat intelligence reachable?"""
    a = search_articles("Sandstorm", top=1)
    return f"threat intelligence reachable ({'articles found' if a else 'no articles'})"
