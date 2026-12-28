"""Where an incident's alerts come from, and which of those sources agents may be started on.

Perception's agents only work with sources that use Defender's unified permissions (Defender > Settings > Microsoft Defender >
Permissions and roles). Anywhere else a run ends with 403 and is still paid for. The Defender products use them; Microsoft
Sentinel only once its workspace is activated there, so it is off until the customer switches it on in the schedule.
"""
SOURCES = [("endpoint", "Endpoints", {"microsoftdefenderforendpoint"}),
           ("email", "Email & collaboration", {"microsoftdefenderforoffice365"}),
           ("identity", "Identities", {"microsoftdefenderforidentity", "azureadidentityprotection"}),
           ("cloudapps", "Cloud apps", {"microsoftdefenderforcloudapps"}),
           ("cloud", "Cloud & AI workloads", {"microsoftdefenderforcloud", "microsoftsecurityforai"}),
           ("sentinel", "Microsoft Sentinel", {"microsoftsentinel"})]
KEYS = [k for k, _, _ in SOURCES]
DEFAULT = [k for k in KEYS if k != "sentinel"]
NEVER = {"datalossprevention": "Data loss prevention", "microsoftappgovernance": "App governance"}      # permissions of their own, outside the unified ones


def clean(keys):
    """A saved choice, or the usual one when there is none yet (also a cockpit from before this choice existed)."""
    return list(DEFAULT) if keys is None else [k for k in KEYS if k in keys]


def blocked(alerts, on):
    """Names of the sources that keep agents off this incident, or [] when they can work on it: reading one alert is enough.
    Defender's own cross-product detections, and sources not known here, count as readable."""
    on, out = clean(on), []
    for a in alerts or []:
        s = str(a.get("serviceSource") or "").lower()
        hit = next(((k, name) for k, name, ids in SOURCES if s in ids), None)
        if hit and hit[0] not in on:
            out.append(hit[1])
        elif s in NEVER:
            out.append(NEVER[s])
        else:
            return []
    return sorted(set(out))


def keys(alerts):
    """The sources of these alerts; 'other' for Defender's own detections and ones not known here."""
    ids = {str(a.get("serviceSource") or "").lower() for a in alerts or []} or {""}
    return {next((k for k, _, names in SOURCES if s in names), "other") for s in ids}
