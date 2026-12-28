# Test runbook: first deployment in a new tenant

A guided first run of the Deploy to Azure path, the setup wizard and the questionnaire, in a tenant that already uses Perception. About 60–90 minutes, most of it waiting for Azure.

## Before you start

The full list, with every permission: [Permissions and prerequisites](../docs/PERMISSIONS.md). In a tenant with strict policies, [ask these questions](../docs/PERMISSIONS.md#ask-your-azure-and-entra-teams-first) before the day.

| Need | Why |
|---|---|
| Perception set up in the tenant, with at least the Triage, Attack Investigation and Threat Intelligence agents | The cockpit schedules Perception's own playbooks. Run one in the Defender portal first: if it finishes there, the cockpit can run it |
| Microsoft 365 E5 or E7 (or Defender XDR with Defender Threat Intelligence) | Actor, tool and CVE runs use threat intelligence through Microsoft Graph |
| A **Global Administrator** for about 5 minutes | Creating the app registration and granting admin consent |
| A **Security Administrator** who can run Perception | Signs in to Perception once in the wizard; scheduled sessions run under this person |
| **Owner** (or Contributor + User Access Administrator) on an Azure subscription | The template creates resources and two role assignments for the cockpit's own identity |

## Steps and what "working" looks like

1. **Deploy.** Click **Deploy to Azure** in [README.md](README.md). Pick the subscription, a new resource group and the region. Leave the rest, or [choose your own names](README.md#names). **Review + create.**
   ✔ Succeeds in 10–20 minutes. The **Outputs** tab shows `cockpitUrl`.
   ✘ Fails at the Container Apps environment with `ManagedEnvironmentOperationFailedDueToSubscriptionNotRegisteredForFeature`: run [the preparation script](README.md#when-a-deployment-fails) in Cloud Shell, let it finish, and deploy again into a **new** resource group. Don't reuse the old name: its Key Vault name stays taken for 30 days.
   ✘ The container app stays "In progress" for more than 15 minutes: the same fix.
   ✘ Anything else: copy the failing resource's error from **Deployment details**.

2. **Open `cockpitUrl`: Create the app registration.** The first page shows **Create for me**. Click it, open the sign-in page, enter the code, sign in as a Global Administrator and accept the permissions.
   ✔ The page lists: created the app registration, created its secret, granted admin consent, switched on sign-in, restarting. About a minute later it reloads and asks you to sign in.
   ✘ "Perception (Security Copilot) is not set up in this tenant yet": stop here.
   ✘ "Could not read this container app in Azure": the page already waited five minutes for the cockpit's own role. Check that the deployment finished, then click **Try again**.
   ✘ The tenant blocks device-code sign-in: open **My tenant blocks device-code sign-in** on the same page. It shows what to run.

3. **Check in Entra:** App registrations → **Perception Cockpit (<app name>)** → API permissions shows every line as **Granted**.

4. **Sign in at `cockpitUrl`** with the account you used in step 2: it is the cockpit's first admin. Another account sees **You need access** until you allow it on the **People** page.
   ✔ The setup wizard opens on **Connect**.

5. **Connect step.**
   - **Sign in to Perception:** the Security Administrator signs in.
   - **Sign in and fix:** a Global Administrator completes agent roles and device-access group membership. It only adds; nothing is removed.
   - **Check again.** ✔ All five checks are green:
     - Admin consent
     - Perception
     - Perception agents
     - Agent permissions
     - Threat intelligence

     ✘ One stays open: see [When something doesn't work](../docs/PERMISSIONS.md#when-something-doesnt-work).

6. **Questionnaire.** Answer for the real SOC: team sizes, incident volume, tracked actors, subscriptions (use **List my subscriptions**), websites only if verified and inside agreed test windows, and the monthly budget.

7. **Review the plan.** Check each schedule's reason, the days and times, and the monthly estimate against the budget. Untick anything unwanted.

8. **Apply in dry run.** ✔ The cockpit opens. **⋯ → Automation** says dry run. Within a few minutes the log shows the scheduler's and watchdog's decisions, and nothing is started.

9. **One live check (optional).** In dry run nothing starts, not even a run you start yourself. On **Schedule**, switch every goal off and save, then **Go live**. Pick an incident and click **Investigate**.
    ✔ A session appears in Perception, under the Security Administrator's name, and on the cockpit.

## What to send back

- Which steps passed, and the exact text of anything that failed. The **Connect** step's messages are written to be copied.
- A screenshot of **Review the plan**.
- Whether Triage alert sessions in this tenant finish cleanly. In one test tenant they stop with "HTTP 403 while fetching the investigation graph".
- Anything in the questions that didn't fit how this SOC works.

## Known limits

- **Sessions run under the admin's name.** Perception accepts only delegated sign-ins for running sessions. App-only access sees the playbook list and nothing else.
- **Websites:** only verified domains can be tested, and only inside the test windows from the questionnaire.
- **Cleaning up:** delete the resource group, then the **Perception Cockpit** app registration in Entra. Use a new resource group name next time.
