"""Set up every Perception agent during onboarding, the way the Defender portal does.

Perception's agents live in the Security Copilot agents API (api.securitycopilot.microsoft.com, regional cell):
  GET  /agentdefinitions?scope=User&source=PackageService&product=Defender   every agent, with its blueprint app ID
  GET  /agents?scope=Workspace                                                 agents already set up in the tenant
  POST /agents?scope=Workspace                                                 set one up: creates it and its Entra agent identity
Calls need a delegated token with Medeina.Access (Security Copilot API) and the x-ms-scp-use-cell header.
"""
import json
import re
import urllib.error
import urllib.request

API = "https://api.securitycopilot.microsoft.com"
NAMES = {"TriageAgent": "Triage Agent", "ThreatIntelligenceAgent": "Threat Intelligence Agent", "ReconAgent": "Recon Agent",
         "PosturePrioritizationAgent": "Posture Prioritization Agent", "MainAgent": "Main Agent",
         "DetectionAuthoringAgent": "Detection Authoring Agent", "InvestigationAgent": "Attack Investigation Agent",
         "WebAppRedAgent": "Web App Pen Test Agent", "RiskReductionAgent": "Risk Reduction Agent",
         "IdentityRiskReductionAgent": "Identity Risk Reduction Agent", "DefenderActionAgent": "Web App Risk Reduction Agent"}


def _name(definition):
    short = definition.split(".")[-1]
    return NAMES.get(short) or re.sub(r"(?<!^)(?=[A-Z])", " ", short)


def _call(token, method, path, body=None):
    req = urllib.request.Request(API + path, json.dumps(body).encode() if body is not None else None, method=method,
                                 headers={"Authorization": "Bearer " + token, "Accept": "application/json",
                                          "Content-Type": "application/json", "x-ms-scp-use-cell": "true"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path.split('?')[0]}: HTTP {e.code} {e.read().decode()[:200]}")


def status(token):
    """[{definition, name, set_up, enabled, preview}] for every Perception agent."""
    defs = _call(token, "GET", "/agentdefinitions?scope=User&source=PackageService&product=Defender")
    have = {a["agentDefinitionName"]: a for a in _call(token, "GET", "/agents?scope=Workspace&expand=false&pageSize=100").get("values", [])}
    out = []
    for d in defs:
        a = have.get(d["name"])
        out.append({"definition": d["name"], "name": _name(d["name"]), "set_up": bool(a), "enabled": bool(a and a.get("enabled")),
                    "identity": ((a or {}).get("identity") or {}).get("agenticUserObjectId"), "preview": d.get("previewState"), "blueprint": d.get("agentApplicationId")})
    return out


def setup_missing(token):
    """Create every agent that isn't set up yet. Returns [{name, ok, detail}]."""
    done = []
    for a in status(token):
        if a["set_up"] or not a["blueprint"]:
            continue
        try:
            r = _call(token, "POST", "/agents?scope=Workspace", {
                "agentDefinitionName": a["definition"], "displayName": a["name"],
                "identity": {"type": "Agent", "agentApplicationId": a["blueprint"]}, "enabled": True})
            done.append({"name": a["name"], "ok": True, "detail": "set up with its own Entra identity"
                         + (" (" + (r.get("identity") or {}).get("agenticUserObjectId", "")[:8] + "…)" if r.get("identity") else "")})
        except Exception as e:
            done.append({"name": a["name"], "ok": False, "detail": str(e)[:200]})
    return done
