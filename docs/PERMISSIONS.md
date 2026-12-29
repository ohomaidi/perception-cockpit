# Permissions and prerequisites

Everything the cockpit needs, who approves it, and what stops working without it.

There are four separate sets of permissions. Most problems come from mixing them up:

| | Who holds them | How they are given |
|---|---|---|
| [1. Perception itself](#1-before-you-deploy-perception-must-work) | The tenant, and the people who run Perception | In the Defender portal, before you deploy |
| [2. The cockpit's app](#2-what-the-cockpits-app-registration-gets) | The app registration **Perception Cockpit (&lt;app name&gt;)** | Automatically, on the cockpit's first page |
| [3. The Perception sign-in](#3-the-perception-sign-in) | One person's account | That person signs in once, in the setup wizard |
| [4. The agents](#4-what-each-perception-agent-needs) | Each agent's own identity | By Perception's setup, plus a few steps by hand |

**The one thing to remember:** Perception runs as a person, not as an app. Approving the app's permissions is not enough. Until someone who can run Perception signs in at step 3, the cockpit cannot list or start any agent.

## Who you need, and when

| When | Who | For what |
|---|---|---|
| Before you deploy | **Security Administrator** (Entra), who may also create security groups. A **Global Administrator** has both | Set up Perception and its agents in the Defender portal. Setup creates a security group for device access |
| Deploy to Azure | **Owner** on the subscription, or **Contributor** plus **User Access Administrator** | Creates the resources and two role assignments for the cockpit's identity |
| The cockpit's first page | **Global Administrator**, or **Privileged Role Administrator** plus the right to create app registrations | Creates the app registration and approves its permissions |
| Wizard: **Sign in to Perception** | **Security Administrator** who can run Perception, plus Azure **Reader** on every subscription used for **Identify attack paths** | The account every agent run starts under |
| Wizard: **Sign in and fix** | **Global Administrator** is simplest. A **Security Administrator** can fix the agents' roles, but adding agents to the device group also takes **Groups Administrator** or ownership of that group | One-time fix of agent roles and device access |

One Global Administrator can do all the Entra steps. Afterwards nobody needs Global Administrator for daily use.

**If your admin roles are switched on when needed (Privileged Identity Management):**
- Activate the role before you sign in, on the first page and in the wizard.
- The account that signs in to Perception needs a **permanent** Security Administrator role. Every run starts under that account. If its role ends after a few hours, so do the runs.

## Ask your Azure and Entra teams first

These stop a deployment in tenants with strict rules. Ask before the day.

| Question | If yes |
|---|---|
| Does Conditional Access block **device-code sign-in**? Microsoft switches such a policy on by itself in many tenants | Skip **Create for me**. Open **My tenant blocks device-code sign-in** on the cockpit's first page and follow the three lines there |
| Do Conditional Access policies block **high-risk agents or service principals**? | Fine as long as nothing is flagged. If agents stop, look there first |
| Does an app policy forbid **client secrets**, or limit how long they last? | The cockpit makes one that lasts two years; `register-app.sh` makes one that lasts one year. Ask for an exemption for **Perception Cockpit** |
| Does Azure Policy require **secure transfer** on every storage account? | Ask for an exemption. The file share uses NFS, which can't work with it. It is reachable only from the cockpit's private network |
| Does Azure Policy require **names in a certain form**? | Fill in the [name fields](../deploy/README.md#names) in the form. Azure prescribes the names of the two private DNS zones, so ask for an exemption for those |
| Does Azure Policy require **tags**? | Ask for an exemption, or add the tags to the resource group if your policy copies them down |
| Does Azure Policy forbid **public IP addresses** or allow images only from **certain registries**? | The cockpit's address uses a public IP, and its image comes from `ghcr.io`. Ask for an exemption for both |
| Does Azure Policy allow **private DNS zones** only in a central place? | The deployment creates two, for the file share and the Key Vault. Ask for an exemption |

Azure also creates a second resource group for the Container Apps environment (its name starts with `ME_`, unless you fill in `managedGroupName`). Ask for exemptions that cover it too, or put them on the subscription.

To find out without deploying: fill in the Deploy to Azure form and stop at **Review + create**. Azure checks most policies there.

## 1. Before you deploy: Perception must work

Check these in the tenant first. The cockpit runs Perception's own agents and playbooks, so it can't do more than Perception can.

- **License.** At least one Defender Plan 2 workload. Microsoft 365 E5 and E7 and the Defender Suite include them. Government clouds and Frontline licenses are not supported.
- **Pay as you go is on.** Without it, Perception blocks everything, including the connection the cockpit uses.
- **Defender unified RBAC is active** before you create the agents, for every Defender workload you use (Defender portal → **Settings → Microsoft Defender → Permissions and roles**). Agents can't work with a workload where it is off.
- **Microsoft Sentinel is activated per workspace** (same page → **Manage workspaces**). Plan this with whoever runs Sentinel: custom roles that exist today stop giving access to a workspace once it is activated. Until then, leave **Microsoft Sentinel** unselected on the cockpit's Schedule page (**Investigate what nobody picked up → Adjust → Change → From these sources**), which is how it starts. The cockpit can't read these switches itself, so the selection there is yours to keep in step.
- **The agents are set up** at Defender portal → **Perception** → **Agents**. Do it there first. The wizard creates agents that are missing, but it does not create a Defender role for them.
- **All device groups** was ticked during setup. Otherwise agents only see devices that are in no group.
- **No policy blocks the agents.** Exclude agent identities from Conditional Access policies that target all agents, and from clean-up jobs that disable inactive accounts.

**Quick test:** run any playbook in the Defender portal. If it finishes there, the cockpit can run it too.

Microsoft's pages: [Get started](https://learn.microsoft.com/en-us/security/agentic-security/agentic-security-get-started) · [Permissions and access](https://learn.microsoft.com/en-us/security/agentic-security/agentic-security-permissions) · [Costs](https://learn.microsoft.com/en-us/security/agentic-security/agentic-security-manage-costs)

## 2. What the cockpit's app registration gets

Created on the first page, for this tenant only. To see it later: Entra → **App registrations** → **Perception Cockpit (&lt;app name&gt;)** → **API permissions**. Every line should say **Granted**.

### Application permissions (the app acts as itself)

All are read-only.

| Microsoft Graph permission | What the cockpit does with it | Without it |
|---|---|---|
| `SecurityIncident.Read.All` | Reads Defender incidents every minute | No incidents, and no automatic investigations |
| `RoleManagement.Read.Defender` | Checks each agent's Defender role | The **Agent permissions** check fails |
| `GroupMember.Read.All` | Checks that agents are in the device-access group | The device-access check fails |
| `User.ReadBasic.All` | Finds names for agents and for people you add | The agent check fails, and **People** can't search the directory |
| `ThreatIntelligence.Read.All` | Finds articles on the actors, tools and CVEs you track | Threat runs have nothing to run on |
| `ThreatHunting.Read.All` | Reads which assets Defender rates as critical. When someone opens a to-do step, it also counts how many people and machines used that step's assets in the last seven days: sign-ins, and connections to devices. Only the counts leave Defender, not who they were | Crown jewels come only from your own answers. A step can't say how critical or busy its assets are, so it asks people to check first |

### Delegated permissions (the app acts as the person signed in)

These never give the app more than that person already has. Microsoft's guide for other apps lists two more, `Perception.Read.All` and `Perception.Manage.All`. The cockpit doesn't ask for them, because `Perception.Operate.All` already covers all Perception operations.

| API | Permission | What the cockpit does with it |
|---|---|---|
| Security Copilot | `Perception.Operate.All` | **The permission that runs Perception:** lists, opens and starts sessions |
| Security Copilot | `Medeina.Access` | Lists the Perception agents and sets up missing ones |
| Microsoft Graph | `RoleManagement.ReadWrite.Defender` | Adds missing permissions to agents' Defender roles. Only during **Sign in and fix** |
| Microsoft Graph | `GroupMember.ReadWrite.All` | Adds agents to the device-access group. Only during **Sign in and fix** |
| Microsoft Graph | `User.Read`, `openid`, `profile`, `offline_access` | Signs people in, and keeps the Perception sign-in renewed |

**Sign in and fix** only adds. It never removes a permission, a role or a group member, and that sign-in is not stored.

The Security Copilot API is the enterprise app with ID `bb3d68c2-d09e-4455-94a0-e323996dbaa3`. If it is missing from the tenant, Perception has not been set up there.

### The one-time setup sign-in

To create all this, the first page asks an admin to sign in with a code. It uses Microsoft's own **Microsoft Graph Command Line Tools** app and asks for:

| Permission | For |
|---|---|
| `Application.ReadWrite.All` | Creating the app registration and its secret |
| `AppRoleAssignment.ReadWrite.All` | Approving the application permissions |
| `DelegatedPermissionGrant.ReadWrite.All` | Approving the delegated permissions |

The sign-in is used for these steps only and is never stored. The approval that admin gives to Microsoft Graph Command Line Tools stays in Entra until you remove it under **Enterprise applications**.

If the admin can create apps but not approve permissions, the page gives a consent link to send to a Global Administrator or Privileged Role Administrator. If the tenant blocks sign-in with a code, use [`register-app.sh`](../deploy/README.md#deploy) instead.

## 3. The Perception sign-in

In the wizard's **Connect** step, one person signs in to Perception. From then on:

- **Every run starts as that person**, scheduled runs and the ones your analysts start. Perception shows their name. The cockpit's **Activity** tab shows who really clicked.
- **Everyone with access to the cockpit sees what that account can see**, even if they have no Defender role themselves. Give cockpit access accordingly.
- **What the account needs:** Security Administrator is the simple choice, and setting up missing agents needs it. For running alone, Microsoft asks for less: Security Reader for some agents, and for the others the same permissions the agent has, or Run access given on the agent in Defender. For **Identify attack paths** it also needs Azure Reader on the whole subscription.
- **Use an account that stays.** The sign-in renews itself and is kept in Key Vault. It ends if the password is reset, the account is disabled, sessions are revoked, or a Conditional Access policy forces a new sign-in. Then open **Setup** and sign in to Perception again.

Why not let the app do it alone? Perception doesn't allow it. With application permissions the app can read the list of playbooks, but it can't see or start a session.

## 4. What each Perception agent needs

Agents run under their own identities and don't inherit anything from the cockpit or from the person who starts them. Perception's setup gives each one its role. The wizard's **Agent permissions** check then looks for gaps.

This is what Microsoft documents (checked 27 December 2026). "Not published" means Microsoft lists no exact permissions; the agent's page in Defender shows them.

| Agent | Permissions | Also needs |
|---|---|---|
| Triage | Security Copilot (read), Security data basics (read), Alerts (manage). For reported emails also Email & collaboration metadata and content (read) | For emails: Defender for Office 365 P2 |
| Attack Investigation | Security data basics (read) for every data source it should use. **By hand,** if wanted: Security Reader in Entra for app governance alerts, and a Purview role for data loss alerts | Microsoft 365 E5, and onboarding to the Defender data lake |
| Threat Intelligence | Security data basics (read) | Defender Threat Intelligence for full data |
| Detection Authoring | Security data basics (read), Email & collaboration metadata (read), plus read access to the data it queries | |
| Posture Prioritization | Not published | Defender CSPM for cloud posture, or Microsoft 365 E5 for devices |
| Identity Risk Reduction | Not published | Microsoft 365 E5 or E7. Entra ID P1 for phishing-resistant sign-in, P2 for attack paths |
| Risk Reduction | Security data basics, Vulnerability management and Secure Score (read), and response actions. **By hand:** Security Reader in Entra, given to the agent's identity | Intune, if it should patch apps |
| Recon | **By hand:** see below | One or more Azure subscriptions |
| Web App Pen Test | Set in its own setup | Each website's domain verified with a DNS record |
| Web App Risk Reduction | **By hand:** Azure Reader on each subscription | |

### Steps nobody can do for you

The cockpit doesn't do these three. The runs that depend on them fail until they are done.

1. **Recon Agent.** Microsoft provides a script that gives it:
   - in Graph: `User.Read.All`, `Organization.Read.All`, `GroupMember.Read.All`, `Application.Read.All`, `DelegatedPermissionGrant.Read.All`, `Policy.Read.All`, `RoleManagement.Read.Directory`, `AuditLog.Read.All` (needs a Privileged Role Administrator)
   - on each subscription: Reader, Key Vault Reader, Log Analytics Reader, Security Reader (needs a Role Based Access Control Administrator)

   [Script and steps](https://learn.microsoft.com/en-us/security/agentic-security/recon-agent-setup)
2. **Risk Reduction Agent.** Assign it Security Reader in Entra. [Details](https://learn.microsoft.com/en-us/security/agentic-security/risk-reduction-agent)
3. **Web App Pen Test Agent.** Add each website and publish its DNS record. [Steps](https://learn.microsoft.com/en-us/security/agentic-security/web-app-pen-test-agent-setup)

## 5. Azure

| Who | Role | Where | Why |
|---|---|---|---|
| The cockpit's managed identity | Container Apps Contributor | Its own container app, nothing else | Turns on sign-in and restarts the app on first run. Installs updates when an admin asks |
| The cockpit's managed identity | Key Vault Secrets Officer | Its own Key Vault | Keeps the app secret and the Perception sign-in |
| The cockpit's app registration | Reader (**optional**, you assign it) | Subscriptions you want to pick from a list | **List my subscriptions** and the managed identity picker. Without it, type them in |

**Keep both roles.** Without the first one the cockpit keeps running, but it can't install updates.

**Cockpits deployed with version 1.0.1 or earlier** have Contributor on their whole resource group. An Owner of the group can narrow that at any time:
```bash
APP=$(az containerapp show -g <rg> -n <app> --query id -o tsv)
ID=$(az identity list -g <rg> --query "[0].principalId" -o tsv)
az role assignment create --assignee-object-id "$ID" --assignee-principal-type ServicePrincipal --role "Container Apps Contributor" --scope "$APP"
az role assignment delete --assignee "$ID" --role Contributor -g <rg>
```

## What is stored, and where

| What | Where |
|---|---|
| App secret (valid two years, one year with `register-app.sh`) | The container app's secrets, with a copy in Key Vault |
| The Perception sign-in | Key Vault, which has no public access |
| Incidents, agent reports, to-do steps, activity log | The cockpit's database, on a private file share in your subscription |

The cockpit has no telemetry and sends nothing to its authors. It talks to Microsoft Graph, Security Copilot, Entra and Azure, and looks on GitHub for new versions without saying who is asking.

How all of this is protected, and where the limits are: [Security of the Azure deployment](SECURITY.md).

**Before the secret expires,** create a new one on the app registration (**Certificates & secrets**). Put its value in the container app under **Settings → Secrets → client-secret**, then restart the active revision.

## When something doesn't work

| What you see | Why | What to do |
|---|---|---|
| "Perception (Security Copilot) is not set up in this tenant yet" | The Security Copilot API is missing from the tenant | Set up Perception in the Defender portal, then start again |
| **Admin consent** stays open | The step names the permissions nobody has approved yet | Have a Global Administrator or Privileged Role Administrator use **Grant admin consent**. Microsoft can take a few minutes to apply it, and the page checks by itself. If one stays missing, compare the app registration with [the list above](#application-permissions-the-app-acts-as-itself) |
| **Perception** stays open, or was fine and turned red | Nobody signed in, the sign-in ended (a new password, a sign-in policy, or a role that was only switched on for a few hours), or the account can't run Perception | Test the account in the Defender portal, then sign in again in **Setup**. Today shows a card when the sign-in ends |
| **Perception agents** stays open | The account isn't a Security Administrator | Set up the agents in the Defender portal |
| **Agent permissions** says "It has no role in Defender", or Defender shows **Configuration needed** on the agent | The agent exists but may read nothing. Every run ends with 403 | **Sign in and fix** assigns the role. If Defender refuses that, open **Perception → Agents**, the agent, **Edit agent**, and finish its setup |
| An investigation says **Microsoft Sentinel denied access** (403) or **The agent couldn't access this incident**, though the agent has its role | The Sentinel workspace is connected to Defender but not **Active** in unified RBAC. These are two separate switches | In Defender, **Settings → Microsoft Defender → Permissions and roles → Manage workspaces**: activate that workspace, together with whoever runs Sentinel. In our test, **Microsoft Sentinel Reader** on a workspace that was not active did not help, at least not within eight minutes. Then start a new run |
| An incident says **Not covered: Microsoft Sentinel** (or another source) | All its alerts come from a source that is not selected for automatic investigations | Select the source on the Schedule page (**Investigate what nobody picked up → Adjust → Change → From these sources**) once the agent can read it. New incidents from it are then picked up; for one that is already open, start the investigation by hand |
| An alert is **not triaged**, or triage says it does **not support this alert** | The Triage Agent takes a [fixed set of alerts](https://learn.microsoft.com/en-us/security/agentic-security/triage-agent#supported-alerts) ([our copy](TRIAGE_ALERTS.md)). Your own detection rules and Microsoft Sentinel rules are not in it, whatever permissions it has | Investigate the incident instead: the Attack Investigation Agent has no fixed list |
| **Automatic runs are paused** after three failures | The same playbook failed three times in a row | Read why in **Results**, fix it in Defender, and start one by hand. When it works, automatic runs carry on |
| "is not in the 'Perception agent device access' group" | The agent can't see devices | **Sign in and fix** |
| **Threat intelligence** stays open | `ThreatIntelligence.Read.All` is not approved, or the tenant has neither Defender XDR nor Sentinel | Approve it at **Admin consent** |
| A run starts, then fails | Usually the agent's own access, not the cockpit's | Run the same playbook in the Defender portal and compare |
| "You don't have permission to install updates", or "The cockpit doesn't have permission to update itself in Azure" | The first is your role in the cockpit; the second is the cockpit's identity in Azure | [Updating](../deploy/README.md#updating) |
| "You need access" after signing in | You have no role in the cockpit | An admin adds you on **People**. [Locked out?](../deploy/README.md#who-can-sign-in-and-what-they-can-do) |

## Removing the cockpit

1. Delete its resource group. The Key Vault stays recoverable for 30 days, and nobody can remove it sooner. To deploy again within that time, use a **new resource group name**, and another Key Vault name if you chose it yourself.
2. Delete the **Perception Cockpit** app registration in Entra (or the name you gave it). That also ends its permissions.
3. The agents, their roles and their group stay, because they belong to Perception. Permissions added by **Sign in and fix** stay too.
