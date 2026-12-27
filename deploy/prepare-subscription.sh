#!/usr/bin/env bash
# Run once when Deploy to Azure stops at the Container Apps environment, or a container app hangs in "In progress" (needs Owner or Contributor on the subscription).
# Registers what the template needs; a deployment into a subscription without them fails part-way.
#
#   ./deploy/prepare-subscription.sh <subscription-id>
#
# Learned from test deployments:
#   * Microsoft.Network/AllowBringYourOwnPublicIpAddress must be registered, or the Container Apps environment
#     fails with ManagedEnvironmentOperationFailedDueToSubscriptionNotRegisteredForFeature.
#   * The resource providers below must be registered (new or locked-down subscriptions often lack Microsoft.App).
set -euo pipefail
SUB="${1:?usage: prepare-subscription.sh <subscription-id>}"

echo "Registering resource providers…"
for p in Microsoft.App Microsoft.Network Microsoft.KeyVault Microsoft.Storage Microsoft.OperationalInsights Microsoft.ManagedIdentity; do
  az provider register --subscription "$SUB" --namespace "$p" >/dev/null
done

echo "Registering Microsoft.Network/AllowBringYourOwnPublicIpAddress…"
az feature register --subscription "$SUB" --namespace Microsoft.Network --name AllowBringYourOwnPublicIpAddress >/dev/null

echo "Waiting for registration (usually 1-15 minutes)…"
for i in $(seq 1 60); do
  F=$(az feature show --subscription "$SUB" --namespace Microsoft.Network --name AllowBringYourOwnPublicIpAddress --query properties.state -o tsv)
  P=$(for p in Microsoft.App Microsoft.Network Microsoft.KeyVault Microsoft.Storage Microsoft.OperationalInsights Microsoft.ManagedIdentity; do
        az provider show --subscription "$SUB" -n "$p" --query registrationState -o tsv; done | sort -u | tr '\n' ' ')
  if [[ "$F" == "Registered" && "$P" == "Registered " ]]; then
    az provider register --subscription "$SUB" --namespace Microsoft.Network --wait >/dev/null   # propagate the feature: without it the environment stays empty
    echo "Ready. Now use Deploy to Azure (deploy/README.md), with a new resource group."
    exit 0
  fi
  sleep 15
done
echo "Still registering after 15 minutes (feature: $F; providers: $P). Re-run this script later." >&2
exit 1
