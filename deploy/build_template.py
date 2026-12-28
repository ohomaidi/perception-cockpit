"""Generates deploy/azuredeploy.json, the template behind the Deploy to Azure button.

Same shape as the proven Mizan deployment, trimmed to what the cockpit needs:
  Container Apps (single replica, single revision) in a VNet-integrated environment
  SQLite on fast local disk, snapshotted every 5 minutes to an NFS share (private endpoint only)
  Key Vault (RBAC, private endpoint) holding the app secret and the Perception sign-in
  User-assigned managed identity with Key Vault Secrets Officer on that vault only
  Built-in authentication (Entra ID, this tenant only) in front of every page and API
Run:  python3 deploy/build_template.py
"""
import json
from pathlib import Path

P = lambda name: f"[parameters('{name}')]"
V = lambda name: f"[variables('{name}')]"

LOWER, UPPER, DIGITS = "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "0123456789"
ANY = LOWER + UPPER + DIGITS
# Every name people can choose: parameter, what the form says, longest, shortest, characters Azure allows, what goes in front
# when it has to start with a letter, and the automatic name. The rules are Azure's own (resource-name-rules in its docs).
NAMES = {
    "app": ("containerAppName", "Container app. It becomes the first part of the cockpit's address. Lowercase letters, digits and single hyphens, up to 32.",
            32, 2, LOWER + DIGITS + "-", "app-", "concat(take(variables('prefix'), 20), '-app-', variables('sfx'))"),
    "env": ("environmentName", "Container Apps environment. Letters, digits and hyphens, up to 32.",
            32, 2, ANY + "-", "env-", "concat(take(variables('prefix'), 20), '-env-', variables('sfx'))"),
    "kv": ("keyVaultName", "Key Vault. Letters, digits and single hyphens, up to 24. No other vault in the world may have this name, and a deleted vault keeps its name for 30 days.",
           24, 3, ANY + "-", "kv-", "concat(take(replace(variables('prefix'), '-', ''), 16), 'kv', variables('sfx'))"),
    "st": ("storageAccountName", "Storage account. Only lowercase letters and digits, 3 to 24. No other storage account in the world may have this name.",
           24, 3, LOWER + DIGITS, "", "concat(take(replace(variables('prefix'), '-', ''), 16), 'st', variables('sfx'))"),
    "uami": ("identityName", "Managed identity. Letters, digits, hyphens and underscores, up to 64.",
             64, 3, ANY + "-_", "", "concat(variables('prefix'), '-id-', variables('sfx'))"),
    "law": ("logsName", "Log Analytics workspace. Letters, digits and hyphens, 4 to 63.",
            63, 4, ANY + "-", "", "concat(variables('prefix'), '-logs-', variables('sfx'))"),
    "vnet": ("networkName", "Virtual network. Letters, digits, hyphens, underscores and periods, up to 64.",
             64, 2, ANY + "-_.", "", "concat(variables('prefix'), '-vnet-', variables('sfx'))"),
    "peFile": ("storageEndpointName", "Private endpoint of the storage account. Letters, digits, hyphens, underscores and periods, up to 64.",
               64, 2, ANY + "-_.", "", "concat(variables('prefix'), '-pe-file-', variables('sfx'))"),
    "peKv": ("keyVaultEndpointName", "Private endpoint of the Key Vault. Letters, digits, hyphens, underscores and periods, up to 64.",
             64, 2, ANY + "-_.", "", "concat(variables('prefix'), '-pe-kv-', variables('sfx'))"),
}


def kept(text, allowed):
    """Only the characters Azure allows, in their order."""
    ch = f"substring({text}, lambdaVariables('i'), 1)"
    return f"join(map(filter(range(0, length({text})), lambda('i', contains('{allowed}', {ch}))), lambda('i', {ch})), '')"


def refused(name, shortest):
    """Too short after cleaning, or one of the words Azure reserves for itself."""
    return f"or(less(length({name}), {shortest}), contains(toLower({name}), 'microsoft'), contains(toLower({name}), 'windows'), startsWith(toLower({name}), 'login'))"


def safe(key, source, allowed, longest, letter_first):
    """Variables that turn whatever was typed into a name Azure accepts; the last one, <key>Safe, is the result.
    Capitals become small where they must, spaces and other separators become hyphens, everything else that is not allowed goes."""
    v, out = lambda n: f"variables('{key}{n}')", {}
    text = source if set(UPPER) & set(allowed) else f"toLower({source})"
    for c in " _./":                                                    # separators people use in names
        if c not in allowed:
            text = f"replace({text}, '{c}', '{'-' if '-' in allowed else ''}')"
    out["Typed"] = text
    text = kept(v("Typed"), allowed)
    for _ in range(4 if "-" in allowed else 0):                         # up to 16 hyphens in a row become one
        text = f"replace({text}, '--', '-')"
    out["Kept"] = text
    # a name starts and ends with a letter or digit: cut before the first one and after the last one (the added 0 is found when there is none)
    at = lambda s: f"filter(range(0, length({s})), lambda('i', contains('{ANY}', substring({s}, lambdaVariables('i'), 1))))"
    tail = lambda n: "take(" + v(n) + ", last(" + at("concat('0', " + v(n) + ")") + "))"
    out["Start"] = "skip(" + tail("Kept") + ", first(" + at("concat(" + v("Kept") + ", '0')") + "))"
    lead = f"if(or(empty({v('Start')}), contains('{LOWER}', toLower(take(concat({v('Start')}, '0'), 1)))), {v('Start')}, concat('{letter_first}', {v('Start')}))"
    out["Cut"] = f"take({lead if letter_first else v('Start')}, {longest})"
    out["Safe"] = tail("Cut")
    return {key + n: f"[{t}]" for n, t in out.items()}

params = {
    "location": {"type": "string", "defaultValue": "[resourceGroup().location]",
                 "metadata": {"description": "Region. UAE North keeps data in the UAE."}},
    "namePrefix": {"type": "string", "defaultValue": "pcockpit", "maxLength": 20,
                   "metadata": {"description": "Start of every resource name, for example contoso-soc. Letters, digits and hyphens. Capitals become small, and other characters are left out."}},
    "containerImage": {"type": "string", "defaultValue": "ghcr.io/ohomaidi/perception-cockpit:latest"},
    "internalOnly": {"type": "bool", "defaultValue": False,
                     "metadata": {"description": "Leave false unless your network team is ready: true makes the address open for nobody until they add network peering and private DNS (see deploy/README.md). Cannot be changed later."}},
    "signIn": {"type": "string", "defaultValue": "entra", "allowedValues": ["entra", "cloudflareAccess"],
               "metadata": {"description": "entra = Microsoft Entra sign-in for this tenant (customers). cloudflareAccess = behind Cloudflare Access (test deployments shared with people outside the tenant)."}},
    "cloudflareTeam": {"type": "string", "defaultValue": "", "metadata": {"description": "cloudflareAccess only: the Access team name (<team>.cloudflareaccess.com)."}},
    "cloudflareAud": {"type": "string", "defaultValue": "", "metadata": {"description": "cloudflareAccess only: the Access application's AUD tag."}},
    "vnetAddressPrefix": {"type": "string", "defaultValue": "10.61.0.0/16"},
    "acaSubnetPrefix": {"type": "string", "defaultValue": "10.61.0.0/23"},
    "peSubnetPrefix": {"type": "string", "defaultValue": "10.61.2.0/28"},
    **{p: {"type": "string", "defaultValue": "", "maxLength": longest, "metadata": {"description": "Leave empty for an automatic name. " + says}}
       for p, says, longest, *_ in NAMES.values()},
    "managedGroupName": {"type": "string", "defaultValue": "", "maxLength": 90, "metadata": {"description":
        "Leave empty for an automatic name (ME_...). The second resource group, which Azure creates for the environment's own network parts. It must not exist yet."}},
    "appRegistrationName": {"type": "string", "defaultValue": "", "maxLength": 120, "metadata": {"description":
        "Leave empty for Perception Cockpit (<container app>). The name of the app registration that the cockpit creates in Entra on first run."}},
}

variables = {
    "sfx": "[substring(uniqueString(resourceGroup().id), 0, 6)]",
    **safe("prefix", "parameters('namePrefix')", LOWER + DIGITS + "-", 20, "p"),
    "prefix": f"[if({refused(V('prefixSafe')[1:-1], 1)}, 'pcockpit', variables('prefixSafe'))]",
    # a chosen name that Azure would refuse even after cleaning falls back to the automatic one
    **{k: t for key, (p, _, longest, shortest, allowed, first, auto) in NAMES.items() for k, t in {
        **safe(key, f"parameters('{p}')", allowed, longest, first),
        key + ("Chosen" if key == "peKv" else "Name"): f"[if({refused(V(key + 'Safe')[1:-1], shortest)}, {auto}, variables('{key}Safe'))]"}.items()},
    # the two private endpoints are the same kind of resource, so they cannot share a name
    "peKvName": "[if(equals(toLower(variables('peKvChosen')), toLower(variables('peFileName'))), concat(take(variables('peKvChosen'), 61), '-kv'), variables('peKvChosen'))]",
    "groupTyped": "[" + kept("replace(parameters('managedGroupName'), ' ', '-')", ANY + "-_.()") + "]",
    # up to the last character that is not a period
    "groupSafe": "[take(variables('groupTyped'), last(filter(range(0, add(length(variables('groupTyped')), 1)), lambda('i', or(equals(lambdaVariables('i'), 0), not(equals(substring(concat('.', variables('groupTyped')), lambdaVariables('i'), 1), '.')))))))]",
    "groupName": "[if(equals(toLower(variables('groupSafe')), toLower(resourceGroup().name)), concat(take(variables('groupSafe'), 84), '-infra'), variables('groupSafe'))]",
    "shareName": "cockpit",
    "kvSecretsOfficer": "b86a8fe4-44ce-4948-aee5-eccb2c155cd7",
    "containerAppsContributor": "358470bc-b998-42bd-ab17-a7e34c199c0f",
    "fileZone": "[concat('privatelink.file.', environment().suffixes.storage)]",
    "cfRanges": ["173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18", "108.162.192.0/18",
                 "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
                 "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22"],
    "cfRules": {"copy": [{"name": "cfRules", "count": 15, "input": {
        "name": "[concat('cloudflare-', copyIndex('cfRules'))]", "action": "Allow",
        "ipAddressRange": "[variables('cfRanges')[copyIndex('cfRules')]]"}}]},
    "kvZone": "privatelink.vaultcore.azure.net",
}

rid = lambda t, *n: f"[resourceId('{t}', {', '.join(n)})]"
UAMI = rid("Microsoft.ManagedIdentity/userAssignedIdentities", "variables('uamiName')")
KV = rid("Microsoft.KeyVault/vaults", "variables('kvName')")
ST = rid("Microsoft.Storage/storageAccounts", "variables('stName')")
VNET = rid("Microsoft.Network/virtualNetworks", "variables('vnetName')")
ENV = rid("Microsoft.App/managedEnvironments", "variables('envName')")
APP = rid("Microsoft.App/containerApps", "variables('appName')")
LAW = rid("Microsoft.OperationalInsights/workspaces", "variables('lawName')")
SUBNET = lambda n: f"[concat({VNET[1:-1]}, '/subnets/{n}')]"


def private_endpoint(kind, target, group, zone_var):
    pe = V({"file": "peFileName", "kv": "peKvName"}[kind])
    zone_id = f"[resourceId('Microsoft.Network/privateDnsZones', variables('{zone_var}'))]"
    return [
        {"type": "Microsoft.Network/privateDnsZones", "apiVersion": "2024-06-01", "name": V(zone_var), "location": "global"},
        {"type": "Microsoft.Network/privateDnsZones/virtualNetworkLinks", "apiVersion": "2024-06-01",
         "name": f"[concat(variables('{zone_var}'), '/', variables('vnetName'))]", "location": "global",
         "dependsOn": [zone_id, VNET],
         "properties": {"registrationEnabled": False, "virtualNetwork": {"id": VNET}}},
        {"type": "Microsoft.Network/privateEndpoints", "apiVersion": "2024-01-01", "name": pe, "location": P("location"),
         "dependsOn": [VNET, target],
         "properties": {"subnet": {"id": SUBNET("pe")}, "customNetworkInterfaceName": f"[concat({pe[1:-1]}, '-nic')]",
                        "privateLinkServiceConnections": [{"name": kind, "properties": {"privateLinkServiceId": target, "groupIds": [group]}}]}},
        {"type": "Microsoft.Network/privateEndpoints/privateDnsZoneGroups", "apiVersion": "2024-01-01",
         "name": f"[concat({pe[1:-1]}, '/default')]",
         "dependsOn": [f"[resourceId('Microsoft.Network/privateEndpoints', {pe[1:-1]})]", zone_id],
         "properties": {"privateDnsZoneConfigs": [{"name": kind, "properties": {"privateDnsZoneId": zone_id}}]}},
    ]


resources = [
    {"type": "Microsoft.OperationalInsights/workspaces", "apiVersion": "2023-09-01", "name": V("lawName"), "location": P("location"),
     "properties": {"sku": {"name": "PerGB2018"}, "retentionInDays": 30}},
    {"type": "Microsoft.Network/virtualNetworks", "apiVersion": "2024-01-01", "name": V("vnetName"), "location": P("location"),
     "properties": {"addressSpace": {"addressPrefixes": [P("vnetAddressPrefix")]}, "subnets": [
         {"name": "aca", "properties": {"addressPrefix": P("acaSubnetPrefix"),
                                        "delegations": [{"name": "aca", "properties": {"serviceName": "Microsoft.App/environments"}}]}},
         {"name": "pe", "properties": {"addressPrefix": P("peSubnetPrefix"), "privateEndpointNetworkPolicies": "Disabled"}}]}},
    {"type": "Microsoft.ManagedIdentity/userAssignedIdentities", "apiVersion": "2023-01-31", "name": V("uamiName"), "location": P("location")},
    # ---- storage: NFS share for SQLite snapshots + profile (private endpoint only)
    {"type": "Microsoft.Storage/storageAccounts", "apiVersion": "2024-01-01", "name": V("stName"), "location": P("location"),
     "kind": "FileStorage", "sku": {"name": "Premium_LRS"},
     "properties": {"allowSharedKeyAccess": False, "allowBlobPublicAccess": False, "minimumTlsVersion": "TLS1_2",
                    "supportsHttpsTrafficOnly": False, "publicNetworkAccess": "Disabled",
                    "networkAcls": {"bypass": "AzureServices", "defaultAction": "Deny"}}},
    {"type": "Microsoft.Storage/storageAccounts/fileServices/shares", "apiVersion": "2024-01-01",
     "name": "[concat(variables('stName'), '/default/', variables('shareName'))]", "dependsOn": [ST],
     "properties": {"shareQuota": 100, "enabledProtocols": "NFS", "rootSquash": "NoRootSquash"}},
    *private_endpoint("file", ST, "file", "fileZone"),
    # ---- Key Vault (RBAC, private endpoint) + the app secret
    {"type": "Microsoft.KeyVault/vaults", "apiVersion": "2023-07-01", "name": V("kvName"), "location": P("location"),
     "properties": {"tenantId": "[subscription().tenantId]", "sku": {"family": "A", "name": "standard"},
                    "enableRbacAuthorization": True, "enableSoftDelete": True, "softDeleteRetentionInDays": 30,
                    "enablePurgeProtection": True, "publicNetworkAccess": "Disabled",
                    "networkAcls": {"bypass": "AzureServices", "defaultAction": "Deny"}}},
    {"type": "Microsoft.KeyVault/vaults/secrets", "apiVersion": "2023-07-01", "name": "[concat(variables('kvName'), '/client-secret')]",
     "dependsOn": [KV], "properties": {"value": "unset"}},   # replaced by the cockpit on first run
    *private_endpoint("kv", KV, "vault", "kvZone"),
    {"type": "Microsoft.Authorization/roleAssignments", "apiVersion": "2022-04-01", "scope": f"[concat('Microsoft.KeyVault/vaults/', variables('kvName'))]",
     "name": f"[guid({KV[1:-1]}, {UAMI[1:-1]}, variables('kvSecretsOfficer'))]", "dependsOn": [KV, UAMI],
     "properties": {"roleDefinitionId": "[subscriptionResourceId('Microsoft.Authorization/roleDefinitions', variables('kvSecretsOfficer'))]",
                    "principalId": f"[reference({UAMI[1:-1]}, '2023-01-31').principalId]", "principalType": "ServicePrincipal"}},
    # The cockpit's identity switches on its own sign-in on first run: it writes the container app's auth config
    # and a new revision with its client ID. The role covers the cockpit's own container app and nothing else.
    {"type": "Microsoft.Authorization/roleAssignments", "apiVersion": "2022-04-01", "scope": "[concat('Microsoft.App/containerApps/', variables('appName'))]",
     "name": f"[guid({APP[1:-1]}, {UAMI[1:-1]}, variables('containerAppsContributor'))]", "dependsOn": [UAMI, APP],
     "properties": {"roleDefinitionId": "[subscriptionResourceId('Microsoft.Authorization/roleDefinitions', variables('containerAppsContributor'))]",
                    "principalId": f"[reference({UAMI[1:-1]}, '2023-01-31').principalId]", "principalType": "ServicePrincipal"}},
    # ---- Container Apps environment + NFS mount
    {"type": "Microsoft.App/managedEnvironments", "apiVersion": "2024-10-02-preview", "name": V("envName"), "location": P("location"),
     "dependsOn": [LAW, VNET],
     "properties": {"appLogsConfiguration": {"destination": "log-analytics", "logAnalyticsConfiguration": {
         "customerId": f"[reference({LAW[1:-1]}, '2023-09-01').customerId]",
         "sharedKey": f"[listKeys({LAW[1:-1]}, '2023-09-01').primarySharedKey]"}},
         "vnetConfiguration": {"infrastructureSubnetId": SUBNET("aca"), "internal": P("internalOnly")},
         "infrastructureResourceGroup": "[if(empty(variables('groupName')), null(), variables('groupName'))]",
         "workloadProfiles": [{"name": "Consumption", "workloadProfileType": "Consumption"}]}},
    {"type": "Microsoft.App/managedEnvironments/storages", "apiVersion": "2024-10-02-preview",
     "name": "[concat(variables('envName'), '/cockpitdata')]",
     "dependsOn": [ENV, "[resourceId('Microsoft.Storage/storageAccounts/fileServices/shares', variables('stName'), 'default', variables('shareName'))]",
                   "[resourceId('Microsoft.Network/privateEndpoints/privateDnsZoneGroups', variables('peFileName'), 'default')]"],
     "properties": {"nfsAzureFile": {"server": f"[concat(variables('stName'), '.file.', environment().suffixes.storage)]",
                                     "accessMode": "ReadWrite", "shareName": "[concat('/', variables('stName'), '/', variables('shareName'))]"}}},
    # ---- the app
    {"type": "Microsoft.App/containerApps", "apiVersion": "2024-10-02-preview", "name": V("appName"), "location": P("location"),
     "identity": {"type": "UserAssigned", "userAssignedIdentities": {f"{UAMI}": {}}},
     "dependsOn": [ENV, "[resourceId('Microsoft.App/managedEnvironments/storages', variables('envName'), 'cockpitdata')]",
                   "[resourceId('Microsoft.KeyVault/vaults/secrets', variables('kvName'), 'client-secret')]",
                   "[resourceId('Microsoft.Network/privateEndpoints/privateDnsZoneGroups', variables('peKvName'), 'default')]",
                   f"[extensionResourceId({KV[1:-1]}, 'Microsoft.Authorization/roleAssignments', guid({KV[1:-1]}, {UAMI[1:-1]}, variables('kvSecretsOfficer')))]"],
     "properties": {
         "environmentId": ENV, "workloadProfileName": "Consumption",
         "configuration": {
             "activeRevisionsMode": "Single",   # one writer on the SQLite snapshot, ever
             "ingress": {"external": "[not(parameters('internalOnly'))]", "targetPort": 8787, "transport": "auto",
                         "traffic": [{"weight": 100, "latestRevision": True}],
                         "ipSecurityRestrictions": "[if(equals(parameters('signIn'), 'cloudflareAccess'), variables('cfRules').cfRules, json('[]'))]"},
             # The client secret is passed as an encrypted Container Apps secret, not a Key Vault reference: with the vault
             # private-only, the first revision hung in provisioning while resolving the reference (see deploy/LESSONS.md).
             "secrets": [{"name": "client-secret", "value": "unset"}]},   # replaced by the cockpit on first run
         "template": {
             "containers": [{
                 "name": "cockpit", "image": P("containerImage"), "resources": {"cpu": "[json('0.5')]", "memory": "1Gi"},
                 "env": [
                     {"name": "TENANT_ID", "value": "[subscription().tenantId]"},
                     {"name": "CLIENT_ID", "value": "unset"},                       # set by the cockpit on first run (cockpit/bootstrap.py)
                     {"name": "CLIENT_SECRET", "secretRef": "client-secret"},
                     {"name": "COCKPIT_AUTH", "value": "app"},
                     {"name": "COCKPIT_BIND", "value": "0.0.0.0"},
                     {"name": "COCKPIT_TRUST_EASYAUTH", "value": "0"},             # turned on with sign-in, on first run
                     {"name": "COCKPIT_SIGNIN", "value": P("signIn")},
                     {"name": "COCKPIT_APP_REGISTRATION", "value": P("appRegistrationName")},
                     {"name": "COCKPIT_ARM_APP_ID", "value": "[resourceId('Microsoft.App/containerApps', variables('appName'))]"},
                     {"name": "COCKPIT_CF_ACCESS_TEAM", "value": "[if(equals(parameters('signIn'), 'cloudflareAccess'), parameters('cloudflareTeam'), '')]"},
                     {"name": "COCKPIT_CF_ACCESS_AUD", "value": "[if(equals(parameters('signIn'), 'cloudflareAccess'), parameters('cloudflareAud'), '')]"},
                     {"name": "COCKPIT_DATA_DIR", "value": "/data"},
                     {"name": "COCKPIT_BACKUP_DIR", "value": "/mnt/share"},
                     {"name": "COCKPIT_KEYVAULT_URI", "value": f"[reference({KV[1:-1]}, '2023-07-01').vaultUri]"},
                     {"name": "AZURE_CLIENT_ID", "value": f"[reference({UAMI[1:-1]}, '2023-01-31').clientId]"}],
                 "volumeMounts": [{"volumeName": "data", "mountPath": "/data"}, {"volumeName": "share", "mountPath": "/mnt/share"}],
                 "probes": [{"type": "Liveness", "httpGet": {"path": "/api/health", "port": 8787}, "initialDelaySeconds": 20, "periodSeconds": 30}]}],
             "volumes": [{"name": "data", "storageType": "EmptyDir"},
                         {"name": "share", "storageType": "NfsAzureFile", "storageName": "cockpitdata"}],
             "scale": {"minReplicas": 1, "maxReplicas": 1}}}},
]

outputs = {
    "cockpitUrl": {"type": "string", "value": f"[concat('https://', reference({APP[1:-1]}, '2024-10-02-preview').configuration.ingress.fqdn)]"},
    "nextStep": {"type": "string", "value": "Open cockpitUrl. On first visit the cockpit creates its own app registration (one admin sign-in), then the setup wizard starts."},
    "keyVaultName": {"type": "string", "value": V("kvName")},
    "names": {"type": "object", "value": {p: V(k + "Name") for k, (p, *_) in NAMES.items()}},      # as they ended up
}

template = {"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
            "contentVersion": "1.0.0.0",
            "metadata": {"description": "Perception Cockpit on Azure Container Apps (generated by deploy/build_template.py)."},
            "parameters": params, "variables": variables, "resources": resources, "outputs": outputs}
out = Path(__file__).with_name("azuredeploy.json")
out.write_text(json.dumps(template, indent=2) + "\n")
print(f"wrote {out} ({len(resources)} resources)")
