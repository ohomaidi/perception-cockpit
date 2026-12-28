# Alerts the Triage Agent supports

146 alert names, copied from [Microsoft's Triage Agent page](https://learn.microsoft.com/en-us/security/agentic-security/triage-agent), updated 2026-12-19. *Preview* marks the ones Microsoft lists as preview. Made by `python3 -m cockpit.triage`; Microsoft changes the list, so check the page before a customer meeting.

## Email and collaboration alerts, including phishing (3)

- Email reported by user as malware or phish
- A user clicked through to a potentially malicious URL (preview)
- A potentially malicious URL click was detected (preview)

## Cloud alerts, including containers (75)

- A command line executed within a container contains a suspicious DNS
- A command line executed within a container contains a suspicious IP address
- A drift binary detected executing in the container
- Access to cloud metadata service detected
- Access to kubelet kubeconfig file detected
- Account added to sudo group
- An uncommon connection attempt detected
- Anonymity network activity
- Attempt to create a new Linux namespace from a container detected
- Blocked binary drift executing in the container
- Command within a container accessed ld.so.preload
- Command within a container running with high privileges
- Communication with possible phishing domain
- Communication with suspicious domain identified by threat intelligence
- Communication with suspicious random domain name
- Detected file download from a known malicious source
- Detected possible disabling of security tools
- Detected possible tampering of security configurations
- Detected suspicious termination of security process
- Digital currency mining activity
- Digital currency mining related behavior detected
- Docker build operation detected on a Kubernetes node
- Kubernetes CPU optimization detected.
- Kubernetes crypto-miner process kills detected
- Kubernetes penetration testing tool detected
- Malicious Axios supply chain activity detected
- Microsoft Defender for Cloud Kubernetes Malware execution blocked.
- Microsoft Defender for Cloud Kubernetes Malware execution detected.
- Microsoft Defender for Cloud Malware execution blocked test alert (not a threat).
- Microsoft Defender for Cloud test alert (not a threat).
- Microsoft Defender for Cloud test alert (not a threat): Communication with test domain identified by threat intelligence
- Network Scanning Tool Detected
- Permissions to run a binary from a suspicious folder has been granted after download
- Possible access to a cryptocurrency mining pool detected
- Possible AI Tools Reconnaissance Detected
- Possible attack tool detected
- Possible credential access tool detected
- Possible Cryptocoinminer download detected
- Possible executable detected in a command line, encoded in Base64
- Possible exploitation of java based program has been detected
- Possible Impairing of Command History Logging
- Possible Log Tampering Activity Detected
- Possible malicious web shell detected
- Possible Post-Compromise Activity Detected in CICD Runner
- Possible Secret Reconnaissance Detected
- Possible web service exploitation by using path traversal
- Possible Web Shell Activity Detected
- Potential backdoor installations from running processes
- Potential Backdoor Utilities or Proxy Binaries Detected
- Potential base64 encoded shell script execution
- Potential port forwarding to external IP address
- Potential React2Shell command injection detected
- Potential reverse shell detected
- Process associated with digital currency mining detected
- Process Invocation By a DB Process Detected
- Process seen accessing the SSH authorized keys file in an unusual way
- Sensitive Files Access Detected
- Sha1-Hulud Campaign Detected: Possible command injection to exfiltrate credentials
- SSH server is running inside a container
- Suspicious access to workload identity token or service account token detected
- Suspicious Bind Mount Used to Hide Process Artifacts on Container Detected
- Suspicious Cloudflare Tunnel Activity Detected
- Suspicious Cron operations in command line detected
- Suspicious download using curl and wget with public IP
- Suspicious file attribute changes using chattr detected
- Suspicious file timestamp modification
- Suspicious Netcat activity detected on a Kubernetes node
- Suspicious PHP execution detected
- Suspicious Proxyware or Traffic monetizers detected in command line
- Suspicious request to Kubernetes API
- Suspicious unpacking of container images detected
- Suspicious usage of shred command on hidden files detected
- Timestamp Reverted to a DateTime value in the past: Possible Tampering Detected
- Unusual access to bash history file
- Usage of OAST domain detected

## Identity alerts (45)

- Password spray
- Possible BEC-related inbox rule
- Account compromised following a password-spray attack
- Malicious sign in from a risky IP address
- Potential Credential Abuse in Entra ID Authentication
- Successful authentication from a malicious IP
- Successful authentication from a suspicious IP
- Anomalous email-sending activity from a risky user (preview)
- Compromised user account identified in AiTM activity (preview)
- Compromised user account identified in BEC activity (preview)
- Compromised user account identified in Password Spray activity (preview)
- Compromised user account identified in anomalous authentication pattern activity (preview)
- Compromised user account identified in credential compromise activity (preview)
- Malicious sign in from recognized attacker infrastructure (preview)
- Device registration after potential device code phishing (preview)
- Compromised user account identified in Phishing activity (preview)
- Compromised user account identified in known threat actor activity (preview)
- Compromised user account identified in session cookie theft activity (preview)
- Anomalous Microsoft Graph API activity after potential device code phishing (preview)
- Suspicious behavior: Multiple failed login attempts (preview)
- Anomalous Token (preview)
- Anonymous IP address (preview)
- Authentication with compromised credentials (preview)
- Atypical travel (preview)
- Malicious IP address (preview)
- Verified threat actor IP (preview)
- Suspicious Browser (preview)
- Threat Intelligence Session (preview)
- Unfamiliar sign-in properties (preview)
- Compromised user sign-in (preview)
- Authentication from password-spraying infrastructure (preview)
- Malicious Azure sign-in through session cookie hijacking (preview)
- User compromised through session cookie hijack (preview)
- Malicious sign in from an IP address associated with recognized attacker infrastructure (preview)
- User exhibiting spike in distinct application-resource access combinations (preview)
- Suspicious addition of default third_party MFA method to user account (preview)
- Suspicious Entra device join or registration (preview)
- Suspicious Entra Graph API query observed (preview)
- Anomalous Microsoft Teams login from web client (preview)
- Potential user account compromise identified through attack analysis (preview)
- Compromised user account in a recognized attack pattern (preview)
- Mass delete (preview)
- Impossible travel activity (preview)
- Malicious sign-in signature from known AiTM infrastructure (preview)
- Account compromise through anomalous password spray or credential compromise activity (preview)

## Endpoint alerts (1)

- Suspicious PowerShell command line

## Cloud App alerts (22)

- Suspicious OAuth app registration
- Suspicious OAuth app registered through Azure CLI or PowerShell
- Malicious OAuth application added by a compromised user
- Suspicious OAuth app-related activity by a compromised user
- Suspicious creation of OAuth app by compromised user (preview)
- Compromised user granting consent or adding malicious service principal to a legitimate application (preview)
- Suspicious addition of app role assignments to service principal (preview)
- Suspicious Service Principal sign in following credential addition (preview)
- Suspicious service principal sign-in following credential addition (preview)
- Suspicious application activity after Service Principal credential addition (preview)
- Malicious OAuth application sign-in by an emerging threat actor (preview)
- Malicious OAuth application sign-in by known threat actor Flax Typhoon (preview)
- Suspicious consent given to a rare high-privilege OAuth app followed by a risky sign-in (preview)
- Newly added OAuth application accessing Teams Messages folder via email client (preview)
- Suspicious email forwarding rule created by third-party app (preview)
- OAuth application activity from an uncommonly visited ISP (preview)
- Newly registered application accessed mailbox via Graph API (preview)
- OAuth application exhibiting anomalous Graph API activity (preview)
- Suspicious mail access activity by OAuth application following role assignment (preview)
- Suspicious service principal account used for SharePoint activities (preview)
- Teams access via graph api followed by application or service principal creation (preview)
- Suspicious Teams access via Graph API (preview)
