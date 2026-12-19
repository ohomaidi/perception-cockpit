# Onboarding questionnaire

Generated from `cockpit/onboarding/questionnaire.json` (the wizard's source). Answers feed `cockpit/presets.py`, which turns them into a schedule plan of Perception's built-in playbooks for the customer to review before anything runs.

## Your SOC and how it works

*Sets the clock everything else runs on: time zone, working days, shifts and who is available to act on agent output.*

1. **Which time zone does your SOC work in?** Options: Asia/Dubai (GST, UTC+4) / Asia/Riyadh (UTC+3) / Europe/London / UTC / Other. Default: Asia/Dubai (GST, UTC+4). → drives: all schedules; handover times; cockpit clock.
2. **What is your working week?** Options: Mon-Fri / Sun-Thu / Mon-Sat / 7 days. Default: Mon-Fri. → drives: which days proactive playbooks run.
3. **How is the SOC staffed?** Options: 24x7 in-house / 24x7 with an MSSP / Business hours only / Follow the sun. Default: 24x7 in-house. → drives: after-hours automation; handovers.
4. **Business hours (start and end).** Default: 08:00, 17:00. → drives: when proactive work lands; when approvals can be answered.
5. **Shift handover times (24x7 SOCs).** Default: 07:00, 15:00, 23:00. → drives: handover briefs; cockpit dial.
6. **How many people do you have in each role?** Default: L1 SOC analysts 4, L2 incident responders 2, Threat intelligence analysts 1, Detection / security content engineers 1, Cloud exposure analysts 1, Exposure management lead 1, Identity security engineers 1, Web application security testers 1, Remediation engineers / service owners on call 1. → drives: capacity of every schedule: output is sized to what people can review.
7. **Which sector are you in?** Options: Government / Financial services / Energy and utilities / Aviation and transport / Healthcare / Telecom / Education / Other. Default: Government. → drives: suggested threat actors; report wording.
8. **Which frameworks do you report against?** Options: UAE IAS / DESC ISR / ISO 27001 / NIST CSF / PCI DSS / None. Default: UAE IAS. → drives: weekly and monthly summaries.
9. **Languages for briefings and reports.** Options: English / Arabic. Default: English. → drives: spoken briefings; summaries.

## Platform, data and budget

*Agents can only work on data they can reach, and every session spends Security Compute Units (SCU).*

10. **Which Defender workloads and data sources do you have?** Options: Defender for Endpoint / Defender for Identity / Defender for Office 365 / Defender for Cloud Apps / Defender for Cloud / Microsoft Sentinel / Purview DLP / Entra ID P2 / Exposure Management. Default: Defender for Endpoint, Defender for Identity, Defender for Office 365, Defender for Cloud Apps, Defender for Cloud, Entra ID P2. → drives: which alert types are investigated; which playbooks are offered; permission checks.
11. **Do you use Defender for Endpoint device groups?** Options: No / Yes, agents may see all device groups / Yes, agents limited to some device groups. Default: Yes, agents may see all device groups. → drives: device-access check in onboarding.
12. **May agents read your primary Sentinel workspace?** Default: True. → drives: investigation depth; hunting queries.
13. **Monthly budget for Perception (pay-as-you-go SCU).** Default: 3000. → drives: daily session cap; plan trimming.
14. **Keep Perception's own automatic triggers on as well?** Default: False. → drives: watchdog de-duplication.

## Alerts and incidents (reactive)

*Sizes the watchdog that starts an agent on anything no agent has picked up.*

15. **How many incidents per day?** Options: <5 / 5-20 / 20-100 / 100+. Default: 5-20. → drives: which severities are investigated automatically; daily cap.
16. **How many alerts per day?** Options: <50 / 50-500 / 500-2000 / 2000+. Default: 50-500. → drives: per-alert triage on or off; cap.
17. **Where does most of your alert load come from?** Options: Endpoint / Identity / Email and phishing / Cloud workloads / SaaS and OAuth apps / AI workloads / Network / OT. Default: Endpoint, Email and phishing, Identity. → drives: investigation priority order.
18. **User-reported phishing emails per day.** Default: 10. → drives: phishing triage volume.
19. **Which incident severities should an agent pick up automatically?** Options: High / Medium / Low / Informational. Default: derived. → drives: watchdog severities.
20. **Within how many minutes should every new incident get a first look?** Options: 15 / 30 / 60 / 240. Default: 30. → drives: watchdog delay.
21. **Outside business hours, should agents do more?** Options: Same as daytime / Investigate everything medium and above after hours / Agents only recommend, people act in the morning. Default: Investigate everything medium and above after hours. → drives: after-hours watchdog policy.
22. **Crown jewels: devices, users, apps or tags that always get an investigation, whatever the severity.** Default: none. → drives: watchdog override.
23. **Labs or test assets agents should ignore.** Default: none. → drives: watchdog skip list.

## Threat intelligence and detection engineering (proactive)

*Decides which threats the agents chase, and how many new detections your engineers can absorb.*

24. **Which threat actors do you monitor or track?** Default: none. → drives: Protect against a threat, one run per actor in rotation.
25. **Add actors commonly targeting your sector?** Default: True. → drives: actor list.
26. **Malware or tools you specifically track.** Default: none. → drives: Protect against a threat on tool profiles.
27. **Which vulnerabilities should agents assess proactively?** Options: Actively exploited critical CVEs / Only CVEs present in our estate / None. Default: Actively exploited critical CVEs. → drives: Protect against a threat on vulnerability profiles.
28. **Where should new threat intelligence come from?** Options: Defender Threat Intelligence articles / Microsoft Security blog / National CERT advisories / Vendor feeds (URLs below). Default: Defender Threat Intelligence articles, Microsoft Security blog. → drives: Extract threat intelligence / Detect emerging threats inputs.
29. **Extra intelligence feed URLs (RSS).** Default: none. → drives: intelligence input.
30. **How often should new intelligence be analysed?** Options: Daily / Twice a week / Weekly. Default: derived. → drives: Extract threat intelligence / Detect emerging threats cadence.
31. **Where do your detections live?** Options: Defender custom detections / Sentinel analytics rules. Default: Defender custom detections. → drives: Detection Authoring output format.
32. **How many detection proposals can one engineer properly review per week?** Default: 3. → drives: how many actors run per week.
33. **How many rules do you already have against those actors?** Options: None / Some / Mature coverage. Default: Some. → drives: actor order: least covered first.
34. **What happens to new detections?** Options: Proposals only, engineers deploy / Deploy disabled for review / Deploy enabled after approval. Default: Proposals only, engineers deploy. → drives: approval routing; Needs you.

## Exposure and attack surface (proactive)

*Decides where Recon maps attack paths and how often posture is re-prioritised.*

35. **Azure subscriptions in scope.** Default: none. → drives: Identify attack paths, per subscription.
36. **Have you classified critical assets in Exposure Management?** Default: False. → drives: posture ranking quality; onboarding recommendation.
37. **How often should posture be re-prioritised?** Options: Daily / Weekly / Every two weeks. Default: derived. → drives: Plan for posture remediation cadence.
38. **How far may agents go on fixes?** Options: Recommend only / Plan fixes with service owners / Apply low-risk protections (e.g. vulnerability shielding) after approval. Default: Plan fixes with service owners. → drives: Reduce exposure risk; Protect web app fix mode.
39. **Change windows (day and time) for remediation.** Default: Thu 22:00. → drives: when remediation playbooks run.

## Identity (proactive)

*Decides which identities Recon assesses and how identity fixes are approved.*

40. **Managed identities to assess (high privilege first).** Default: none. → drives: Assess identity risks, per identity in rotation.
41. **How many identity findings can one engineer act on per week?** Default: 5. → drives: identities per week.
42. **Is a Conditional Access or MFA rollout in progress?** Default: False. → drives: Identity Risk Reduction runs.
43. **Who approves identity changes proposed by agents?** Options: Security Administrator / Identity team lead / Change Advisory Board. Default: Security Administrator. → drives: approval routing.

## Websites and code (proactive)

*Decides which sites the Web App Pen Test agent attacks, when, and how much it may do on its own.*

44. **Which websites do you protect?** Default: none. → drives: Run web pen test / Protect web app, per site.
45. **Approved test windows (day and time range).** Default: Tue 20:00-23:00, Thu 20:00-23:00. → drives: when web tests run (never outside these).
46. **Paths or subdomains never to test.** Default: none. → drives: target exclusions input.
47. **May the pen test agent act without approving each step?** Options: No, approve each action / Staging only / Yes. Default: Staging only. → drives: action approval input; Needs you.
48. **Test behind login (test accounts stored in Key Vault)?** Default: False. → drives: target authentication input.
49. **Identification header your WAF should see on agent traffic.** Default: X-Perception-Test: approved. → drives: header input.
50. **Do you use MDASH (agentic code scanning) on these apps?** Default: False. → drives: code findings source for Protect web app.
51. **Code findings source (repository or MDASH project).** Default: derived. → drives: code findings source input.
52. **Find only, or find and fix?** Options: Find only (Run web pen test) / Find and fix (Protect web app). Default: Find and fix (Protect web app). → drives: which web playbook runs.

## Approvals and reporting

*Routes what the agents need from people, so nothing waits unseen.*

53. **Who answers agent approvals in each area?** Default: {'area': 'Incidents', 'person_or_group': 'L2 on shift'}, {'area': 'Detections', 'person_or_group': 'Detection lead'}, {'area': 'Identity', 'person_or_group': 'Security Administrator'}, {'area': 'Web tests', 'person_or_group': 'AppSec lead'}, {'area': 'Remediation', 'person_or_group': 'Service owner'}. → drives: Needs you routing.
54. **Where should Needs-you items be sent?** Options: Cockpit only / Teams channel / Email. Default: Cockpit only. → drives: notifications.
55. **Executive summary cadence.** Options: Weekly / Monthly / None. Default: Weekly. → drives: summary report.

## Cockpit

*How the cockpit itself is shown.*

56. **Will it run on a SOC wall screen?** Default: True. → drives: wall mode default.
57. **Theme.** Options: holo / radar. Default: holo. → drives: theme_id.
58. **Spoken briefings and alerts?** Default: True. → drives: voice.

## How answers become schedules (presets.py)

| Area | Rule |
|---|---|
| Watchdog | Severities from incident volume (<5 a day: high, medium, low; 5–20: high, medium; 20+: high), unless chosen. Starts Investigate attack after half the first-look target (5–30 min). Wider severities after hours if chosen. Crown jewels always, labs never. New incidents only. |
| Threat actors | Tracked actors + sector suggestions + tools rotate through Protect against a threat. Runs per week = detection engineers × proposals each can review (no detection engineers: Extract threat intelligence instead). |
| New intelligence | Detect emerging threats (fallback Extract threat intelligence) daily with 2+ TI analysts, twice weekly with 1, weekly with none. |
| CVEs | Weekly Protect against a threat on the newest vulnerability profile, if the CVE policy is not None. |
| Attack paths | Critical subscriptions weekly (twice with 2+ exposure analysts), others monthly in rotation. |
| Posture | Daily before business hours with an exposure lead and analyst, otherwise weekly. Reduce exposure risk weekly, the day before the change window, if fixes are allowed. |
| Identity | Assess identity risks on listed managed identities, identity engineers × findings each can act on per week, in rotation. |
| Websites | Verified sites only, only inside approved test windows. Critical and staging weekly, others every four weeks, capped at 4 tests per tester per week. Find and fix uses Protect web app; autonomous only where allowed. |
| Budget | Expected sessions × average cost compared with the monthly budget; lowest-value schedules halved first. Sets the daily cap. |

## Threat intelligence lookup
Actor, tool and CVE runs pick the newest threat intelligence article not yet run, through Microsoft Graph (ThreatIntelligence.Read.All, app-only; the entitlement comes with Microsoft 365 E5/E7). Perception receives the article ID and title, and its Threat Intelligence agent finds the matching report. Actors prefer articles whose title names them or an alias; CVE runs prefer write-ups whose CVEs Graph marks as actively exploited.

## Still to wire
- Web test options the portal accepts but the API contract does not yet list (header, authentication, code findings source / MDASH).
- Per-alert Triage, once the Triage Agent is verified in the customer tenant.