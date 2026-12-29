# Security of the Azure deployment

For the people who have to approve it. It says how the cockpit is protected, what it can and can't do, and where the limits are.

**In short**

- It runs in **your** Azure subscription. The authors have no access to it, and it sends them nothing.
- Every page and API needs a Microsoft Entra sign-in from your tenant **and** a role in the cockpit. New people have no access until an admin gives it.
- As an app, it can only **read** from Defender and Entra. It starts Perception runs as the person who signed in.
- The secrets vault and the storage have no public access.
- It starts in dry run, and automatic runs stop at your daily limit and monthly budget.

Jump to: [Questions you may be asked](#questions-you-may-be-asked) · [What it can and cannot do](#what-it-can-and-cannot-do) · [Known limits](#known-limits) · [Hardening checklist](#hardening-checklist)

## How it is built

```mermaid
flowchart LR
  U[Your people] -->|HTTPS, Entra sign-in| A
  subgraph S[Your subscription, one resource group]
    A[Container App: the cockpit]
    subgraph P[Private network]
      K[Key Vault]
      F[File share: database copies]
    end
    A -->|private endpoint| K
    A -->|private endpoint| F
  end
  A -->|HTTPS| M[Microsoft: Entra, Graph, Perception, Azure]
  A -->|HTTPS, looks for new versions| G[GitHub]
```

| Layer | What protects it |
|---|---|
| **Network** | HTTPS only, TLS 1.2 or 1.3. Key Vault and storage have public access turned off and are reached through private endpoints. The cockpit itself can be private too: set **internalOnly** to true when you deploy |
| **Sign-in** | Azure's built-in authentication, for your tenant only. It runs in front of the app, so a request without a sign-in never reaches a page or an API. Only `/api/health` is open. It shows whether the cockpit is running, and no incident or account data |
| **Roles** | Viewer, Analyst and Admin, checked by the server on every request. A new route is closed to everyone but admins until someone lists it. An automatic test tries every route with every role before a version is published |
| **Secrets** | The app secret and the Perception sign-in are in Key Vault, with purge protection. They are never shown in the app, written to a log or put in a setup export |
| **Azure identity** | A managed identity, so there is no Azure password. Its two roles reach the cockpit's own container app and vault, nothing else |
| **Data** | Stored in the region you choose, encrypted at rest by Azure |
| **Browser** | Only the cockpit's own scripts can run, other sites can't embed it, and changes are accepted only from its own pages |
| **Code** | Open for review. The server is plain Python with no third-party packages. The Live view uses two libraries, three.js and GSAP, that ship with it and are never downloaded from elsewhere |

## Questions you may be asked

### Access

**Can someone on the internet open it?**
They can reach the address and get Microsoft's sign-in page. Without an account in your tenant they get no further, and without a role they see only a page that says to ask an admin. To keep it to your own network, limit the container app's ingress to your IP ranges, or deploy with **internalOnly**. [internalOnly needs network work first](../deploy/README.md#reachable-only-from-your-network), and can't be changed later.

**Do MFA and Conditional Access apply?**
Yes. The cockpit is an app in your Entra tenant, so your policies apply at sign-in. You can also target **Perception Cockpit** with a policy of its own, for example MFA and a compliant device.

**Can someone fake who they are?**
The cockpit reads identity only from the headers Azure's sign-in adds. Azure doesn't let outside requests set those headers. The cockpit also refuses malformed requests that could smuggle a second one past the sign-in.

**What happens when someone leaves?**
Turn them off on **People** and it works from their next click. Disabling the account in Entra stops new sign-ins, but a browser that is already signed in can stay so until its session ends. Do both.

**What about the minutes between deployment and the first sign-in?**
The setup page is open then, because sign-in doesn't exist yet. There is no data to see. Nobody outside your tenant can finish it. Inside your tenant, someone who has the address and may register apps could finish it before you and become its first admin. They would still see no data until a Global Administrator approves the app. So finish it right after deploying, don't share the address before that, and only enter a sign-in code you started yourself.

### Permissions

**Why does it need a Global Administrator?**
Once, for about five minutes, to create the app registration and approve its permissions. That sign-in is used for those steps only and is not stored. [Every permission](PERMISSIONS.md#2-what-the-cockpits-app-registration-gets)

**Whose rights do the agents run under?**
Each Perception agent has its own identity and rights, set in Defender. The cockpit starts runs as one named person, because Perception doesn't accept an app on its own. The **Activity** tab shows who really clicked.

**Can a Viewer see more than they could in Defender?**
Yes, possibly. Everyone in the cockpit sees what the connected account can see. Give roles with that in mind.

### Data

**What does it store?**
Copies of incidents, agent reports, to-do steps (with who went ahead with a risky one, and why), the schedule, people's names and roles, and the activity log. All of it stays in your subscription. Reports can hold names, addresses and device names.

**Where does data go?**
Only to the Microsoft services in the table below. GitHub is asked for the latest version number, without saying who asks. There is no telemetry.

| The cockpit connects to | For |
|---|---|
| `login.microsoftonline.com`, `graph.microsoft.com` | Sign-in, incidents, agent roles, threat intelligence |
| `perception.microsoft.com`, `api.securitycopilot.microsoft.com` | Running Perception |
| `management.azure.com` | Its own container app, and your subscriptions if you allow it |
| `www.microsoft.com` | Microsoft's public security blog |
| `github.com`, `release-assets.githubusercontent.com` | The latest version number |

Azure itself also downloads the cockpit's image from `ghcr.io`.

**Is it encrypted?**
At rest, yes: Key Vault, the file share and the logs, by Azure. In transit, everything uses HTTPS except the link to the file share. [Known limits](#known-limits)

### The agents and AI

**Can a malicious email or incident title attack the cockpit?**
Incident and report text is always shown as text, never run. We tested this by adding hostile code to the text on every screen, in every theme. If a mistake ever let some through, the browser would still refuse to run it.

**Can it take action on our systems?**
The cockpit itself has no button to isolate a device, disable a user or delete mail. It starts Perception playbooks and shows the results. What an agent may do is decided by that agent's rights in Defender.

**Can it stop someone from isolating the wrong machine?**
No. A to-do step warns, and before a risky one it asks for a check and a reason. But people act in Defender, and Defender doesn't know about that check. To rule an action out on a device, use Defender's own [selective response actions](https://learn.microsoft.com/en-us/defender-endpoint/restrict-response-actions-high-value-assets).

**Can it run up a bill?**
Automatic runs stop at the daily limit and at the monthly budget. The budget counts Microsoft's typical price for each agent, and a run only starts when its own price still fits. That is an estimate, not your invoice: a large incident or estate can cost several times more. Set a budget alert in Azure as well. People can still start runs after the budget is used, and runs started in Defender can't be stopped from here.

### Updates and code

**Can the authors push code into our environment?**
No. A cockpit stays on its version until one of your admins presses **Install**. If the new version doesn't start, the old one comes back.

**What if the project's GitHub account is compromised?**
Nothing changes in your cockpit by itself, but a bad version could be offered as an update. If that worries you, review the code, copy the image to your own registry and deploy from there with the **containerImage** setting. **Install** then refuses, and you update by hand.

**How do we remove it?**
Delete the resource group and the app registration. [Removing the cockpit](PERMISSIONS.md#removing-the-cockpit)

## What it can and cannot do

| It can | It cannot |
|---|---|
| Read incidents, agent roles, group members, basic user names, threat intelligence and how critical assets are | Change or close incidents |
| Count sign-ins and connections for the assets of a to-do step, when someone opens it | Show who was behind them. It asks Defender for the numbers only |
| Start Perception runs as the connected person | Do more than that person and the agent are both allowed to do |
| Add missing permissions to agents' Defender roles, only when an admin signs in to do it | Remove roles, permissions or group members |
| Change its own container app: sign-in, settings, version | Change its network, storage or any other Azure resource. It lists your subscriptions only if you give it Reader |

## Known limits

Better that you hear these from us.

| Limit | What it means | What to do |
|---|---|---|
| **The address is public by default** | Anyone can reach the sign-in page | Limit the container app's ingress to your IP ranges, or deploy with **internalOnly** once [its network is ready](../deploy/README.md#reachable-only-from-your-network) |
| **The Perception sign-in is valuable** | It is kept in Key Vault and renews itself. Together with the app secret, it could also be used for the two write permissions below | Use a dedicated, monitored account. After **Sign in and fix**, remove `RoleManagement.ReadWrite.Defender` and `GroupMember.ReadWrite.All` from the app. You approve them again if you ever need the fix |
| **It can change its own container app** | Someone who took over the cockpit could change its settings, including its sign-in. Nothing else in Azure | You can remove the role after setup, but then updates are done by hand. Cockpits from version 1.0.1 or earlier have a wider role: [narrow it](PERMISSIONS.md#5-azure) |
| **Azure administrators can read the app secret** | Anyone with a role such as Contributor or Container Apps Operator on the app can list its secrets | Keep that group small, and use Privileged Identity Management |
| **The app secret lasts two years** | It doesn't rotate by itself | [Replace it](PERMISSIONS.md#what-is-stored-and-where) as often as your policy says |
| **Traffic to the file share isn't encrypted** | Container Apps doesn't support encryption in transit for this type of share. The traffic stays inside the private network | Accept it, or don't deploy |
| **The activity log stays in the cockpit** | It is not sent to Sentinel. Nobody can edit it in the app, but an Azure administrator with access to the storage could | Keep Azure's own activity log and Entra's sign-in logs as well |
| **The container runs as root** | Inside its own container only | Accept it, or build your own image |
| **Images aren't signed** | You trust the GitHub project that publishes them | Use your own registry, as described above |
| **One copy runs at a time** | An outage or restart stops the cockpit for a minute or more. Perception and Defender carry on. The database is copied every five minutes, so up to five minutes of changes can be lost | |
| **No certification** | It is an open project, not a Microsoft product. No outside company has audited or penetration-tested it | Run your own review first. The code is here |

## Hardening checklist

**When you deploy**
- [ ] Use a new, empty resource group, and give few people access to it
- [ ] Limit the container app's ingress to your IP ranges if everyone who needs it is on your network or VPN
- [ ] Finish the first page straight away, before you share the address

**Right after setup**
- [ ] Target **Perception Cockpit** with a Conditional Access policy: MFA and a compliant device
- [ ] Connect Perception with a dedicated account
- [ ] Remove the two write permissions once **Sign in and fix** is done
- [ ] Leave **Everyone else who signs in** at **No access**
- [ ] Stay in dry run until you have checked the schedule, then set the budget and the daily limit

**From then on**
- [ ] Review **People** and **Activity** every month
- [ ] Turn on diagnostic logs for the Key Vault and send them to Sentinel
- [ ] Send the cockpit's outbound traffic through your firewall, if your policy asks for it. Allow the addresses above and `ghcr.io`
- [ ] Put the app secret's expiry date in a calendar
- [ ] Install updates

## Where to check for yourself

| Claim | File |
|---|---|
| What gets deployed, and every Azure role | [`deploy/build_template.py`](../deploy/build_template.py) |
| Which role each page and API needs | [`cockpit/access.py`](../cockpit/access.py), tested by [`tests/test_access.py`](../tests/test_access.py) |
| What it asks Defender about your assets | [`cockpit/assets.py`](../cockpit/assets.py), tested by [`tests/test_todo.py`](../tests/test_todo.py) |
| Which permissions it asks for, and what happens to the admin sign-in | [`cockpit/bootstrap.py`](../cockpit/bootstrap.py) |
| Where the Perception sign-in is kept | [`cockpit/secret_store.py`](../cockpit/secret_store.py) |
| Limits on automatic runs | [`cockpit/actions.py`](../cockpit/actions.py), tested by [`tests/test_clock.py`](../tests/test_clock.py) |
| How a version is installed | [`cockpit/updates.py`](../cockpit/updates.py) |

Microsoft's pages behind the Azure statements: [sign-in](https://learn.microsoft.com/en-us/azure/container-apps/authentication) · [HTTPS](https://learn.microsoft.com/en-us/azure/container-apps/ingress-overview) · [secrets](https://learn.microsoft.com/en-us/azure/container-apps/manage-secrets) · [storage](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts) · [refresh tokens](https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens) · [Conditional Access](https://learn.microsoft.com/en-us/entra/identity/conditional-access/concept-conditional-access-cloud-apps) · [firewall](https://learn.microsoft.com/en-us/azure/container-apps/user-defined-routes)
