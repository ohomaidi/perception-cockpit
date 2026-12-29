# Deploy Perception Cockpit to Azure

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2Fohomaidi%2Fperception-cockpit%2Fmain%2Fdeploy%2Fazuredeploy.json)

One cockpit per customer tenant, deployed into the customer's own subscription. One button, and nothing to paste. Perception itself must already work in the tenant.

**Read first:** [Permissions and prerequisites](../docs/PERMISSIONS.md) lists who you need at each step, every permission the app gets, and what each Perception agent needs. [Security](../docs/SECURITY.md) answers the questions a security team asks, and has a hardening checklist.

## What gets deployed

| Resource | Why |
|---|---|
| Container App (1 replica, single revision) | Runs the cockpit: collector, watchdog, scheduler, web app |
| Built-in authentication (Entra ID, this tenant only) | Every page and API requires sign-in and a role. Only `/api/health` is open, and it shows no incident or account data |
| Key Vault (RBAC, private endpoint) | The app secret, and the Perception sign-in the cockpit keeps renewed |
| Premium file share over NFS (private endpoint) | Database snapshots every 5 minutes, and the account profile |
| User-assigned managed identity | Turns on sign-in and restarts the app on first run, and installs updates when an admin asks (Container Apps Contributor on this one app), and keeps the secrets (Key Vault Secrets Officer on this vault) |
| VNet, private DNS, Log Analytics | Private networking and container logs |

Rough cost: a few dollars a day for the infrastructure. Microsoft bills Perception separately, for each agent outcome. The monthly budget you give the wizard stops automatic runs when it is used up, counted at Microsoft's typical price for each agent: from about $0.50 for an alert verdict and $6 for an investigation to $64 to $95 for a posture, detection or attack-path report. It is an estimate, not your bill; people can still start runs after that. Track real spending in Defender under **Cost & usage**.

For a guided first run with checks at every step, see [TEST_RUNBOOK.md](TEST_RUNBOOK.md).

## Deploy

1. **Click Deploy to Azure.** Choose the subscription, a new resource group and the region (UAE North keeps data in the UAE). Leave everything else as it is, unless your company has [rules for names](#names). **Review + create.** About 10 to 15 minutes. You need Owner on the subscription (or Contributor plus User Access Administrator), because the deployment gives the cockpit's identity its roles.
2. **Open the cockpit.** The deployment's **Outputs** tab shows `cockpitUrl`.
3. **Create the app registration: one click.** The first page asks an admin of this tenant to sign in once with a code. The cockpit then:
   - creates its app registration, **Perception Cockpit (&lt;app name&gt;)**, with every permission it uses and its sign-in addresses,
   - creates its client secret and keeps it in Key Vault,
   - grants admin consent, if you are a Global Administrator or Privileged Role Administrator (otherwise it gives you the consent link for one),
   - turns on Microsoft Entra sign-in for every page, with you as the first admin, and restarts (about a minute).

   The one-time sign-in uses Microsoft's public Graph Command Line Tools app, so nothing needs to exist beforehand. Its token is used for these steps only and never stored. Only an account in this tenant can complete it.
4. **Sign in and run the setup wizard:**
   - **Connect.** A Security Administrator who can run Perception signs in once. That sets up any missing agents, and every run starts under that account. Then **Sign in and fix** completes each agent's Defender role and device access. [What each sign-in needs](../docs/PERMISSIONS.md#who-you-need-and-when).
   - **Questions.** Eleven essential questions, or 33 in Detailed setup, on the SOC, incidents, threat intelligence, exposure, identity, websites and budget. Each says what it changes.
   - **Review the plan.** Every schedule, why it exists, and what it costs per month. Untick anything you don't want.
   - **Apply.** Start in dry run (decisions logged, nothing started), then switch to live when the customer is ready.

Perception must already be set up in the tenant; step 3 says so if it is not. The Recon, Risk Reduction and web app agents also need [a few steps by hand](../docs/PERMISSIONS.md#steps-nobody-can-do-for-you).

**Before the day:** strict tenants block some of this. [Ask your Azure and Entra teams first](../docs/PERMISSIONS.md#ask-your-azure-and-entra-teams-first).

### Names

Leave the name fields empty and every resource gets an automatic name: `namePrefix`, what it is, and six characters that belong to your resource group (`pcockpit-app-a1b2c3`).

**To follow your company's convention,** change `namePrefix`, or fill in any of the names yourself. The ones you leave empty stay automatic.

| Field in the form | What it names | Longest | Allowed |
|---|---|---|---|
| `namePrefix` | The start of every automatic name | 20 | Lowercase letters, digits, hyphens |
| `containerAppName` | The container app, and the first part of the cockpit's address | 32 | Lowercase letters, digits, hyphens. Starts with a letter |
| `environmentName` | Container Apps environment | 32 | Letters, digits, hyphens. Starts with a letter |
| `keyVaultName` | Key Vault | 24 | Letters, digits, hyphens. Starts with a letter. **Unique in the world** |
| `storageAccountName` | Storage account | 24 | Lowercase letters and digits only. **Unique in the world** |
| `identityName` | Managed identity | 64 | Letters, digits, `-` `_` |
| `logsName` | Log Analytics workspace | 63 | Letters, digits, hyphens |
| `networkName` | Virtual network | 64 | Letters, digits, `-` `_` `.` |
| `storageEndpointName`, `keyVaultEndpointName` | The two private endpoints. Their network cards get the same name with `-nic` | 64 | Letters, digits, `-` `_` `.` |
| `managedGroupName` | The second resource group, which Azure creates for the environment. It must not exist yet | 90 | Letters, digits, `-` `_` `.` `(` `)` |
| `appRegistrationName` | The app registration in Entra | 120 | Anything |

**Names are corrected, not refused.** Capitals become small where Azure wants that, spaces and other separators become hyphens, characters Azure doesn't allow are left out, and a name that has to start with a letter gets one (`Contoso_PROD--Cockpit!` becomes `contoso-prod-cockpit`). A name that can't be saved, or that contains a word Azure keeps for itself (Microsoft, Windows), becomes the automatic one. **The deployment's Outputs tab lists the names it used.**

**Choose with care:** names can't be changed later. If a Key Vault or storage name is already taken, the deployment stops and says so. A deleted Key Vault keeps its name for 30 days, so give the vault a new name when you try again.

The two private DNS zones have names that Azure prescribes.

### When a deployment fails

**Always try again in a new resource group,** then delete the old one. Automatic names come from the resource group's name, and a deleted Key Vault keeps its name for 30 days, so a retry in a group you deleted fails. If you chose the Key Vault's name yourself, choose another one.

**At the Container Apps environment** (`...SubscriptionNotRegisteredForFeature`), or **the container app stays "In progress"** for more than 15 minutes: the subscription is new or locked down. In [Cloud Shell](https://shell.azure.com) (Bash), run this once, let it finish, then deploy into a new resource group:
```bash
git clone https://github.com/ohomaidi/perception-cockpit && cd perception-cockpit && ./deploy/prepare-subscription.sh <subscription-id>
```

**Never deploy over a cockpit that works.** It would reset the cockpit's identity while sign-in stays on, and nobody could get in. Change settings on the container app instead, and install new versions from **Updates**.

**If the tenant blocks device-code sign-in** (some Conditional Access policies do), an admin opens **My tenant blocks device-code sign-in** on the cockpit's first page. It shows the three lines to run in Cloud Shell, and takes the client ID and secret they print:
```bash
git clone https://github.com/ohomaidi/perception-cockpit && cd perception-cockpit
./deploy/register-app.sh
./deploy/register-app.sh --add-redirects <client-id> <cockpitUrl>
```
The cockpit checks them against the tenant before using them.

### Reachable only from your network

Leave **internalOnly** at false unless your network team is ready. With true, the cockpit gets its own closed network, and its address opens for nobody until they:
1. peer that network (`<prefix>-vnet-…`, or the name you gave it) with yours. Its range is 10.61.0.0/16 unless you change it in the form,
2. create a private DNS zone named after the environment's default domain, with a `*` record that points at the environment's static IP, and link it to your network.

The first page can't be finished before that, and the setting can't be changed later. Simpler: leave it false, and once the cockpit works, limit the container app's **Ingress** to your IP ranges.

## Who can sign in, and what they can do

Anyone in the customer tenant can reach the sign-in page, but only people with a role get in:

- **Viewer** reads everything.
- **Analyst** also starts agents, settles to-do steps and dismisses cards.
- **Admin** also changes the schedule and budget, goes live, runs setup, installs updates and decides who has access.

The admin who creates the app registration on the first page is the cockpit's first admin. (With `register-app.sh`, that page asks for the first admin's sign-in name; left empty, the first person to sign in becomes admin.) They add others on the **People** page. Anyone else who signs in sees a page saying they need access, and shows up under **Waiting for access**, on People and on the admin's Today. The People page can also let everyone in the tenant in as a viewer.

Turning someone off works from their next click. The **Activity** tab keeps who did what: runs, schedule and budget changes, going live, setup, to-do steps, access. The cockpit always keeps at least one admin.

**A cockpit role gives no Microsoft role.** Making someone an Admin here doesn't make them an admin in Entra, Defender or Azure, and it doesn't need to:

| In the cockpit | Microsoft role the person needs |
|---|---|
| Everything a Viewer or Analyst does, including starting agents | None. Agents run under the account that is connected to Perception |
| Schedule, budget, going live, people | None |
| Installing updates | None. The cockpit's own identity does it, with Container Apps Contributor on its own app |
| Setup → **Grant admin consent** | Global Administrator or Privileged Role Administrator |
| Setup → **Sign in to Perception** | Security Administrator, permanent, on an account that can run Perception |
| Setup → **Sign in and fix** | Global Administrator, or Security Administrator plus Groups Administrator |
| Opening the links to Defender | Their own access there, for example Security Reader |

The **People** page shows this next to the role you choose. Someone who signs in without a role sees a page that says so, which roles exist and whom to ask.

**Roles from Entra.** To manage access in Entra instead, open **Enterprise applications → Perception Cockpit → Users and groups** and assign Cockpit Admin, Cockpit Analyst or Cockpit Viewer (to a group, if the tenant has Entra ID P1). A role from Entra wins over the People page and changes at the person's next sign-in; an admin can still turn them off in the cockpit at once. Cockpits whose app registration is older than these roles get them by running `deploy/register-app.sh` again or adding them under **App roles**.

**Locked out?** Name an admin on the container app. This always works, and also overrides the People page:
```bash
az containerapp update -g <rg> -n <app> --set-env-vars COCKPIT_ADMINS=<sign-in name>
```
Use the name the person signs in to Microsoft with (user principal name, which can differ from their mail address) or their Entra object ID.

With Cloudflare Access in front instead of Entra (`signIn` = `cloudflareAccess`), the first person to open the cockpit becomes admin unless `COCKPIT_ADMINS` is set, and new people need to be allowed in the Cloudflare Access policy as well as on the People page.

## Updating

The cockpit looks for a new version every six hours. When there is one, the bottom of the menu says **Update ready** and admins get a card on **Today**.

1. Open **Updates** (the version number at the bottom of the menu). It shows what is new.
2. An **Admin** clicks **Install**. The page follows the update and opens the new version by itself, normally in one to two minutes.

Agents that are working carry on, because they run in Perception. Data and settings stay. During the switch, scheduled runs and changes wait, so nothing starts twice or gets lost. If the new version does not start within ten minutes, the cockpit goes back to the one it was running and says why.

**Two permissions are needed**, and the page says which one is missing:

| Message | Who is missing what | Fix |
|---|---|---|
| **You don't have permission to install updates** | You are a Viewer or an Analyst in the cockpit | Ask one of the admins it names, or have them make you an Admin on **People** |
| **The cockpit doesn't have permission to update itself in Azure** | The cockpit's managed identity has lost its role on the container app | An Owner of the resource group runs the command on the page, waits five minutes, and you try again |
| **An Azure policy blocked the update** | Your organisation's Azure Policy | Have the policy's owner allow images from `ghcr.io` for this app |
| **The cockpit is locked in Azure** | A lock on the app or the resource group | Remove the lock, update, and put it back |

Looking for versions needs outbound access to `github.com` and `release-assets.githubusercontent.com`. Nothing about your tenant is sent. **Activity** on the People page keeps who started each update, and who was refused.

**From a version without the Updates page,** or by hand at any time, someone with Contributor on the resource group runs:
```bash
az containerapp update -g <rg> -n <app> --image ghcr.io/ohomaidi/perception-cockpit:1.0.2
```

**Releasing a version** (maintainers): add an entry at the top of `cockpit/releases.json` and push to `main`. The workflow tests it, builds the image, and only then publishes the release that cockpits look for. A push without a new entry builds an image named after its commit and reaches nobody.

## Changing the template

`azuredeploy.json` is generated by `deploy/build_template.py`. Edit the Python, then run `python3 deploy/build_template.py`.
