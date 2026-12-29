# Setup questions

Generated from `cockpit/onboarding/questionnaire.json` by `python3 -m cockpit.presets --docs`. Quick setup asks the ones marked ★; Detailed setup asks them all. The answers give a suggested schedule, which the customer reviews and can change before anything runs.

## Account

*How this deployment is named on the cockpit and in reports.*

1. ★ **Organisation name shown on the cockpit.** → The name on the cockpit and in reports. Not the schedule.
2. **Subtitle (for example the SOC or unit name).** → The line under the name on the cockpit. Not the schedule.

## Your SOC and how it works

*Sets the clock and the pace: when runs happen, and how many your people can keep up with.*

3. ★ **Which time zone does your SOC work in?** Options: Asia/Dubai (GST, UTC+4) / Asia/Riyadh (UTC+3) / Europe/London / UTC. Pick UTC if yours is not listed. → The clock every scheduled time follows.
4. ★ **What is your working week?** Options: Mon-Fri / Sun-Thu / Mon-Sat / 7 days. → The days scheduled runs happen, and when after-hours rules apply.
5. ★ **How is the SOC staffed?** Options: 24x7 in-house / 24x7 with an MSSP / Business hours only / Follow the sun. → Whether shift handovers are marked on the Live view. Not the schedule.
6. **Business hours (start and end).** → Scheduled runs start in the morning from your opening time. Also sets when after-hours rules apply.
7. **Shift handover times (24x7 SOCs).** → The handover marks on the Live view. Not the schedule.
8. ★ **How many people review the results in each role?** → How often each kind of run happens, so your people can keep up with the results. With 0 in a role, its runs switch off or slow down.
9. ★ **Which sector are you in?** Options: Government / Financial services / Energy and utilities / Aviation and transport / Healthcare / Telecom / Education / Other. → Which threat actors are suggested for you.

## Budget

*Microsoft bills Perception for each agent outcome.*

10. ★ **Monthly budget for Perception.** Leave empty for no limit. Counted at Microsoft's typical prices: about $6 for an investigation, $64 to $95 for a posture, detection or attack-path report, and about $237 for Protect against a threat, which uses four agents. → The size of the whole schedule. It is a hard limit: when the month's budget is used, automatic runs stop until next month. People can still start runs by hand.

## Incidents

*Decides which incidents an agent investigates when no one has picked them up.*

11. ★ **How many incidents per day?** Options: <5 / 5-20 / 20-100 / 100+. → Which severities get an agent automatically, the daily limit, and the cost estimate.
12. **Which incident severities should an agent pick up automatically?** Options: High / Medium / Low / Informational. Leave empty to derive it from your volumes. → Which incidents get an agent automatically during business hours. The others wait: those covered outside business hours start when you close.
13. **Within how many minutes should every new incident get a first look?** Options: 15 / 30 / 60 / 240. → How long an incident waits for a person before an agent takes it: half your target, between 5 and 30 minutes. An incident assigned to a person in Defender is left to them, unless it names a crown jewel.
14. **Outside business hours, what should agents do?** Options: Same as daytime / Investigate everything medium and above / Wait until business hours. → Which incidents get an agent at night and on days off.
15. **Crown jewels: devices, users, apps or tags that always get an investigation, whatever the severity.** → Incidents that mention these in the title or tags, or that involve these devices, users or apps, are always investigated, at any hour and any severity.
16. **Labs or test assets agents should ignore.** → Incidents that mention these in the title or tags, or that only involve these devices, are never investigated automatically. Whole words count; lab* matches any name that starts with lab.

## Threat intelligence and detections

*Decides which threats the agents chase, and how many new detections your engineers can absorb.*

17. ★ **Which threat actors do you monitor or track?** Names as in Defender Threat Intelligence, for example Mint Sandstorm. → What 'Protect against a threat' runs on, one after the other.
18. ★ **Add actors commonly targeting your sector?** → Adds your sector's usual actors to that list.
19. **Malware or tools you specifically track.** → Adds these to the same list.
20. **Should agents check the newest actively exploited vulnerability?** Options: Actively exploited critical CVEs / None. → Adds the newest actively exploited vulnerability to the same list.
21. **How often should new intelligence be analysed?** Options: Daily / Twice a week / Weekly. Leave empty to derive from your number of TI analysts. → How often 'Extract threat intelligence' runs.
22. **How many detection proposals can one engineer properly review per week?** → How many times a week 'Protect against a threat' runs.

## Exposure and attack surface

*Decides where Recon maps attack paths and how often posture is re-prioritised.*

23. ★ **Azure subscriptions in scope.** The wizard can list them for you. → Switches on 'Identify attack paths', critical subscriptions first. With none listed, it stays off.
24. **How often should posture be re-prioritised?** Options: Daily / Weekly / Every two weeks. Leave empty to derive from your exposure team. → How often 'Plan for posture remediation' runs.

## Identity

*Decides which identities are assessed, and how often.*

25. **Managed identities to assess (high privilege first).** Not sure? Leave it empty. On the next step and on the Schedule page, Harden identities can list them for you. → Switches on 'Assess identity risks'. With none listed, it stays off.
26. **How many identity findings can one engineer act on per week?** → How many times a week 'Assess identity risks' runs.
27. **Is a Conditional Access or MFA rollout in progress?** → Runs 'Reduce credential phishing risk' every week instead of once a month.

## Websites

*Decides which sites are tested, when, and how much the agent may do on its own.*

28. **Which websites do you protect?** Only domains verified in Perception can be tested. → Switches on website testing. Critical and staging sites are tested weekly, others monthly. Sites not verified are skipped.
29. **Find only, or find and fix?** Options: Find only (Run web pen test) / Find and fix (Protect web app). Paths to avoid and autonomous testing can only be set for Find only. → Which playbook tests your sites: 'Run web pen test' (find only) or 'Protect web app' (find and propose fixes).
30. **Approved test windows (day and time range).** One per line, for example Tue 20:00-23:00. → The only days and times website tests start.
31. **Paths or subdomains never to test.** → What the pen test is told to stay away from.
32. **May the pen test agent act without approving each step?** Options: No, approve each action / Staging only / Yes. → Whether the pen test waits for approval at each important step.

## Cockpit

*How the cockpit itself is shown.*

33. **Theme.** Options: Hologram / Radar / Heist City / Blocks. → How the Live view looks for people who have not picked a theme. Not the schedule.
