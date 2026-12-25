# SysPilot 🛠️🤖
**An AI-powered system health assistant built with the Model Context Protocol (MCP).**

SysPilot is an MCP server that gives an AI assistant (such as Claude) safe, read-only tools to check the health of a local computer, find the real cause of problems (Windows Event Log, physical disk health), diagnose them like an L1 support runbook, **check the device's security against the ASD Essential Eight**, and run ITIL-style incident tickets from open to closed with evidence attached.

> Inspired by my infrastructure operations work, where I triaged CPU, memory and disk alerts on production servers. SysPilot lets an AI do the first few minutes of that triage.

## ✨ Features
| Tool | What it does |
|---|---|
| `get_system_health` | Returns CPU, memory and disk usage |
| `list_top_processes` | Lists the programs using the most CPU or memory |
| `diagnose` | Runs rule-based checks (high CPU, high memory, any drive almost full, drive health warning, no restart in 7+ days, low battery) and suggests next steps |
| `add_note` | Saves an incident note to a local JSON log |
| `search_notes` | Searches saved notes by keyword |
| `get_uptime` | Shows last boot time and whether a restart is recommended |
| `get_battery_status` | Battery %, charger status and estimated time left |
| `get_network_usage` | Live upload/download speed, data since boot and connected adapters |
| `list_disks` | Every drive with total, free and used space |
| `get_disk_health` | Physical drive health (Healthy / Warning / Unhealthy) to catch a failing drive early *(Windows)* |
| `get_recent_system_errors` | Critical and Error events from the Windows System log: crashes, driver failures, unexpected shutdowns *(Windows)* |
| `create_incident_ticket` | Raises an ITIL-style incident (INC0000001…) with priority from the impact × urgency matrix and a live diagnosis attached as work notes |
| `list_incident_tickets` | Lists saved incident tickets, optionally filtered by state |
| `get_incident_ticket` | Shows one ticket in full: evidence, resolution and the activity history of every change |
| `update_incident_ticket` | Moves a ticket through its lifecycle (In Progress, On Hold, Resolved, Closed, Canceled), adds work notes and closes duplicates linked to their parent |
| `security_posture_check` | 🛡️ Checks the PC against the **ASD Essential Eight** plus baseline hardening (antivirus, firewall, BitLocker, Secure Boot, UAC, Remote Desktop, SMBv1), with PASS / WARN / FAIL, evidence, why it matters and how to fix *(Windows)* |

## 🛡️ Security posture check (v1.4): Essential Eight aligned
The [Essential Eight](https://www.cyber.gov.au/business-government/asds-cyber-security-frameworks/essential-eight) is the Australian Signals Directorate's baseline set of eight mitigation strategies, widely used by Australian government and businesses. `security_posture_check` reads a Windows PC's configuration (read-only, no admin) and maps it to those strategies:

| Essential Eight strategy | What SysPilot checks |
|---|---|
| Application control | Smart App Control, App Control for Business (WDAC) or AppLocker enforcement |
| Patch applications | *Manual guidance* (needs a software inventory, planned) |
| Configure Microsoft Office macro settings | Word, Excel and PowerPoint macro security level |
| User application hardening | *Manual checklist* (needs admin or a browser audit) |
| Restrict administrative privileges | Whether the everyday account is a local Administrator |
| Patch operating systems | Days since the last Windows update (ASD maturity level one: within one month) and Windows 10 end of support |
| Multi-factor authentication | *Manual*: MFA lives on online accounts, not on the device |
| Regular backups | File History or OneDrive folder backup |

It also checks antivirus, firewall profiles, BitLocker / device encryption, Secure Boot, UAC, Remote Desktop exposure and SMBv1. Each control returns **PASS / WARN / FAIL / UNKNOWN / MANUAL** with evidence, why it matters and how to fix it, plus an overall score and the top fixes. Raising a ticket with category **Security** attaches the failed controls as evidence.

> **Honest scope:** this is an indicative self-check of one device, not a formal Essential Eight assessment, and it does not assign a maturity level. Anything it can't verify without admin rights is reported as UNKNOWN or MANUAL instead of guessed.

## 🎫 Incident lifecycle (v1.5)
SysPilot follows the same rules as a ServiceNow-style incident, so the AI can't skip steps:

```
New ──► In Progress ◄──► On Hold
 │           │               │
 └───────────┴──► Resolved ◄─┘ ──► Closed (final)
                     │
                     └──► In Progress (reopen if the fix didn't hold)
Any open state ──► Canceled (final)
```

- **Resolving needs resolution notes** (what fixed it), and a ticket can't jump from New straight to Closed
- **Closed and Canceled are final**: raise a new ticket if the problem comes back
- **Duplicates** close with a link to the parent ticket, and the parent records the duplicate too
- Every change is kept in the ticket's **activity history** with a timestamp

This feature came from testing: when Claude raised tickets for my laptop's failed security controls, it noticed an earlier ticket covering the same issue and pointed out that SysPilot couldn't close or link tickets. v1.5 closes that gap.

## 🎯 What makes SysPilot different
Windows already has Task Manager, `perfmon /report`, `chkdsk` and `powercfg`. SysPilot is not a replacement for them; it makes system triage **AI-native and safe**:

| Built-in Windows tools | SysPilot |
|---|---|
| You must know which command to run | Ask in plain English; the AI picks and chains the right tools |
| Output made for humans (HTML reports, pop-ups) | Structured JSON an AI or another system can reason over |
| Several need admin rights, and some modify the system or force a restart | Read-only by design; no admin; nothing that repairs, deletes or restarts |
| `perfmon /report` takes 60 seconds | Answers in 1–2 seconds |
| Shows numbers | `diagnose` finds the problem **and** suggests the next step |
| No follow-up | Raises an ITIL incident ticket with the evidence attached, then tracks it to resolution |
| Security settings are spread across many screens | One Essential Eight aligned report with evidence and fixes |

**Deliberate design decision:** SysPilot does *not* expose tools like `chkdsk /f`, `sfc /scannow` or `mdsched`. With AI agents, the key question isn't only what the AI *can* do, but what it *shouldn't* be allowed to do.

## 🧩 How it works
```
You (chat) → AI assistant (MCP client, e.g. Claude Desktop)
                    ↓  decides which tool to call
             SysPilot MCP server (Python)
                    ↓
        psutil (system metrics)  +  local JSON notes file
```
The AI reads each tool's name and description, then decides on its own which tools to call to answer your question.

## 🚀 Getting started
**Requirements:** Python 3.10+ · Node.js 22+ (only for the MCP Inspector)

```powershell
git clone https://github.com/kumaran-saravanaperumal/syspilot.git
cd syspilot
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
```

**1. Test the tools by hand with the MCP Inspector**
```powershell
npx @modelcontextprotocol/inspector .venv\Scripts\python.exe syspilot_server.py
```

**2. Use it from Claude Code (project-scoped MCP server)**
Copy `.mcp.json.example` to `.mcp.json` and update the paths to match where you cloned the repo (`.mcp.json` is git-ignored because the paths are machine-specific). Open this folder in Claude Code, approve the `syspilot` server, then run `/mcp` to confirm it is connected.

**3. Or use it from Claude Desktop**
Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config), then fully restart Claude Desktop:
```json
{
  "mcpServers": {
    "syspilot": {
      "command": "C:\\path\\to\\syspilot\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\syspilot\\syspilot_server.py"]
    }
  }
}
```

## 💬 Example prompts
- "Is my computer healthy right now?"
- "What's using the most memory?"
- "Run a diagnosis and save a note with the result."
- "Show me my notes about high CPU."
- "When did I last restart my laptop? Should I restart?"
- "How is my battery doing?"
- "Is my internet being used right now? Which adapter am I connected through?"
- "How much space is left on all my drives?"
- "Is any of my drives failing?"
- "My laptop crashed earlier. What errors did Windows log in the last 24 hours?"
- "Run a diagnosis and raise an incident ticket if anything is wrong."
- "Show my open incident tickets."
- "Is my laptop secure? Check it against the Essential Eight."
- "What are the top 3 security fixes I should make?"
- "Run a security check and raise a Security ticket for anything that failed."
- "I fixed the admin account issue. Resolve that ticket with a note on what I did."
- "Close INC0000002 as a duplicate of INC0000003."
- "Show me the full history of INC0000004."

## 🔒 Safety
- Monitoring tools are **read-only**: they only report information and never change or stop anything
- **No admin rights** needed, and no tools that repair, delete or restart
- **No command injection:** the PowerShell scripts are fixed in the code. The AI can only pass whole numbers (hours, limit), which are clamped to safe ranges
- The security check only **reads** settings and never changes them; it reports UNKNOWN rather than asking for admin rights
- Notes and tickets are stored locally in `syspilot_notes.json` and `syspilot_tickets.json` (excluded from Git); nothing is sent anywhere

## 🐞 Engineering notes
**Per-core CPU bug (fixed in v1.1).** While testing with Claude, `list_top_processes` reported `python.exe` at 104% and `System Idle Process` at 1449% CPU. The cause: `psutil` measures process CPU per core, so on a 16-core machine a process can report up to 1600%. The fix:
- divide each process's CPU by `psutil.cpu_count()`, so values are a share of the whole machine (0–100%)
- skip the System Idle Process (PID 0), which is not a real application
- take a baseline reading, wait 0.5 s, then measure, so values are real samples rather than leftovers from the previous call
- skip processes that exit mid-check or are protected by the OS, instead of crashing

**PowerShell JSON quirk (v1.3).** `ConvertTo-Json` returns a single object when there is one result and a list when there are several, and Windows storage sometimes returns numeric codes (`0`) instead of names (`Healthy`). SysPilot normalises both, so the AI always receives the same shape of data.

**Security check design (v1.4).** One fixed PowerShell script collects every setting, and each probe sits in its own `try/catch`. If a probe is blocked (for example, BitLocker status normally needs admin), only that control becomes UNKNOWN instead of the whole tool failing. BitLocker status is read through the Windows Shell property `System.Volume.BitLockerProtection`, which works without admin. The script avoids double quotes entirely, because Windows command-line quoting can mangle them when Python passes a long script to PowerShell.

**Antivirus detection bug found on real hardware (v1.4).** The first version reported *"Windows Defender"* on my laptop. Testing showed that was wrong: the laptop's active antivirus is **McAfee**, and Windows switches Defender's real-time protection off when another antivirus takes over. The tool had only checked which products were *registered*, and registered isn't the same as protecting. SysPilot now decodes Windows Security Center's `productState` code for every registered product (as hex, digits 3–4 show whether real-time protection is on and digits 5–6 whether signatures are up to date) and reports only the antivirus that is actually active. A switched-off antivirus now FAILs instead of passing.

## 🛣️ Roadmap
- [x] Add more tools (battery status, network usage, uptime, all drives) (v1.2)
- [x] Windows Event Log and physical disk health tools (v1.3)
- [x] ITIL-style incident tickets with priority matrix (v1.3)
- [x] Security posture check aligned to the ASD Essential Eight (v1.4)
- [x] Full incident lifecycle: work notes, resolve, close, reopen, duplicates, history (v1.5)
- [ ] Smart event triage: group duplicate events and label known-benign vs investigate
- [ ] "What changed?" root-cause timeline (updates, installs and service changes vs errors)
- [ ] Add a runbook search tool
- [ ] Push incident tickets to a real ServiceNow developer instance
- [ ] Extend to AWS: EC2 status and CloudWatch metrics with read-only IAM

## 🧰 Tech stack
Python · MCP Python SDK · psutil · PowerShell · JSON · ITIL · ASD Essential Eight · MCP Inspector · Claude Code / Claude Desktop

## 👤 Author
Kumaran Saravana Perumal: Cloud Support & Infrastructure Engineer | Master of IT student, UTS · [GitHub](https://github.com/kumaran-saravanaperumal)
