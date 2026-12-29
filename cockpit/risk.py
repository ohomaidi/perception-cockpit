"""What a step asks for, and how careful to be with it.

Agents write steps as instructions ("Isolate DC01"), so the verb in the title says what kind of action it is. A title that isn't
recognised counts as a change, never as harmless. When the title only asks to find something out, but the text tells the reader
to change something, the step counts as that change. What the page says about each kind is in step_guides.json.

How careful to be follows from how critical an asset is and how busy it is (assets.py):

                                        busy, or can't tell    in use    quiet
    level 5                             stop                   stop      stop
    level 4                             stop                   check     check
    level 3                             check                  check     low
    level 2, or not rated               check                  low       low
    level can't be read, or no asset    check                  check     check

With several assets the highest one counts. Something that can't be read never lowers a warning, and a step that doesn't name its
asset is never low: which one it means is then a guess.
"""
import json
import re
from pathlib import Path

GUIDES = json.loads(Path(__file__).with_name("step_guides.json").read_text(encoding="utf-8"))
KINDS = GUIDES["kinds"]
ORDER = list(KINDS)                                               # what can break the most first
CHANGES = [k for k, g in KINDS.items() if "safe" not in g]
TITLES = {"stop": "Stop and check", "check": "Check first", "low": "Low risk", "none": "Changes nothing"}
LEVELS = ("none", "low", "check", "stop")


# ---------------------------------------------------------------- what an instruction is about
def _w(words):
    return re.compile(r"(?<![\w-])(?:" + words + r")(?![\w-])", re.I)


MACHINE = _w(r"devices?|machines?|hosts?|endpoints?|servers?|vms?|workstations?|laptops?|computers?|desktops?|instances?|controllers?")
ACCOUNT = _w(r"(?<!storage )(?<!automation )(?<!db )accounts?|users?|identit(?:y|ies)|principals?|admins?|administrators?|mailbox(?:es)?|app registrations?"
             r"|(?:oauth|enterprise|rogue|malicious|suspicious|compromised|unused|risky) app(?:lication)?s?")
SECRET = _w(r"passwords?|credentials?|keys?|secrets?|tokens?|sessions?|certificates?|certs?|krbtgt|mfa|cookies?|pins?|sign-?ins?|logins?"
            r"|re-?authentication|sign-?outs?")
RIGHTS = _w(r"roles?|permissions?|privileges?|rights?|consents?|grants?|access|assignments?|memberships?|entitlements?|delegations?")
THING = _w(r"files?|malware|payloads?|binar(?:y|ies)|e-?mails?|messages?|attachments?|artifacts?|executables?|process(?:es)?|scripts?")
RULE = _w(r"detections?|(?:analytics?|hunting|detection|alert|custom) (?:rules?|quer(?:y|ies))")
UPDATE = _w(r"(?:security |critical |missing )?(?:patch(?:es)?|updates?)|kb\d+|cve-[\d-]+|hotfix(?:es)?|firmware|versions?|fix(?:es)?|operating systems?|os|vulnerab\w+")
PAPER = _w(r"documentation|documents?|runbooks?|playbooks?|tickets?|records?|reports?|notes?|comments?|cases?|incidents?|alerts?|timelines?|summar(?:y|ies)|stakeholders?")
ADDRESS = _w(r"senders?|e-?mails?|domains?|address(?:es)?|urls?|links?|ips?|hash(?:es)?|files?|indicators?|websites?|sites?|apps?|applications?")
TENANT_WIDE = _w(r"legacy \w+|(?:\w+ )?authentication|macros?|protocols?|device[- ]code(?: flow)?|child process(?:es)?|(?:auto-?)?forwarding|(?:external )?sharing|(?:user )?consent|by default")
LEAST = _w(r"least[- ]privileged?|just[- ]in[- ]time|jit")
APP = _w(r"apps?|applications?|principals?|consents?")
MAIL = _w(r"inbox(?:es)?|forwarding")


def _isolate(verb, what, rest, who):
    if re.match(r"(?:any |the |no )?(?:evidence|information|data|references?|signs?|traces?|indicat\w+|details?)\b", what, re.I):
        return None                                               # logs that contain evidence
    if MACHINE.search(what):
        return "isolate"
    if verb == "segment" and not who(what):
        return "setting"                                          # the network itself
    return "remove" if THING.search(what) else "disable" if ACCOUNT.search(what) or who(what) == {"identity"} else "isolate"


def _disable(verb, what, rest, who):
    machine = MACHINE.search(what) or "machine" in who(what)
    if machine and not ACCOUNT.search(what):
        return "offline" if verb in ("suspend", "turn off", "switch off") else "isolate"
    return "disable" if ACCOUNT.search(what) or "identity" in who(what) else "setting"


def _reset(verb, what, rest, who):
    if SECRET.search(what):
        return "reset"
    if RIGHTS.search(what) or verb == "revoke":
        return "restrict"
    return "reset" if ACCOUNT.search(what) or "identity" in who(what) or verb in ("rotate", "sign out", "log out") else "setting"


def _remove(verb, what, rest, who):
    if re.search(r"\bfrom (?:the )?(?:\w+ )?(?:network|internet)\b", rest, re.I):
        return "isolate"
    if SECRET.search(what):
        return "reset"                                            # end the sessions, delete the leaked key
    if RIGHTS.search(what) or re.search(r"\bfrom\b.*\b(?:groups?|roles?|admins)\b", rest, re.I):
        return "restrict"
    return "offline" if MACHINE.search(what) or "machine" in who(what) else "remove"


def _repair(verb, what, rest, who):
    return "restart" if UPDATE.search(what) else "reset" if SECRET.search(what) else "restrict" if RIGHTS.search(what) else \
        "remove" if verb in ("clean", "clean up", "remediate") else "change"


def _update(verb, what, rest, who):
    if RULE.search(what):
        return "detection" if verb in ("deploy", "roll out", "install") else "setting"
    if verb == "update" and PAPER.search(what):
        return "tell"
    if LEAST.search(what):
        return "restrict"
    return "restart" if UPDATE.search(what) or verb == "upgrade" or verb == "update" and (MACHINE.search(what) or "machine" in who(what)) else "setting"


def _block(verb, what, rest, who):
    if ADDRESS.search(what):
        return "block"
    if TENANT_WIDE.search(rest):
        return "setting"
    return "disable" if SECRET.search(what) or ACCOUNT.search(what) or who(what) == {"identity"} else "block"


def _set(verb, what, rest, who):
    if re.search(r"\b(?:block-? ?list|indicators? list)\b", rest, re.I):
        return "block"
    if RULE.search(what):                                         # tuning or suppressing one can hide an attack, so only a new one is harmless
        return "detection" if verb in ("create", "add", "write", "build", "author", "develop", "enable", "activate", "implement", "establish", "introduce") else "setting"
    if LEAST.search(what) or verb in ("reduce", "minimize", "minimise") and RIGHTS.search(what):
        return "restrict"
    if verb in ("create", "add", "open", "write") and PAPER.search(what):
        return "tell"
    if re.search(r"password (?:change|reset)|re-?authentication|sign-?out", what, re.I):
        return "reset"
    return "restore" if verb in ("enable", "activate") and (ACCOUNT.search(what) or "identity" in who(what)) else "setting"


def _settle(verb, what, rest, who):
    return "tell" if PAPER.search(what) else "setting" if verb == "assign" else _repair(verb, what, rest, who)


# For words that say an action without its verb: "Network isolation of DC01", "Perform a password reset".
NOUNS = [(k, _w(rx)) for k, rx in (
    ("offline", r"shut-?down|re-?imag(?:e|ing)|rebuild(?:ing)?|deallocation|decommissioning"), ("isolate", r"isolat(?:ion|ing)|contain(?:ment|ing)|quarantin(?:e|ing)"),
    ("disable", r"(?:account|user|identity)s?\W+(?:\w+\W+){0,2}?(?:suspension|lock-?out|deactivation|disablement|disabling)"),
    ("reset", r"(?:password|credential|key|secret|token|session|certificate|krbtgt)s?\W+(?:\w+\W+){0,2}?(?:reset|resets|rotation|revocation|change|replacement)|(?:resetting|rotating|revoking) (?:\w+ )?\w+"),
    ("restrict", r"(?:role|permission|privilege|access|consent)s?\W+(?:\w+\W+){0,2}?(?:removal|revocation|restriction|reduction)"),
    ("restart", r"patching|reboot(?:ing)?|restart(?:ing)?|upgrad(?:e|ing)|patch(?:es)?|updates?"), ("restore", r"restoration|recovery|reactivation|restoring"),
    ("block", r"blocking"), ("remove", r"removal|eradication|clean-?up|remediation|deletion|removing|deleting"),
    ("setting", r"enforcement|hardening|enablement|rollout|implementation|onboarding|enabling|configuring"))]
FINDING = _w(r"investigations?|reviews?|hunt(?:s|ing)?|analysis|assessments?|audits?|monitoring|validation|verification|search(?:es)?|triage|quer(?:y|ies)|sweeps?|forensics?")


def _by_noun(text):
    return next((k for k, rx in NOUNS if rx.search(text)), None)


def _light(verb, what, rest, who):
    """Perform, start, plan: the noun after it says what is done."""
    if verb in ("start", "power on", "turn on", "boot") and (MACHINE.search(what) or "machine" in who(what)):
        return "restore"
    return _by_noun(what) or ("find" if FINDING.search(what) else "setting" if verb == "turn on" else None)


def _tell(verb, what, rest, who):
    """Ask, notify, coordinate: it changes something when that is what someone else is asked to do."""
    to = re.search(r"\bto\s+(.+)", rest, re.I)
    asked = _start(to.group(1), who) if to else None
    if asked in CHANGES:
        return asked
    return (_by_noun(what) if verb in ("coordinate", "request", "schedule", "plan", "arrange", "prioritize", "prioritise", "propose", "recommend", "agree") else None) or "tell"


def _ensure(verb, what, rest, who):
    """Make sure that it is isolated: that asks for it."""
    for kind, rx in (("isolate", r"isolated|contained"), ("disable", r"disabled|suspended|locked"), ("reset", r"reset|rotated|revoked|changed"), ("restart", r"patched|updated|restarted|upgraded"),
                     ("remove", r"removed|deleted|uninstalled|terminated"), ("restrict", r"restricted|limited"), ("block", r"blocked|denied"), ("restore", r"restored|re-?enabled|released"),
                     ("setting", r"enabled|enforced|configured|required|turned on|applied")):
        if _w(rx).search(rest):
            return kind
    return "change"


def _leave(verb, what, rest, who):
    return "restart" if _w(r"patched|updated|up[- ]to[- ]date").search(rest) else "leave"


_VERBS = [(re.compile(r"(?:" + rx + r")(?![\w-])", re.I), kind) for rx, kind in (
    (r"do not|don['’]?t|never|avoid|refrain from|no need to|hold off(?: on)?", "not"),
    (r"shut ?down|power(?:ing)? off|deallocate|re-?image|rebuild|wipe|decommission|retire", "offline"),
    (r"isolate|contain|quarantine|disconnect|segment|cut off", _isolate),
    (r"disable|suspend|deactivate|lock(?! down)(?: out)?|turn off|switch off", _disable),
    (r"reset|rotate|revoke|expire|invalidate|regenerate|re-?issue|renew|change|replace|force|sign out|log out", _reset),
    (r"restart|reboot|patch|fail ?over", "restart"),
    (r"update|upgrade|install|apply|deploy|roll out", _update),
    (r"restrict|limit|tighten|narrow|lock down|scope down|downgrade|right-?size|de-?escalate", "restrict"),
    (r"block(?:list)?|deny|ban|blacklist|sinkhole|filter", _block),
    (r"remove|delete|uninstall|terminate|kill|stop|evict|purge|eradicate|eliminate|unregister|detach|end", _remove),
    (r"clean(?: up)?|remediate|fix|mitigate|address|correct|patch up", _repair),
    (r"restore|re-?enable|release|reconnect|unblock|un-?isolate|reinstate|recover|bring back|return|re-?onboard", "restore"),
    (r"close|resolve|classify|label|tag|assign|link|merge", _settle),
    (r"roll back|revert|undo|approve", "change"),
    (r"enable|enforce|configure|require|set(?: up)?|switch on|implement|harden|adopt|activate|migrate|onboard|tune|adjust|extend|increase|expand|reduce|minimi[sz]e|use|move|convert|add|create|write|build|"
     r"author|develop|modify|encrypt|establish|introduce|integrate|register|grant|allow|open|separate|segregate|standardi[sz]e|automate|improve|strengthen|secure|protect|prevent|exclude|suppress|allowlist|whitelist", _set),
    (r"notify|inform|tell|escalate|contact|communicate|brief|alert|engage|coordinate|consult|advise|warn|report|document|record|log|note|share|submit|raise|request|ask|remind|educate|train|hand ?over|"
     r"schedule|plan|arrange|agree|discuss|propose|recommend|prioriti[sz]e|work with", _tell),
    (r"ensure|make sure(?: that)?|guarantee", _ensure),
    (r"(?:re-?|double[- ])?(?:confirm|verify|validate|check)", "confirm"),
    (r"analy[sz]e|assess|audit|capture|collect|compare|correlate|determine|discover|enumerate|estimate|evaluate|examine|explore|export|extract|find(?: out)?|gather|hunt|identify|inspect|interview|"
     r"inventory|investigate|list|look|map|measure|monitor|observe|obtain|profile|quantify|query|reconcile|reconstruct|re-?assess|re-?examine|research|retrieve|review|scope|search|sweep|trace|track|triage|understand|watch", "find"),
    (r"maintain|keep|preserve|retain|leave|hold|wait|defer|postpone|delay", _leave),
    (r"perform|conduct|carry out|run|complete|continue|start|begin|initiate|execute|launch|finish|finali[sz]e|undertake|proceed with|resume|power on|turn on|boot", _light))]
_REST = re.compile(_w(r"for|on|in|from|to|across|via|by|with|at|if|until|till|when|because|after|before|unless|while|during|through|against|where|that|which|who|as|so|since|without|due|using|pending").pattern + ".*", re.I | re.S)


def _start(text, who):
    """The kind of action an instruction starts with; None when it isn't an instruction, 'not' when it says not to."""
    for rx, kind in _VERBS:
        m = rx.match(text)
        if m:
            rest = text[m.end():].strip()
            return kind if isinstance(kind, str) else kind(re.sub(r"\s+", " ", m.group(0).lower()), _REST.sub("", rest).strip(), rest, who)
    return None


_JOINS = re.compile(r"(\s*[,;:!?]\s+|\.\s+|\s+[-–—/&]\s+|\s+(?:and|or|then|but)\s+|\n+)", re.I)
_FILL = re.compile(r"\A(?:(?:and|or|then|also|next|first|second|third|finally|lastly|now|please|instead|rather|immediately|urgently|promptly|quickly|temporarily|manually|proactively|safely|carefully|fully|consider|"
                   r"(?:begin|start|continue|plan|be sure|remember) to|to|(?:if|where|as|when|once) (?:needed|necessary|required|possible|confirmed|approved|ready|so|not|applicable|appropriate|feasible|warranted|"
                   r"unauthori[sz]ed|unapproved|malicious|compromised|soon as possible)|(?:step|priority|phase|action) \d+|\d+[.)]?)(?=[\s,:]|$)[,:]?\s*)+", re.I)
_CONDITION = re.compile(r"(?:if|when|once|where|after|before|until|unless|while|for|on|in|as|with|during|from|at|by|because|since|given|based)\b", re.I)
# after "and", these are things to look at, not instructions: "Verify isolation and patch status"
_THINGS = re.compile(r"(?:block|patch|reset|access|change|restart|update|release|limit|contact|log|report|alert|address|stop|start|lock|record|share|use|set|end|open|fix|filter|force|tag|link|label|grant)(?:ed|s)?\s+"
                     r"(?:[\w-]+\s+)?(?:status|state|levels?|lists?|history|logs?|results?|outcomes?|coverage|counts?|attempts?|events?|activity|names?|owners?|details?|requests?|records?|times?)\b", re.I)
# where the asset ends and the reason begins: "Isolate WKS-0417 to stop it from reaching DC01"
_WHY = r"because|since|before|after|which|that|who|while|until|till|so|if|when|as|due|following|unless|via|using|used|owned|during|pending|without|by"
_NARROW = _w(r"to|from|on|in|at|with|against|" + _WHY)
_WIDE = _w(r"to(?!\s+(?:the|all|an?|any|every|each|affected|these|those|both|our|your|\S*[\d@.]\S*)\b)|" + _WHY)
_CAREFUL_VERBS = re.compile(r"(?:enable|enforce|configure|implement|turn on)\b", re.I)


def _read(text, who, title):
    """The kinds of action a text asks for, and the words that say what to act on."""
    parts, join = [], ""
    for n, bit in enumerate(_JOINS.split((text or "").strip())):
        if n % 2:
            join += bit.strip().lower() or "."
        elif words := _FILL.sub("", bit.strip()):
            parts.append((join + "or" if re.match(r"or\s", bit.strip(), re.I) else join, words))
            join = ""
    kinds, about, going, off, strange = [], [], False, False, None
    for i, (join, part) in enumerate(parts):
        if off and join.endswith("or"):
            continue                                              # do not restart it or isolate it
        kind = None if i and _THINGS.match(part) else _start(part, who)
        if not title and kind == "setting" and not _CAREFUL_VERBS.match(part):
            kind = None                                           # "use", "add" and the like say too little inside a text
        off = kind == "not"
        if kind and (kind != "change" or title):
            kinds.append("leave" if off else kind)
        if kind in CHANGES or (going and not kind and join.strip(",") in ("", "and", "or", "&", "/")):
            stop = _NARROW if (kind or going) in ("offline", "isolate", "disable", "reset") else _WIDE
            words = stop.split(part, maxsplit=1)
            about.append(words[0])
            going = (kind or going) if len(words) == 1 else False
            continue
        going = False
        if not kind and title and i == 0 and not (len(parts) > 1 and (_CONDITION.match(part) or parts[1][0][:1] in (":", "-", "–", "—"))):
            strange = part
    if strange:
        kinds.append(_by_noun(strange) or "change")
        about.append(strange)
    return kinds, about


def read(title, detail="", who=lambda text: set()):
    """The kinds of action a step asks for, the one that can break the most first, and the words that name what to act on.
    who: which of machine, identity and other a piece of text names, as assets.group() sorts them."""
    if re.match(r"\s*deploy detection\b", title or "", re.I):     # written by the cockpit itself (briefing.py); the rest is the rule's name
        return ["detection"], ""
    kinds, about = _read(title, who, True)
    more, also = _read(detail, who, False)
    if not set(kinds) & {*CHANGES, "detection"}:
        kinds += [k for k in more if k in CHANGES]
    kinds = [k for k in kinds if k in CHANGES] or kinds or ["change"]
    return sorted(set(kinds), key=ORDER.index), " , ".join(about + also)


def asks(text):
    """Whether a text is itself something to find out, keep or pass on, so that it can stand as the question on the page."""
    return _start(_FILL.sub("", (text or "").strip()), lambda t: set()) in ("confirm", "find", "leave", "tell", "not")


def points(text):
    """The kind of asset the words of a step point to, for one that names none: machine, app or account. None when they don't say."""
    return "machine" if MACHINE.search(text) else "app" if APP.search(text) else "account" if any(rx.search(text) for rx in (ACCOUNT, SECRET, RIGHTS, MAIL)) else None


# ---------------------------------------------------------------- how careful to be
def careful(level, state):
    """How careful to be with one asset: the table at the top of this file."""
    if level == 5:
        return "stop"
    if level is None:
        return "check"
    row = {4: ("stop", "check", "check"), 3: ("check", "check", "low")}.get(level, ("check", "low", "low"))
    return row[{"in_use": 1, "quiet": 2}.get(state, 0)]


def guide(kinds, a=None):
    """What to say about a step. One that asks for several things is described by the one that fits the asset."""
    fits = [k for k in kinds if a and a["group"] in KINDS[k].get("fits", ())]
    return KINDS[(fits or kinds)[0]]


def crowd(a):
    """212 machines and 3 people."""
    u = a.get("use") or {}
    return " and ".join(f"{u[k]:,} {one if u[k] == 1 else many}" for k, one, many in (("machines", "machine", "machines"), ("people", "person", "people")) if u.get(k))


def _it(a):
    """An asset's name as it reads in a sentence: Dana Cole's account, where its card says Dana Cole."""
    return a.get("it") or a["label"]


def _facts(a, lead=""):
    """What is known about an asset, in one or two sentences. lead: words that end where its name belongs."""
    name, level, u = _it(a), a["level"], a.get("use") or {}
    if level is None:
        s = f"{lead}{name}. The cockpit can't read how critical it is" if lead else f"The cockpit can't read how critical {name} is"
    else:
        s = lead + name + (", which " if lead else " ") + (f"is level {level}" if level else "isn't rated")
    state, mine, n = u.get("state"), a["group"] == "identity", crowd(a)
    cut = " Defender says it is isolated already." if u.get("isolated") else ""
    if state in ("busy", "in_use"):
        return s + (" and " if level else ", but it is ") + ("busy" if state == "busy" else "in use") + (f": {f'it was used on {n}' if mine else f'{n} used it'} on its busiest day this week." if n else ".") + cut
    return s + "." + {"quiet": f" Nobody {'signed in with' if mine else 'used'} it in the last 24 hours.", "unknown": f" The cockpit can't tell how busy it is: {u.get('why')}."}.get(state, "") + cut


def warn(kinds, on, mentioned=(), nearby=False, lost=()):
    """How careful to be with a step: {level, worst, title, text, at}.

    on: the assets it acts on, each with level, group, label, use and named (False: a guess from its incident). Without use it is
    not measured yet: the level is 'wait' when that can still change the answer, and worst is what counts until then.
    mentioned: others its text names. nearby: the incident has assets, but none that fits. lost: the actions no asset is known for.
    at: the asset that decides."""
    g = guide(kinds)
    say = lambda level, text, at=None: {"level": level, "worst": level, "title": TITLES[level], "text": text, "at": at}
    if "safe" in g:
        return say("none" if "head" in g else "low", g["safe"])
    unnamed = "This step doesn't name an asset the cockpit knows"
    if not on:
        tried = nearby and any(KINDS[k].get("fits") for k in kinds)
        return say("check", g.get("unknown") or unnamed + (", and none in the incident fits" if tried else "") + ". Find out which ones it changes before you start.")
    rank = lambda a, unread: LEVELS.index(careful(a["level"], (a.get("use") or {}).get("state", unread)))
    at = max(on, key=lambda a: (rank(a, "unknown"), a["level"] or 0, sum((a.get("use") or {}).get(k) or 0 for k in ("machines", "people"))))
    near = [a for a in mentioned if rank(a, "unknown") == 3]                # not what the step acts on, so it only asks for a second look
    least = 2 if near or lost or not all(a["named"] for a in on) else 0
    worst, best = max(rank(at, "unknown"), least), max(least, *(rank(a, "quiet") for a in on))
    many, state = len(on) > 1, (at.get("use") or {}).get("state")
    if at["named"]:
        lead = f"This step is about {len(on)} assets. The one to watch is " if many else ""
    elif any(a["named"] for a in on):
        lead = "This step doesn't name every asset it is about. The one to watch is probably "
    else:
        lead = unnamed + ". " + (f"It could be about any of {len(on)} in the incident. The most critical is " if many else "It is probably about ")
    text = _facts(at, lead)
    if worst != best:
        return {**say(LEVELS[worst], text, at), "level": "wait", "title": f"Checking how busy {_it(at)} is"}
    if worst == 3 or worst == 2 and state != "unknown":
        text += " " + guide(kinds, at)["effect"]
    elif worst == 2:
        text += f" Find out {'where it is used' if at['group'] == 'identity' else 'who uses it'} before you start."
    for k in lost[:1]:
        text += f" The cockpit can't tell which {KINDS[k]['noun'][4:] or 'asset'} this step means. Find that out first."
    if near:
        text += f" The text also mentions {_it(near[0])}, which is level {near[0]['level']}. Make sure you change the right one."
    elif not at["named"]:
        text += " Make sure you have the right one."
    return say(LEVELS[worst], text, at)
