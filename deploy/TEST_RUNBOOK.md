# Test runbook: first deployment in a new tenant

A guided first run of the Deploy to Azure path, the setup wizard and the questionnaire, in a tenant that already uses Perception. About 60–90 minutes, most of it waiting for Azure.

## Before you start

| Need | Why |
|---|---|
| Perception set up in the tenant, with at least the Triage, Attack Investigation and Threat Intelligence agents | The cockpit schedules Perception's own playbooks |
| Microsoft 365 E5 or E7 (or Defender XDR with Defender Threat Intelligence) | Actor, tool and CVE runs use threat intelligence through Microsoft Graph |
| A **Global Administrator** for about 5 minutes | Creating the app registration and granting admin consent |
| A **Security Administrator** who can run Perception | Signs in to Perception once in the wizard; scheduled sessions run under this person |
| **Owner** (or Contributor + User Access Administrator) on an Azure subscription | The template creates resources and one role assignment |
| Azure CLI on the admin's machine (`az login --tenant <tenant-id>`) | Runs `register-app.sh` |

## Steps and what "working" looks like

0. **Prepare the subscription.**
   ```bash
   ./deploy/prepare-subscription.sh <subscription-id>
   ```
   ✔ Ends with "Ready". ✘ Skipping it makes the deployment fail with `ManagedEnvironmentOperationFailedDueToSubscriptionNotRegisteredForFeature`.

1. **Create the app registration.**
   ```bash
   ./deploy/register-app.sh
   ```
   ✔ Prints a tenant ID, a client ID, a client secret and an admin-consent link.
   ✘ "Perception (Security Copilot API) is not in this tenant yet": Perception isn't set up, so stop here.

2. **Grant admin consent** (Global Administrator): open the printed link and accept.
   ✔ Entra → App registrations → Perception Cockpit → API permissions shows every line as **Granted**.

3. **Deploy.** Use the **Deploy to Azure** button in [README.md](README.md): pick a new resource group and region, and paste the client ID and secret.
   ✔ The deployment succeeds in 10–20 minutes. The **Outputs** tab shows `cockpitUrl` and `nextStep`.
   ✘ If it fails, copy the failing resource's error message from the deployment's **Deployment details**.

4. **Allow sign-in at the cockpit's address.** Run the command from `nextStep`:
   ```bash
   ./deploy/register-app.sh --add-redirects <client-id> https://<cockpit-host>
   ```

5. **Open `cockpitUrl`.** Sign in with a tenant account.
   ✔ The setup wizard opens on **Connect**.

6. **Connect step.**
   - **Sign in to Perception:** the Security Administrator signs in.
   - **Sign in and fix:** completes agent roles and device-access group membership. It only adds; nothing is removed.
   - **Run checks again.** ✔ All five checks are green:
     - App registration
     - Perception connection
     - Defender incidents
     - Agent permissions
     - Threat intelligence

7. **Questionnaire.** Answer for the real SOC: team sizes, incident volume, tracked actors, subscriptions (use **List my subscriptions**), websites only if verified and inside agreed test windows, and the monthly budget.

8. **Review the plan.** Check each schedule's reason, the days and times, and the monthly estimate against the budget. Untick anything unwanted.

9. **Apply in dry run.** ✔ The cockpit opens. **⋯ → Automation** says dry run. Within a few minutes the log shows the scheduler's and watchdog's decisions, and nothing is started.

10. **One live check (optional).** Pick an incident in the cockpit and click **Investigate now**.
    ✔ A session appears in Perception, under the Security Administrator's name, and on the cockpit.

## What to send back

- Which steps passed, and the exact text of anything that failed. The **Connect** step's messages are written to be copied.
- A screenshot of **Review the plan**.
- Whether Triage alert sessions in this tenant finish cleanly. In one test tenant they stop with "HTTP 403 while fetching the investigation graph".
- Anything in the questions that didn't fit how this SOC works.

## Known limits

- **Sessions run under the admin's name.** Perception accepts only delegated sign-ins for running sessions. App-only access sees the playbook list and nothing else.
- **Websites:** only verified domains can be tested, and only inside the test windows from the questionnaire.
- **Cleaning up:** delete the resource group, then the **Perception Cockpit** app registration in Entra.
