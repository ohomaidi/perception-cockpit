#!/usr/bin/env bash
# Perception Cockpit: the whole deployment in one command.
# Run it in Azure Cloud Shell (Bash), signed in to the customer tenant as an admin who can create app registrations
# and has Owner or Contributor on the subscription:
#
#   bash <(curl -fsSL https://raw.githubusercontent.com/ohomaidi/perception-cockpit/main/deploy/install.sh)
#
# Options (all optional):
#   --subscription <id>     default: the Cloud Shell's current subscription
#   --resource-group <rg>   default: rg-perception-cockpit
#   --location <region>     default: uaenorth (keeps data in the UAE)
#   --image <image:tag>     default: ghcr.io/ohomaidi/perception-cockpit:latest
#
# What it does, in order:
#   1. Registers the resource providers and the feature the template needs (prepare-subscription.sh).
#   2. Creates the Perception Cockpit app registration with every permission, a client secret, and admin consent
#      when the signed-in admin may grant it (register-app.sh).
#   3. Deploys the template (azuredeploy.json) with those values. The secret goes only to Key Vault.
#   4. Allows sign-in at the cockpit's new address.
#   5. Prints the cockpit URL. Open it and the setup wizard starts.
# Safe to re-run: it reuses the app registration and updates the deployment in place.
set -euo pipefail

RAW="https://raw.githubusercontent.com/ohomaidi/perception-cockpit/main/deploy"
SUB=""; RG="rg-perception-cockpit"; LOC="uaenorth"; IMAGE="ghcr.io/ohomaidi/perception-cockpit:latest"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --subscription) SUB="$2"; shift 2 ;;
    --resource-group) RG="$2"; shift 2 ;;
    --location) LOC="$2"; shift 2 ;;
    --image) IMAGE="$2"; shift 2 ;;
    *) echo "Unknown option $1" >&2; exit 2 ;;
  esac
done

step() { printf '\n\033[1m%s\033[0m\n' "$*"; }

az account show >/dev/null 2>&1 || { echo "Sign in first: az login --tenant <tenant>" >&2; exit 1; }
[[ -n "$SUB" ]] && az account set --subscription "$SUB"
SUB=$(az account show --query id -o tsv)
TENANT=$(az account show --query tenantId -o tsv)
WHO=$(az account show --query user.name -o tsv)
echo "Tenant        $TENANT"
echo "Subscription  $(az account show --query name -o tsv) ($SUB)"
echo "Signed in as  $WHO"
echo "Deploying to  $RG in $LOC"

WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd || true)"
for f in prepare-subscription.sh register-app.sh azuredeploy.json; do
  if [[ -n "$HERE" && -f "$HERE/$f" ]]; then cp "$HERE/$f" "$WORK/$f"; else curl -fsSL "$RAW/$f" -o "$WORK/$f"; fi
done

step "1/5  Preparing the subscription (first time can take up to 15 minutes)"
bash "$WORK/prepare-subscription.sh" "$SUB"

step "2/5  App registration, permissions and admin consent"
REGISTER_OUT="$WORK/app.env" bash "$WORK/register-app.sh"
# shellcheck disable=SC1091
source "$WORK/app.env"
echo "Client ID $CLIENT_ID"
[[ "$CONSENTED" == yes ]] && echo "Admin consent granted." || echo "Admin consent still needed (link at the end)."

step "3/5  Deploying (about 10-15 minutes)"
az group create -n "$RG" -l "$LOC" -o none
umask 077
cat > "$WORK/params.json" <<JSON
{"\$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#", "contentVersion": "1.0.0.0",
 "parameters": {"clientId": {"value": "$CLIENT_ID"}, "clientSecret": {"value": "$CLIENT_SECRET"},
                "containerImage": {"value": "$IMAGE"}}}
JSON
az deployment group create -g "$RG" -n perception-cockpit --template-file "$WORK/azuredeploy.json" \
   --parameters "@$WORK/params.json" -o none
URL=$(az deployment group show -g "$RG" -n perception-cockpit --query properties.outputs.cockpitUrl.value -o tsv)

step "4/5  Allowing sign-in at $URL"
bash "$WORK/register-app.sh" --add-redirects "$CLIENT_ID" "$URL" >/dev/null
echo "Done."

step "5/5  Ready"
echo "Cockpit:  $URL"
if [[ "$CONSENTED" != yes ]]; then
  echo
  echo "One step left: a Global Administrator grants admin consent here, then opens the cockpit:"
  echo "  $CONSENT_URL"
fi
echo
echo "Open the cockpit. The setup wizard starts on first sign-in, in dry run until you switch it to live."
