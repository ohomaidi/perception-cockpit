# Building a cockpit theme

The cockpit has three layers. A theme only touches the last one.

| Layer | Files | Owns |
|---|---|---|
| Event engine | `web/core/engine.js` | data from the collector, agent state, replay and live stream, briefing text. Emits events. Knows nothing about looks |
| Shared HUD | `web/core/hud.js`, `web/core/hud.css` | panels (Incoming, Mission log, Needs you, Findings, Agent focus), transport bar, readers, the notice, boot screen, keys |
| Theme | `web/themes/<id>/theme.js` + `theme.css` | the world in `#stage` and `#labels` and the HUD skin |

Pick a theme with `?theme=<id>`, the picker in the top bar, the **T** key, or `theme_id` in the account profile (`cockpit/profile.json`). Register it in `web/themes/themes.json`.

## Minimum theme

```js
(function () {
  let C, M, U, on, stage, labels;
  window.Cockpit.registerTheme({
    id: 'mytheme', name: 'My theme',
    colorOf: key => '#fff',                                         // colour for an agent key (HUD log dots, focus card)
    init(ctx) { ({ Cockpit: C, M, U, on, stage, labels } = ctx);  // build your world into stage
      on('handoff', p => { /* animate core -> p.to */ });
      on('step', p => { /* show p.text on p.agent */ }); },
    frame(dt, M) { /* draw; read M.agents[k].st for state */ }
  });
})();
```

`theme.css` can override any HUD variable (`--bg --ink --ink2 --ink3 --accent --accent-2 --glass --glass-blur --line --radius --corner --font --mono --needs-bg --needs-line --pp-fg`) and any HUD selector, scoped under `body[data-theme="<id>"]`.

## What the engine gives you

- `M.agents[key]`: `{ key, name, short, team, human, playbook, schedule, slots, st, step, tools, live }`, where `st` is `idle | working | blocked | done`. `M.order` lists the 9 agent keys (the orchestrator is separate).
- `M.state`: the latest `/api/state` (sessions, incidents, counters). `M.profile`: account, time zone, handovers, colours.
- `M.mode` `live | replay`, `M.replay` (clock, speed), `M.mission` (current playbook, title, orchestrator step), `M.focused`, `M.settings` `{ sound, voice, wall }`, `M.fastForward` (true while seeking: skip effects and sound).
- `U`: helpers (`hhmm`, `localHours`, `activeIncidents`, `uncovered`, `headline`, `esc`, `clamp`, `lerp`, `rand`, `reduced` …).
- Actions: `C.focus(key)`, `C.home()`, `C.openIncident(id)`, `C.openSession(id)`, `C.startReplay(id)`, `C.say(text)`.

## Keep out of the way

- **One notice.** The HUD shows the only pop-up, `#note`: top left, at most 320 px wide, gone after ten seconds. A theme may restyle it. It must not add its own banner or cover the middle of the screen.
- **Readable everywhere.** Text needs a contrast of 4.5:1 against what is behind it (3:1 from 24 px). Labels over the scene sit on a plate (`background: rgba(…, .72)`), and nothing is smaller than 11 px.
- **Dark and light.** `web/core/palette.css` holds every colour twice, and `<html data-look="light">` picks the light ones. Use the names (`var(--ink)`, `rgba(var(--a),.18)`), not fixed colours, and check both. In light mode the scene and its labels are inverted with their hues kept, so draw them for dark. A theme with a daylight scene of its own, like `blocks`, opts out in its `theme.css`.
- **No ghost text.** `W.declutter` leaves out a label that has no room. Do not draw it half transparent.

## Events (all carry real Perception data)

| Event | Payload | Meaning |
|---|---|---|
| `enter` | | user entered the Live view |
| `state` | `/api/state` | incidents, sessions or counters refreshed |
| `mode` | `{mode}` | live or replay |
| `mission_start` | `{session, title, playbook, t, mode}` | a session started |
| `reset` | | agents reset for a new mission |
| `agent_state` | `{agent, st}` | an agent changed state |
| `core` | `{energy?, pulse?}` | orchestrator activity level |
| `handoff` | `{from, to, t}` | orchestrator handed work to an agent |
| `step` | `{agent, text, t}` | an agent's own named step (`agent` may be `orchestrator`) |
| `activity` | `{agent, cat, label, count, t}` | a tool call: `hunting intel recon posture reading writing analysing` |
| `blocked` | `{agent, text, hard, t}` | an error; `hard` = access failure (403, Forbidden), else a minor tool denial |
| `needs_input` | `{text, url}` | a session waits for a person |
| `agent_done` | `{agent, durationMs, status, t}` | an agent delivered its report |
| `mission_done` | `{session, health, headline, bullets, url, mode}` | session finished; health `clean issues failed_inside failed` |
| `focus` / `home` | `{agent}` / | user focused an agent / went back |
| `layout` | `{wall}` | wall mode toggled; refit your stage |
| `settings` | `{wall}` | wall mode toggled |
| `frame` | `dt` | every animation frame (also `theme.frame`) |

## Rules

- Never fake activity: every movement maps to one of the events above. Idle means idle.
- Replay must always look like replay (the HUD labels it; do not hide `#mode`).
- Respect `U.reduced` (reduced motion) and `M.fastForward`.
- The Live view is silent: themes make no sound and no speech.
- Game-style themes are styles only: no real game names, logos, characters, music or artwork.
- Labels must stay readable: agent short name at minimum, the human role and step when working.

Reference implementations: `themes/holo` (three.js 3D), `themes/radar` (2D canvas), `themes/heist` and `themes/blocks` (three.js 3D). All four follow one rule: every object is a fact. Each shows every agent's last 10 runs by outcome, its runs this week, open steps and next run; incidents on a 7-day clock coloured by where the agents are on them (`World.layoutIncidents`, `World.agentOf`), linked to the Investigation agent while it works them; the hub's colour as the overall status (`World.tone`); hover explains, click opens. 3D themes use the shared free camera (`World.OrbitCam`) and label declutter (`World.declutter`) in `web/core/world.js`.
