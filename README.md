# Perception Cockpit

A live, animated command view over Microsoft Perception, the multi-agent SOC in Microsoft Defender. Two jobs:

1. **Make Perception actually used.** A setup questionnaire turns a customer's SOC, alert volumes, threats, estate and budget into schedules for Perception's built-in playbooks. A watchdog starts an investigation on any incident no agent has picked up.
2. **Show what the agents are doing.** A 3D (or 2D) show of every agent, hand-off and finding, with replay, briefings and a wall mode, so no one has to open the portal to know where things stand.

Standard-library Python, no dependencies. Runs on a laptop or on Azure Container Apps.

## Deploy to your tenant

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2Fohomaidi%2Fperception-cockpit%2Fmain%2Fdeploy%2Fazuredeploy.json)

Click **Deploy to Azure**, pick a subscription, a new resource group and a region (UAE North keeps data in the UAE), then **Review + create**. When it finishes, open the **cockpitUrl** from the deployment's Outputs. On first visit the cockpit asks one admin to sign in, creates its own app registration with every permission and admin consent, and turns on sign-in. Then the setup wizard starts. Details: [deploy/README.md](deploy/README.md).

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
| API | cockpit/server.py | /api/state, /api/sessions/<id>, /api/events, /stream (SSE), /replay/<id>, /api/setup, /api/actions |
| Show | web/show.html, web/core/, web/themes/ | Event engine, shared HUD, themes (`holo` 3D, `radar` 2D). Theme contract in [THEMES.md](THEMES.md) |

## Show controls
Space play/pause replay · T next theme · M sound · V voice · B brief me · W wall mode · Esc back · drag to orbit · click an agent or incident for details.

## Identity
- **Perception:** an admin signs in once in the setup wizard; the cockpit keeps that sign-in renewed (Key Vault in Azure). Locally it can also use the Azure CLI sign-in. App-only does not work for Perception, by design: the Security Copilot API offers Perception.* application roles, but with them the app sees the playbook catalogue only. It lists no sessions, cannot open one, and cannot start one ("Perception request was forbidden"). Sessions belong to people, and Microsoft documents the Perception APIs as delegated only.
- **Defender incidents and roles (Graph):** the app registration's own identity (client credentials).
- **Fixes to agent roles and device access:** a one-time admin sign-in in the wizard; nothing is stored.

## Who can do what
| | Viewer | Analyst | Admin |
|---|---|---|---|
| Read Today, Results, To do, Weekly summary, Schedule, Live view | ✓ | ✓ | ✓ |
| Start agents, settle to-do steps, dismiss cards | | ✓ | ✓ |
| Change the schedule and budget, go live or dry run, setup, people, activity log | | | ✓ |

The admin who sets the cockpit up is its first admin and adds others on the **People** page. Anyone else who signs in has no access until an admin allows them. Details, including roles from Entra: [deploy/README.md](deploy/README.md#who-can-sign-in-and-what-they-can-do). On a laptop there is no sign-in, and whoever uses it is an admin.

## Safety
Automation starts in dry run: every decision is logged, nothing is started. Live runs stop at the daily limit and at the monthly budget; people can still start runs after the budget is used. Every request is checked against the person's role, and a new route is closed to everyone but admins until it is listed in cockpit/access.py. Who started a run, changed the schedule or gave access is kept in the activity log.
