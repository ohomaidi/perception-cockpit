#!/usr/bin/env bash
# Creates the Perception Cockpit app registration in the customer tenant, with every permission the cockpit uses.
# Run by an admin with the Azure CLI signed in to the customer tenant (az login --tenant <tenant>).
#
#   ./deploy/register-app.sh                          create the app, print CLIENT_ID and a client secret for the Deploy form
#   ./deploy/register-app.sh --add-redirects <client-id> https://<cockpit-host>
#                                                     after deployment: allow sign-in at the cockpit's address
# Then a Global Administrator grants admin consent (the setup wizard links to it).
set -euo pipefail

GRAPH=00000003-0000-0000-c000-000000000000
SECCOPILOT=bb3d68c2-d09e-4455-94a0-e323996dbaa3   # Security Copilot API (Perception)

if [[ "${1:-}" == "--add-redirects" ]]; then
  APP="$2"; HOST="${3%/}"
  OBJ=$(az ad app show --id "$APP" --query id -o tsv)
  EXISTING=$(az ad app show --id "$APP" --query "web.redirectUris" -o tsv | tr '\n' ' ')
  # shellcheck disable=SC2086
  az ad app update --id "$APP" --web-redirect-uris $EXISTING "$HOST/.auth/login/aad/callback" "$HOST/" --enable-id-token-issuance true
  echo "Sign-in allowed at $HOST (object $OBJ). Open $HOST to start the setup wizard."
  exit 0
fi

role()  { az ad sp show --id "$1" --query "appRoles[?value=='$2'].id | [0]" -o tsv; }
scope() { az ad sp show --id "$1" --query "oauth2PermissionScopes[?value=='$2'].id | [0]" -o tsv; }

echo "Looking up permission IDs..."
G_INC=$(role $GRAPH SecurityIncident.Read.All)
G_RBAC=$(role $GRAPH RoleManagement.Read.Defender)
G_USERS=$(role $GRAPH User.ReadBasic.All)
G_GROUPS=$(role $GRAPH GroupMember.Read.All)
G_TI=$(role $GRAPH ThreatIntelligence.Read.All)
G_HUNT=$(role $GRAPH ThreatHunting.Read.All)   # read-only advanced hunting: critical assets (crown jewels) from Exposure Management
D_RBACW=$(scope $GRAPH RoleManagement.ReadWrite.Defender)
D_GROUP=$(scope $GRAPH GroupMember.ReadWrite.All)
D_USER=$(scope $GRAPH User.Read)
D_OFFLINE=$(scope $GRAPH offline_access)
D_OPENID=$(scope $GRAPH openid)
D_PROFILE=$(scope $GRAPH profile)
P_OPERATE=$(scope $SECCOPILOT Perception.Operate.All || true)
P_AGENTS=$(scope $SECCOPILOT Medeina.Access || true)
if [[ -z "$P_OPERATE" ]]; then
  echo "Perception (Security Copilot API) is not in this tenant yet. Set up Perception first, then re-run." >&2
  exit 1
fi

MANIFEST=$(mktemp)
cat > "$MANIFEST" <<JSON
[
 {"resourceAppId": "$GRAPH", "resourceAccess": [
   {"id": "$G_INC", "type": "Role"}, {"id": "$G_RBAC", "type": "Role"}, {"id": "$G_USERS", "type": "Role"}, {"id": "$G_GROUPS", "type": "Role"}, {"id": "$G_TI", "type": "Role"}, {"id": "$G_HUNT", "type": "Role"},
   {"id": "$D_RBACW", "type": "Scope"}, {"id": "$D_GROUP", "type": "Scope"}, {"id": "$D_USER", "type": "Scope"},
   {"id": "$D_OFFLINE", "type": "Scope"}, {"id": "$D_OPENID", "type": "Scope"}, {"id": "$D_PROFILE", "type": "Scope"}]},
 {"resourceAppId": "$SECCOPILOT", "resourceAccess": [{"id": "$P_OPERATE", "type": "Scope"}, {"id": "$P_AGENTS", "type": "Scope"}]}
]
JSON

echo "Creating the app registration..."
APP=$(az ad app create --display-name "Perception Cockpit" --sign-in-audience AzureADMyOrg \
      --required-resource-accesses "@$MANIFEST" --public-client-redirect-uris "http://localhost" \
      --enable-id-token-issuance true --query appId -o tsv)
rm -f "$MANIFEST"
az ad sp create --id "$APP" >/dev/null
SECRET=$(az ad app credential reset --id "$APP" --display-name "cockpit" --years 1 --query password -o tsv)
TENANT=$(az account show --query tenantId -o tsv)

cat <<EOF

App registration created.
  Tenant ID      $TENANT
  Client ID      $APP
  Client secret  $SECRET
Paste the client ID and secret into the Deploy to Azure form. The secret is shown only once and is stored only in Key Vault.

Admin consent (Global Administrator):
  https://login.microsoftonline.com/$TENANT/adminconsent?client_id=$APP
EOF
