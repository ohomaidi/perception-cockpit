# Perception Cockpit

**See your security agents work. Know what needs you. Leave the rest to the schedule.**

A cockpit for Microsoft Perception, the team of AI security agents in Microsoft Defender. It runs the agents for you, picks up incidents nobody has taken, and turns their reports into a short list of things to do.

![The Live view: every agent, incident and hand-off, moving as it happens](docs/images/live.gif)

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2Fohomaidi%2Fperception-cockpit%2Fmain%2Fdeploy%2Fazuredeploy.json)

[Security](docs/SECURITY.md) · [Permissions and prerequisites](docs/PERMISSIONS.md) · [Deployment guide](deploy/README.md) · [First-run checklist](deploy/TEST_RUNBOOK.md) · [Setup questions](QUESTIONNAIRE.md)

## What you get

### Start the day with what needs you

Confirmed threats, incidents without an agent, and what the agents are working on now.

![Today](docs/images/today.jpg)

### Read a verdict, not a transcript

Each report opens with the answer and what to do about it. Critical steps carry a red **!**, asset names are blue, and crown jewels stand out.

![A briefing on one incident](docs/images/briefing.jpg)

### One to-do list for every team

Steps from all the reports, most urgent first. A step that several reports give for the same incident is shown once. Filter by the team that owns them.

Open a step to see what you have to decide, which assets it touches, how critical and how busy each one is, and how to do it and undo it. Before a step that could stop something important, such as isolating a busy domain controller, the page asks you to stop and check: three checks, the name of the asset and a reason, which is kept in the activity log.

![To do](docs/images/todo.jpg)

### Put the agents on a schedule, within a budget

Answer 11 questions about your SOC and the cockpit suggests what to run and when. New incidents can get an agent by themselves. Automatic runs stop at your daily limit and monthly budget.

![Schedule](docs/images/schedule.jpg)

### Show what it was worth

Incidents covered, threats confirmed, response times and hours of analyst work, ready to export as a PDF.

![Weekly summary](docs/images/weekly.jpg)

### Put it on the wall

The Live view comes in four themes with the same information. Prefer rows and numbers? **Data view** shows it all as a table.

| Hologram | Heist City |
|---|---|
| ![Hologram theme](docs/images/theme-holo.jpg) | ![Heist City theme](docs/images/theme-heist.jpg) |
| **Blocks** | **Radar** |
| ![Blocks theme](docs/images/theme-blocks.jpg) | ![Radar theme](docs/images/theme-radar.jpg) |

### In the dark or in the light

The switch in the top bar changes the whole cockpit, Live view included. Each person's browser remembers their choice.

![Today in light mode](docs/images/today-light.jpg)

<details>
<summary><b>More screenshots:</b> Results, Data view, People</summary>

![Results](docs/images/results.jpg)
![Data view](docs/images/data-view.jpg)
![People](docs/images/people.jpg)
</details>

*Contoso, its people and its incidents are made up.*

## Deploy to your tenant

**Before you click,** make sure Perception already works in the tenant, and that you have:

| Who | For |
|---|---|
| **Owner** on an Azure subscription | The deployment |
| **Global Administrator**, about 5 minutes | Creating the cockpit's app and approving its permissions |
| **Security Administrator** who can run Perception | Signing in once. Every agent run starts under this account |

1. Click **Deploy to Azure**. Pick a subscription, a new resource group and a region, then **Review + create**. It takes 10 to 15 minutes.
2. Open **cockpitUrl** from the deployment's **Outputs**.
3. Sign in once as an admin. The cockpit creates its app, approves its permissions and turns on sign-in.
4. Follow the setup wizard: connect Perception, answer the questions, review the schedule. Start in dry run, where nothing really starts, and go live when you're happy.

**Which permissions does it get?** Read-only access to incidents, agent roles and threat intelligence, plus permission to run Perception as the person who signed in. Every one of them, and what breaks without it: [Permissions and prerequisites](docs/PERMISSIONS.md).

**How does it stay up to date?** The cockpit looks for new versions and says when one is ready. An admin installs it from the **Updates** page in one to two minutes. If it does not start, the cockpit goes back to the version it was running. [Updating](deploy/README.md#updating)

## Security

How the Azure deployment is protected. The full version, with answers to the questions a security team asks: [Security of the Azure deployment](docs/SECURITY.md).

- **Your subscription, your data.** Everything runs in one resource group you own, in the region you choose. The authors have no access, and there is no telemetry.
- **Two locks on every page and API.** A Microsoft Entra sign-in from your tenant, with your MFA and Conditional Access policies, and then a role in the cockpit. New people have no access until an admin gives it.
- **No public access to secrets or storage.** Key Vault and the file share are reached through private endpoints. The cockpit's own address can be private too, if you choose that when you deploy.
- **Read-only as an app.** It reads incidents, agent roles and threat intelligence. It can't change or close an incident, isolate a device or disable a user.
- **Agents keep their own rights.** The cockpit starts Perception runs as the one person who connected it, and each agent can do only what Defender allows it.
- **No stored admin passwords or sign-ins.** The one-time admin sign-ins are used and forgotten. Azure access uses a managed identity, limited to the cockpit's own resource group and vault.
- **Spending limits.** It starts in dry run. Automatic runs stop at a daily limit and a monthly budget.
- **Hostile text stays text.** Code hidden in an incident or a report is shown, never run.
- **No silent updates.** A new version is installed only when your admin presses **Install**, and the old one comes back if it doesn't start.
- **A record of who did what.** Runs, schedule changes, access and updates are in the activity log.

**Limits you should know:** the sign-in page is on the internet unless you deploy privately, everyone in the cockpit sees what the connected account can see, and no outside company has audited the project. [All known limits, and what to do about each](docs/SECURITY.md#known-limits)

## Run locally
```bash
az login --tenant <tenant-id>          # an account that can run Perception
cp .env.example .env                    # tenant ID, app client ID and secret (chmod 600)
python3 run.py                          # http://127.0.0.1:8787: the app; the setup wizard on first run (quick path ~5 minutes)
python3 run.py --once                   # one poll, print agent states, exit
```

## How it works
| Part | File | What it does |
|---|---|---|
| App | web/app.html, cockpit/app_api.py | Today (what needs you, what's running, what's next), Results, To do, Schedule, and Run an agent. The home page |
| To-do steps | cockpit/risk.py, cockpit/step_guides.json, cockpit/assets.py | The page of one step: what kind of action its title asks for, what to say about it, which assets it is about, how critical (Defender's ratings) and how busy they are (counts from Defender's hunting data), and the warning that follows. The texts are in step_guides.json. Checked by tests/test_todo.py |
| Briefings | cockpit/briefing.py | Turns Perception's markdown reports into a briefing: verdict, what to do (with owner), findings, risks, drafted detections with a Detection Wizard link, and the full reports formatted |
| Live view | web/show.html at /live | The 3D show for wall screens and demos |
| Setup wizard | web/setup.html, cockpit/setup_api.py | Connection checks, admin consent, Perception sign-in, agent-permission fix, the questionnaire, plan review, apply |
| Questionnaire | cockpit/onboarding/questionnaire.json, [QUESTIONNAIRE.md](QUESTIONNAIRE.md) | The setup questions; each says what it changes |
| Schedule | web/core/schedule-editor.js (in the app and the wizard), cockpit/schedule.py, cockpit/schedule_api.py | One card per Perception playbook: on or off, when it runs, what it runs on (rotated), status (ready, needs input, needs setup). Used in the wizard's review step and at /schedule afterwards. Inputs follow each playbook's Perception contract; guidance comes from the Perception docs |
| Answers | cockpit/presets.py | Cleans up the answers (older ones included) and writes QUESTIONNAIRE.md. cockpit/schedule.py turns them into the schedule: sized to the people who review the output, fitted to the budget, each with a reason. Checked by tests/test_schedule.py |
| Scheduler | cockpit/scheduler.py | Runs the plan; resolves inputs (subscription, identity, website, newest intelligence article, actor rotation) |
| Watchdog | cockpit/watchdog.py | Graph incidents every 60 s; starts Investigate attack on uncovered incidents by severity, business hours, crown jewels and exclusions |
| Actions gate | cockpit/actions.py | Every start goes through it: per-source switches, de-duplication, daily limit, monthly budget, dry run, audit |
| Perception poller | cockpit/collector.py | Sessions, agent runs and messages (incremental); summary and outputs when a session ends |
| Normaliser | cockpit/normalize.py | Messages to events: steps, hand-offs, activity, blocked, needs input; session health |
| Agent permissions | cockpit/onboard.py | Checks each agent's Defender role against its documented permissions and their dependencies; fixes with an admin sign-in; never removes anything |
| Store | cockpit/store.py | SQLite; snapshots to a share in Azure |
| Access | cockpit/access.py | Roles (viewer, analyst, admin), the People page, the activity log, and the list of which role each route needs. Checked by tests/test_access.py |
| Updates | cockpit/updates.py, cockpit/releases.json | Finds new versions, installs one when an admin asks, and goes back if it does not start. Checked by tests/test_updates.py |
| API | cockpit/server.py | /api/state, /api/sessions/<id>, /api/events, /stream (SSE), /replay/<id>, /api/setup, /api/actions |
| Show | web/show.html, web/core/, web/themes/ | Event engine, shared HUD, themes (`holo`, `heist` and `blocks` in 3D, `radar` in 2D). Theme contract in [THEMES.md](THEMES.md) |

## Live view controls
Drag to orbit · click an agent or incident for details · Space play or pause a replay · T next theme · D data view · B briefing · W wall mode · Esc back.

## Identity
Full list: [Permissions and prerequisites](docs/PERMISSIONS.md).

- **Perception:** an admin signs in once in the setup wizard; the cockpit keeps that sign-in renewed (Key Vault in Azure). Locally it can also use the Azure CLI sign-in. App-only does not work for Perception, by design: the Security Copilot API offers Perception.* application roles, but with them the app sees the playbook catalogue only. It lists no sessions, cannot open one, and cannot start one ("Perception request was forbidden"). Sessions belong to people, and Microsoft documents the Perception APIs as delegated only.
- **Defender incidents and roles (Graph):** the app registration's own identity (client credentials).
- **Fixes to agent roles and device access:** a one-time admin sign-in in the wizard; nothing is stored.

## Who can do what
| | Viewer | Analyst | Admin |
|---|---|---|---|
| Read Today, Results, To do, Weekly summary, Schedule, Live view | ✓ | ✓ | ✓ |
| Start agents, settle to-do steps, dismiss cards | | ✓ | ✓ |
| Change the schedule and budget, go live or dry run, setup, people, activity log, install updates | | | ✓ |

The admin who sets the cockpit up is its first admin and adds others on the **People** page. Anyone else who signs in has no access until an admin allows them. Details, including roles from Entra: [deploy/README.md](deploy/README.md#who-can-sign-in-and-what-they-can-do). On a laptop there is no sign-in, and whoever uses it is an admin.

## Safety
Automation starts in dry run: every decision is logged, nothing is started. Live runs stop at the daily limit and at the monthly budget; people can still start runs after the budget is used. Every request is checked against the person's role, and a new route is closed to everyone but admins until it is listed in cockpit/access.py. Who started a run, changed the schedule or gave access is kept in the activity log.
