r"""
SysPilot v1.5 - a beginner-friendly MCP server (no cloud needed)
===============================================================

What this is:
  An MCP (Model Context Protocol) server that gives an AI assistant
  (for example Claude Desktop) a few SAFE, READ-ONLY tools to check
  the health of YOUR OWN computer, plus a tiny notes tool.

How MCP works (the 3 pieces):
  1. HOST / CLIENT  -> the AI app you chat with (e.g. Claude Desktop)
  2. SERVER         -> this file. It "advertises" tools to the AI.
  3. TOOLS          -> Python functions decorated with @mcp.tool().
                       The AI reads each tool's name, docstring and
                       parameter types, then DECIDES when to call it.

Setup (once):
  pip install -r requirements.txt

Test it without any AI app (MCP Inspector, needs Node.js 22+):
  npx @modelcontextprotocol/inspector .venv\Scripts\python.exe syspilot_server.py

Safety rules this server follows:
  - every tool is read-only, except notes and tickets saved next to this file
  - no admin rights needed; nothing that restarts, repairs or deletes
  - PowerShell scripts are fixed in this file; the AI cannot inject commands
"""

import json
import platform
import socket
import subprocess
import time
from datetime import datetime
from pathlib import Path

import psutil
# MCP Python SDK 2.x calls the server class "MCPServer";
# older 1.x versions called it "FastMCP". This works with both.
try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

# 1) Create the MCP server and give it a name the AI will see
mcp = MCPServer("SysPilot")

# Notes are saved in a small JSON file next to this script
NOTES_FILE = Path(__file__).with_name("syspilot_notes.json")
TICKETS_FILE = Path(__file__).with_name("syspilot_tickets.json")
IS_WINDOWS = platform.system() == "Windows"


def _run_powershell(script: str, timeout: int = 30) -> tuple[bool, str]:
    """Run a FIXED, read-only PowerShell script and return (ok, output).
    Security: the AI never sends text into this function. Only scripts
    written in this file are run, so there is no command injection."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    if result.returncode != 0:
        return False, (result.stderr or result.stdout).strip()
    return True, result.stdout.strip()


def _as_list(json_text: str) -> list:
    """PowerShell's ConvertTo-Json returns an object for 1 item and a list
    for many. Always give back a list."""
    if not json_text:
        return []
    data = json.loads(json_text)
    return data if isinstance(data, list) else [data]


# ---------------------------------------------------------------
# TOOL 1: overall system health
# ---------------------------------------------------------------
@mcp.tool()
def get_system_health() -> dict:
    """Get the current CPU, memory and disk usage of this computer.
    Use this when the user asks if their computer is slow or healthy."""
    disk = psutil.disk_usage(Path.home().anchor or "/")
    mem = psutil.virtual_memory()
    return {
        "cpu_percent": psutil.cpu_percent(interval=1),
        "memory_percent": mem.percent,
        "memory_available_gb": round(mem.available / 1024**3, 2),
        "disk_percent": disk.percent,
        "disk_free_gb": round(disk.free / 1024**3, 2),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
    }


# ---------------------------------------------------------------
# TOOL 2: which programs are using the most resources
# ---------------------------------------------------------------
@mcp.tool()
def list_top_processes(sort_by: str = "memory", limit: int = 5) -> list[dict]:
    """List the programs using the most resources.
    sort_by: 'memory' or 'cpu'. limit: how many to return (1-20).
    cpu_percent is a share of the WHOLE machine (0-100), not of one core."""
    limit = max(1, min(limit, 20))
    cores = psutil.cpu_count() or 1
    procs = list(psutil.process_iter(["pid", "name"]))

    # psutil measures CPU *between two calls*, so take a first reading,
    # wait half a second, then take the real reading.
    for p in procs:
        try:
            p.cpu_percent(None)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    time.sleep(0.5)

    rows = []
    for p in procs:
        try:
            # Skip Windows' "System Idle Process" (PID 0): it is not a real app
            if p.pid == 0 or p.info["name"] in ("System Idle Process", "Idle"):
                continue
            rows.append({
                "pid": p.pid,
                "name": p.info["name"],
                # psutil reports per-core %, so divide by core count
                "cpu_percent": round(p.cpu_percent(None) / cores, 1),
                "memory_percent": round(p.memory_percent(), 2),
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue  # process ended or is protected; skip it

    key = "cpu_percent" if sort_by == "cpu" else "memory_percent"
    rows.sort(key=lambda r: r[key], reverse=True)
    return rows[:limit]


# ---------------------------------------------------------------
# TOOL 3: simple rule-based diagnosis (like an L1 runbook)
# ---------------------------------------------------------------
@mcp.tool()
def diagnose() -> dict:
    """Run a quick health check and return any problems found with
    suggested next steps, like an L1 support runbook."""
    health = get_system_health()
    issues = []
    if health["cpu_percent"] > 85:
        issues.append({"issue": "High CPU",
                       "next_step": "Check list_top_processes(sort_by='cpu') and close heavy apps."})
    if health["memory_percent"] > 85:
        issues.append({"issue": "High memory usage",
                       "next_step": "Check list_top_processes(sort_by='memory'); restart heavy apps."})
    for d in list_disks():
        # read-only drives (DVDs, system images) are always "full"; ignore them
        if d["used_percent"] > 90 and not d["read_only"]:
            issues.append({"issue": f"Drive {d['drive']} almost full ({d['used_percent']}%)",
                           "next_step": "Clear Downloads/temp files or empty the recycle bin."})
    if get_uptime()["restart_recommended"]:
        issues.append({"issue": "Not restarted for 7+ days",
                       "next_step": "Save your work and restart to clear memory leaks and apply updates."})
    disk_health = get_disk_health()
    if disk_health.get("disks") and not disk_health.get("all_healthy"):
        bad = [d["name"] for d in disk_health["disks"] if d["health"] != "Healthy"]
        issues.append({"issue": f"Drive health warning: {', '.join(map(str, bad))}",
                       "next_step": "Back up important files now, then check the drive "
                                    "with the manufacturer's tool. Consider raising a P2 ticket."})
    battery = get_battery_status()
    if battery.get("low_battery"):
        issues.append({"issue": f"Low battery ({battery['percent']}%)",
                       "next_step": "Plug in the charger."})
    return {
        "status": "OK" if not issues else "ATTENTION",
        "issues": issues,
        "health": health,
    }


# ---------------------------------------------------------------
# TOOLS 4 & 5: a tiny notes / incident log (shows read + write)
# ---------------------------------------------------------------
def _load_notes() -> list[dict]:
    if NOTES_FILE.exists():
        return json.loads(NOTES_FILE.read_text(encoding="utf-8"))
    return []


@mcp.tool()
def add_note(text: str) -> str:
    """Save a short note (e.g. an incident summary) to the local notes log."""
    notes = _load_notes()
    notes.append({"time": datetime.now().isoformat(timespec="seconds"), "text": text})
    NOTES_FILE.write_text(json.dumps(notes, indent=2), encoding="utf-8")
    return f"Saved. You now have {len(notes)} note(s)."


@mcp.tool()
def search_notes(keyword: str = "") -> list[dict]:
    """Search saved notes by keyword. Leave keyword empty to list all notes."""
    notes = _load_notes()
    if not keyword:
        return notes
    return [n for n in notes if keyword.lower() in n["text"].lower()]


# ---------------------------------------------------------------
# TOOL 6: uptime (the classic L1 question: "have you restarted?")
# ---------------------------------------------------------------
@mcp.tool()
def get_uptime() -> dict:
    """Show when this computer last started and how long it has been running.
    Use this when the user asks about restarts, or the PC has felt slow for days."""
    boot = datetime.fromtimestamp(psutil.boot_time())
    up = datetime.now() - boot
    days = up.days
    hours, rem = divmod(up.seconds, 3600)
    minutes = rem // 60
    return {
        "last_boot": boot.isoformat(timespec="seconds"),
        "uptime": f"{days}d {hours}h {minutes}m",
        "uptime_hours": round(up.total_seconds() / 3600, 1),
        "restart_recommended": days >= 7,
    }


# ---------------------------------------------------------------
# TOOL 7: battery (laptops)
# ---------------------------------------------------------------
@mcp.tool()
def get_battery_status() -> dict:
    """Show battery level, whether the charger is plugged in, and estimated time left.
    Use this for laptop battery or power questions."""
    b = psutil.sensors_battery()
    if b is None:
        return {"has_battery": False,
                "message": "No battery found (desktop PC, or the OS does not report it)."}
    if b.power_plugged:
        time_left = "charging / plugged in"
    elif b.secsleft in (psutil.POWER_TIME_UNKNOWN, psutil.POWER_TIME_UNLIMITED) or b.secsleft < 0:
        time_left = "unknown"
    else:
        h, rem = divmod(int(b.secsleft), 3600)
        time_left = f"{h}h {rem // 60}m"
    return {
        "has_battery": True,
        "percent": round(b.percent, 1),
        "plugged_in": bool(b.power_plugged),
        "time_left": time_left,
        "low_battery": (not b.power_plugged) and b.percent < 20,
    }


# ---------------------------------------------------------------
# TOOL 8: network usage
# ---------------------------------------------------------------
@mcp.tool()
def get_network_usage() -> dict:
    """Show current network speed (upload/download over 1 second), total data
    since boot, and which network adapters are connected.
    Use this for slow internet or 'am I connected?' questions."""
    before = psutil.net_io_counters()
    time.sleep(1)
    after = psutil.net_io_counters()

    adapters = []
    addrs = psutil.net_if_addrs()
    for name, st in psutil.net_if_stats().items():
        if not st.isup or "loopback" in name.lower() or name == "lo":
            continue
        ipv4 = [a.address for a in addrs.get(name, [])
                if a.family == socket.AF_INET]
        adapters.append({"name": name, "speed_mbps": st.speed, "ipv4": ipv4})

    return {
        "download_kb_per_s": round((after.bytes_recv - before.bytes_recv) / 1024, 1),
        "upload_kb_per_s": round((after.bytes_sent - before.bytes_sent) / 1024, 1),
        "received_since_boot_gb": round(after.bytes_recv / 1024**3, 2),
        "sent_since_boot_gb": round(after.bytes_sent / 1024**3, 2),
        "connected_adapters": adapters,
    }


# ---------------------------------------------------------------
# TOOL 9: every drive, not just the main one
# ---------------------------------------------------------------
@mcp.tool()
def list_disks() -> list[dict]:
    """List every drive/partition with its size, used and free space.
    Use this when the user asks about storage on all drives (C:, D:, USB...)."""
    disks = []
    for part in psutil.disk_partitions(all=False):
        try:
            u = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue  # e.g. an empty card reader or a locked drive
        disks.append({
            "drive": part.mountpoint,
            "type": part.fstype,
            "total_gb": round(u.total / 1024**3, 1),
            "free_gb": round(u.free / 1024**3, 1),
            "used_percent": u.percent,
            "read_only": "ro" in part.opts.split(","),
        })
    return disks


# Windows storage sometimes returns numeric codes instead of names
_HEALTH = {"0": "Healthy", "1": "Warning", "2": "Unhealthy", "5": "Unknown"}
_MEDIA = {"0": "Unspecified", "3": "HDD", "4": "SSD", "5": "SCM"}
_OPSTATUS = {"2": "OK", "3": "Degraded", "5": "Predictive Failure", "10": "Stopped",
             "13": "Lost Communication", "53264": "Online", "53265": "Not Ready",
             "53266": "No Media", "53269": "Removing", "53270": "Transient Error"}


def _decode(value, table: dict) -> str:
    text = str(value).strip()
    return table.get(text, text)


# ---------------------------------------------------------------
# TOOL 10: physical disk health (predicts failure, not just space)
# ---------------------------------------------------------------
@mcp.tool()
def get_disk_health() -> dict:
    """Check the physical health of each drive (Healthy / Warning / Unhealthy)
    as reported by Windows storage. Use this when the user worries about a
    failing or slow drive. Windows only; read-only; no admin needed."""
    if not IS_WINDOWS:
        return {"supported": False, "message": "Disk health check is Windows-only for now."}
    script = (
        "Get-PhysicalDisk | Select-Object FriendlyName, "
        "@{n='MediaType';e={[string]$_.MediaType}}, "
        "@{n='HealthStatus';e={[string]$_.HealthStatus}}, "
        "@{n='OperationalStatus';e={($_.OperationalStatus | ForEach-Object {[string]$_}) -join ','}}, "
        "@{n='SizeGB';e={[math]::Round($_.Size/1GB,1)}} "
        "| ConvertTo-Json -Compress"
    )
    ok, out = _run_powershell(script)
    if not ok:
        return {"supported": True, "error": out[:300]}
    disks = [{"name": d.get("FriendlyName"),
              "media_type": _decode(d.get("MediaType"), _MEDIA),
              "health": _decode(d.get("HealthStatus"), _HEALTH),
              "status": ", ".join(_decode(x, _OPSTATUS) for x in
                                  str(d.get("OperationalStatus") or "").split(",") if x),
              "size_gb": d.get("SizeGB")}
             for d in _as_list(out)]
    return {"supported": True, "disks": disks,
            "all_healthy": all(d["health"] == "Healthy" for d in disks)}


# ---------------------------------------------------------------
# TOOL 11: recent critical errors from the Windows Event Log
# ---------------------------------------------------------------
@mcp.tool()
def get_recent_system_errors(hours: int = 24, limit: int = 10) -> dict:
    """List recent Critical and Error events from the Windows System log
    (crashes, driver failures, unexpected shutdowns). This is what an L1
    engineer checks first. hours: how far back (1-168). limit: max events (1-50).
    Windows only; read-only; no admin needed."""
    if not IS_WINDOWS:
        return {"supported": False, "message": "Event Log check is Windows-only."}
    hours = max(1, min(int(hours), 168))   # clamp numbers: nothing else
    limit = max(1, min(int(limit), 50))    # from the AI reaches PowerShell
    script = (
        "$ErrorActionPreference='Stop'; try { "
        f"Get-WinEvent -FilterHashtable @{{LogName='System'; Level=1,2; "
        f"StartTime=(Get-Date).AddHours(-{hours})}} -MaxEvents {limit} | "
        "Select-Object @{n='Time';e={$_.TimeCreated.ToString('s')}}, Id, ProviderName, "
        "LevelDisplayName, @{n='Message';e={($_.Message -split '\\r?\\n')[0]}} "
        "| ConvertTo-Json -Compress } catch { if ($_.Exception.Message -like '*No events*') "
        "{ '[]' } else { throw } }"
    )
    ok, out = _run_powershell(script)
    if not ok:
        return {"supported": True, "error": out[:300]}
    events = [{"time": e.get("Time"), "event_id": e.get("Id"), "source": e.get("ProviderName"),
               "level": e.get("LevelDisplayName"), "message": (e.get("Message") or "")[:250]}
              for e in _as_list(out)]
    return {"supported": True, "hours_checked": hours, "count": len(events), "events": events}


# ---------------------------------------------------------------
# TOOLS 12 & 13: ITIL-style incident tickets (like ServiceNow)
# ---------------------------------------------------------------
# ITIL priority matrix: impact (1=High..3=Low) x urgency (1=High..3=Low)
_PRIORITY = {
    (1, 1): "P1 - Critical", (1, 2): "P2 - High", (2, 1): "P2 - High",
    (1, 3): "P3 - Moderate", (2, 2): "P3 - Moderate", (3, 1): "P3 - Moderate",
    (2, 3): "P4 - Low", (3, 2): "P4 - Low", (3, 3): "P5 - Planning",
}


def _load_tickets() -> list[dict]:
    if TICKETS_FILE.exists():
        return json.loads(TICKETS_FILE.read_text(encoding="utf-8"))
    return []


def _save_tickets(tickets: list[dict]) -> None:
    TICKETS_FILE.write_text(json.dumps(tickets, indent=2), encoding="utf-8")


@mcp.tool()
def create_incident_ticket(short_description: str, impact: int = 3, urgency: int = 3,
                           category: str = "Hardware") -> dict:
    """Raise an ITIL-style incident ticket (like ServiceNow) for a problem found.
    impact and urgency: 1 = High, 2 = Medium, 3 = Low. The priority is worked out
    with the standard ITIL impact x urgency matrix, and a live diagnose() snapshot
    is attached as evidence. Use category "Security" for security issues: the
    security posture results (score and failed controls) are attached too.
    Saved locally; nothing is sent anywhere."""
    impact = max(1, min(int(impact), 3))
    urgency = max(1, min(int(urgency), 3))
    tickets = _load_tickets()
    snapshot = diagnose()
    ticket = {
        "number": f"INC{len(tickets) + 1:07d}",
        "opened_at": datetime.now().isoformat(timespec="seconds"),
        "state": "New",
        "short_description": short_description[:160],
        "category": category[:40],
        "impact": impact,
        "urgency": urgency,
        "priority": _PRIORITY[(impact, urgency)],
        "configuration_item": socket.gethostname(),
        "work_notes": {"diagnose_status": snapshot["status"],
                       "issues": snapshot["issues"],
                       "health": snapshot["health"]},
    }
    if category.strip().lower() == "security" and IS_WINDOWS:
        posture = _security_posture()
        ticket["work_notes"]["security_posture"] = {
            "score": posture.get("score"),
            "rating": posture.get("rating"),
            "failed_controls": [c["control"] for c in
                                posture.get("essential_eight", []) + posture.get("additional_hardening", [])
                                if c["status"] == "FAIL"],
            "error": posture.get("error"),
        }
    ticket["history"] = [{"at": ticket["opened_at"], "action": "Opened", "to_state": "New"}]
    tickets.append(ticket)
    _save_tickets(tickets)
    return ticket


@mcp.tool()
def list_incident_tickets(state: str = "") -> list[dict]:
    """List saved incident tickets (newest first). Optionally filter by state,
    e.g. 'New'. Returns number, priority, state and short description."""
    tickets = _load_tickets()
    if state:
        tickets = [t for t in tickets if t["state"].lower() == state.lower()]
    rows = []
    for t in reversed(tickets):
        row = {"number": t["number"], "opened_at": t["opened_at"], "priority": t["priority"],
               "state": t["state"], "short_description": t["short_description"]}
        if t.get("duplicate_of"):
            row["duplicate_of"] = t["duplicate_of"]
        rows.append(row)
    return rows


# ---------------------------------------------------------------
# TOOLS 15 & 16: ticket lifecycle (New -> In Progress -> Resolved -> Closed)
# ---------------------------------------------------------------
# Same rules as a ServiceNow-style incident: you can't jump from New straight
# to Closed, resolving needs resolution notes, Closed and Canceled are final,
# and a Resolved ticket can be reopened if the fix didn't work.
_STATES = ["New", "In Progress", "On Hold", "Resolved", "Closed", "Canceled"]
_TRANSITIONS = {
    "New": {"In Progress", "On Hold", "Resolved", "Canceled"},
    "In Progress": {"On Hold", "Resolved", "Canceled"},
    "On Hold": {"In Progress", "Resolved", "Canceled"},
    "Resolved": {"Closed", "In Progress"},
    "Closed": set(),
    "Canceled": set(),
}


def _ticket_number(text: str) -> str:
    """Accept 'INC0000003', 'inc3' or '3' and return 'INC0000003' ('' if invalid)."""
    raw = str(text).strip().upper().removeprefix("INC")
    return f"INC{int(raw):07d}" if raw.isdigit() and 0 < int(raw) < 10_000_000 else ""


def _find_ticket(tickets: list[dict], number: str):
    return next((t for t in tickets if t["number"] == number), None)


@mcp.tool()
def get_incident_ticket(number: str) -> dict:
    """Show one incident ticket in full: state, priority, evidence (work notes),
    resolution and the activity history of every change. number: e.g. INC0000003."""
    num = _ticket_number(number)
    ticket = _find_ticket(_load_tickets(), num) if num else None
    if not ticket:
        return {"error": f"Ticket '{number}' not found. Use list_incident_tickets to see valid numbers."}
    return ticket


@mcp.tool()
def update_incident_ticket(number: str, state: str = "", work_note: str = "",
                           resolution_notes: str = "", duplicate_of: str = "") -> dict:
    """Move an incident ticket through its lifecycle, like ServiceNow.
    state: In Progress, On Hold, Resolved, Closed or Canceled. Allowed moves:
    New -> In Progress / On Hold / Resolved / Canceled; In Progress <-> On Hold;
    Resolved -> Closed (or back to In Progress to reopen). Closed and Canceled are final.
    resolution_notes: required when setting Resolved (what fixed it).
    work_note: add a progress note, with or without a state change.
    duplicate_of: close this ticket as a duplicate of another (e.g. INC0000003);
    both tickets record the link. Saved locally; nothing is sent anywhere."""
    num = _ticket_number(number)
    tickets = _load_tickets()
    ticket = _find_ticket(tickets, num) if num else None
    if not ticket:
        return {"error": f"Ticket '{number}' not found. Use list_incident_tickets to see valid numbers."}
    work_note, resolution_notes = work_note.strip()[:1000], resolution_notes.strip()[:1000]
    if not (state.strip() or work_note or duplicate_of.strip()):
        return {"error": "Nothing to update: give a state, a work_note or duplicate_of."}

    current = ticket["state"]
    if current in ("Closed", "Canceled"):
        return {"error": f"{num} is {current}, which is final. Raise a new ticket if the problem is back."}
    now = datetime.now().isoformat(timespec="seconds")
    history = ticket.setdefault("history", [])

    if duplicate_of.strip():
        parent_num = _ticket_number(duplicate_of)
        parent = _find_ticket(tickets, parent_num) if parent_num else None
        if not parent:
            return {"error": f"Parent ticket '{duplicate_of}' not found."}
        if parent_num == num:
            return {"error": "A ticket can't be a duplicate of itself."}
        if parent["state"] == "Canceled":
            return {"error": f"{parent_num} is Canceled; link the duplicate to an active ticket instead."}
        note = resolution_notes or f"Duplicate of {parent_num}: tracked there."
        ticket.update({"state": "Closed", "close_code": "Duplicate", "duplicate_of": parent_num,
                       "resolution_notes": note, "closed_at": now, "updated_at": now})
        history.append({"at": now, "action": "Closed as duplicate", "from_state": current,
                        "to_state": "Closed", "note": note + (f" | {work_note}" if work_note else "")})
        parent.setdefault("history", []).append(
            {"at": now, "action": "Duplicate linked", "note": f"{num} was closed as a duplicate of this ticket."})
        parent.setdefault("duplicates", []).append(num)
        parent["updated_at"] = now
        _save_tickets(tickets)
        return {"updated": num, "message": f"{num} closed as a duplicate of {parent_num}.", "ticket": ticket}

    if state.strip():
        target = next((s for s in _STATES if s.lower() == state.strip().lower()), None)
        if not target:
            return {"error": f"Unknown state '{state}'. Use one of: {', '.join(_STATES[1:])}."}
        if target == current:
            return {"error": f"{num} is already {current}."}
        if target not in _TRANSITIONS[current]:
            allowed = ", ".join(sorted(_TRANSITIONS[current])) or "none (final)"
            hint = " Resolve it first, with resolution notes." if target == "Closed" else ""
            return {"error": f"Can't move {num} from {current} to {target}. Allowed: {allowed}.{hint}"}
        if target == "Resolved" and not resolution_notes:
            return {"error": "resolution_notes are required to resolve a ticket: say what fixed it."}
        ticket["state"] = target
        if target == "Resolved":
            ticket.update({"resolution_notes": resolution_notes, "resolved_at": now})
        elif target == "Closed":
            ticket.update({"close_code": ticket.get("close_code", "Solved"), "closed_at": now})
        elif target == "In Progress" and current == "Resolved":
            ticket.pop("resolved_at", None)   # reopened: the earlier fix didn't hold
        history.append({"at": now, "action": "Reopened" if current == "Resolved" and target == "In Progress"
                        else "State changed", "from_state": current, "to_state": target,
                        **({"note": work_note} if work_note else {}),
                        **({"resolution": resolution_notes} if target == "Resolved" else {})})
    else:
        history.append({"at": now, "action": "Work note", "note": work_note})

    ticket["updated_at"] = now
    _save_tickets(tickets)
    return {"updated": num, "state": ticket["state"], "ticket": ticket}


# ---------------------------------------------------------------
# TOOL 14: security posture check, aligned to the ASD Essential Eight
# ---------------------------------------------------------------
# One FIXED, read-only PowerShell script collects raw facts. Every probe is
# wrapped in try/catch, so a blocked or missing check comes back as null
# (reported as UNKNOWN) instead of failing the whole tool. No admin needed.
_SECURITY_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
$r = [ordered]@{}
function RegVal($path, $name) {
  try { (Get-ItemProperty -Path $path -Name $name -ErrorAction Stop).$name } catch { $null }
}
try { $mp = Get-MpComputerStatus -ErrorAction Stop
  $r.av_enabled = [bool]$mp.AntivirusEnabled
  $r.av_realtime = [bool]$mp.RealTimeProtectionEnabled
  $r.av_sig_age_days = [int]$mp.AntivirusSignatureAge } catch { $r.defender_detail_error = [string]$_.Exception.Message }
try { $r.av_products = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct -ErrorAction Stop | ForEach-Object { [ordered]@{ name = [string]$_.displayName; state = [int]$_.productState } }) } catch {}
try { $r.firewall = @(Get-NetFirewallProfile -ErrorAction Stop | ForEach-Object { [ordered]@{ name = [string]$_.Name; enabled = [string]$_.Enabled } }) } catch {}
try { $os = Get-CimInstance Win32_OperatingSystem -ErrorAction Stop; $r.os_caption = [string]$os.Caption; $r.os_build = [string]$os.BuildNumber } catch {}
try { $hf = Get-HotFix -ErrorAction Stop | Where-Object { $_.InstalledOn } | Sort-Object InstalledOn -Descending | Select-Object -First 1
  if ($hf) { $r.last_update = $hf.InstalledOn.ToString('yyyy-MM-dd'); $r.last_update_kb = [string]$hf.HotFixID } } catch {}
try { $r.user_is_admin = [bool]((whoami /groups) -match 'S-1-5-32-544') } catch {}
$sys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System'
$r.uac_enable_lua = RegVal $sys 'EnableLUA'
$r.uac_admin_prompt = RegVal $sys 'ConsentPromptBehaviorAdmin'
$r.rdp_deny = RegVal 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' 'fDenyTSConnections'
$r.smb1_client_present = Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Services\mrxsmb10'
$r.smb1_client_start = RegVal 'HKLM:\SYSTEM\CurrentControlSet\Services\mrxsmb10' 'Start'
$r.secure_boot = RegVal 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State' 'UEFISecureBootEnabled'
try { $sh = New-Object -ComObject Shell.Application
  $r.bitlocker = $sh.NameSpace($env:SystemDrive + '\').Self.ExtendedProperty('System.Volume.BitLockerProtection') } catch {}
$r.sac_state = RegVal 'HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy' 'VerifiedAndReputablePolicyState'
try { $dg = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard -ErrorAction Stop
  $r.wdac_usermode = $dg.UsermodeCodeIntegrityPolicyEnforcementStatus } catch {}
try { $al = Get-AppLockerPolicy -Effective -ErrorAction Stop
  $r.applocker_rules = [int](($al.RuleCollections | Measure-Object -Property Count -Sum).Sum) } catch {}
$r.office_installed = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Office\ClickToRun') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Office\16.0\Common\InstallRoot')
$mac = [ordered]@{}
foreach ($a in 'Word', 'Excel', 'PowerPoint') {
  $v = RegVal ('HKCU:\Software\Policies\Microsoft\Office\16.0\' + $a + '\Security') 'VBAWarnings'
  if ($null -eq $v) { $v = RegVal ('HKCU:\Software\Microsoft\Office\16.0\' + $a + '\Security') 'VBAWarnings' }
  $mac[$a] = $v }
$r.office_macros = $mac
$r.docs_in_onedrive = [Environment]::GetFolderPath('MyDocuments') -like '*OneDrive*'
$r.desktop_in_onedrive = [Environment]::GetFolderPath('Desktop') -like '*OneDrive*'
$r.onedrive_running = [bool](Get-Process OneDrive -ErrorAction SilentlyContinue)
$r.file_history_used = $null -ne (RegVal 'HKCU:\Software\Microsoft\Windows\CurrentVersion\FileHistory' 'ProtectedUpToTime')
$r | ConvertTo-Json -Depth 4 -Compress
"""

# Explorer's BitLocker property: 1/3/6 = protected, 2/8 = off, 4 = decrypting, 5 = suspended
_BITLOCKER = {1: ("PASS", "On"), 2: ("FAIL", "Off"), 3: ("PASS", "On (encrypting)"),
              4: ("WARN", "Decrypting"), 5: ("WARN", "Suspended"), 6: ("PASS", "On (locked)"),
              8: ("FAIL", "Off (device encryption waiting for activation)")}
_MACRO_LEVELS = {1: "Enable all macros", 2: "Disable with notification",
                 3: "Disable except digitally signed", 4: "Disable all"}


def _decode_av(product) -> dict:
    """Windows Security Center packs antivirus status into one number
    (productState). As hex, digits 3-4 = protection state ('10'/'11' = on)
    and digits 5-6 = signature state ('00' = up to date)."""
    if isinstance(product, str):              # older output: name only
        return {"name": product, "enabled": True, "up_to_date": None}
    name = str(product.get("name") or "Unknown antivirus")
    try:
        code = f"{int(product.get('state')):06X}"
    except (TypeError, ValueError):
        return {"name": name, "enabled": True, "up_to_date": None}
    return {"name": name, "enabled": code[2:4] in ("10", "11"), "up_to_date": code[4:6] == "00"}


def _check(name: str, status: str, evidence: str, why: str, fix: str = "") -> dict:
    item = {"control": name, "status": status, "evidence": evidence, "why_it_matters": why}
    if fix and status in ("FAIL", "WARN", "MANUAL", "UNKNOWN"):
        item["how_to_fix"] = fix
    return item


def _essential_eight(f: dict) -> list[dict]:
    """Map raw facts to the eight ASD mitigation strategies (indicative only)."""
    checks = []

    # 1. Application control
    sac, wdac, rules = f.get("sac_state"), f.get("wdac_usermode"), f.get("applocker_rules")
    if sac == 1 or wdac == 2 or (rules or 0) > 0:
        status, ev = "PASS", "An application control policy is enforced (Smart App Control, WDAC or AppLocker)"
    elif sac == 2 or wdac == 1:
        status, ev = "WARN", "Application control is only in evaluation/audit mode"
    elif sac is None and wdac is None and rules is None:
        status, ev = "UNKNOWN", "Could not read application control settings"
    else:
        status, ev = "FAIL", "No application control policy found (normal on personal PCs, required in organisations)"
    checks.append(_check("Application control", status, ev,
        "Stops unapproved programs and malware from running, even if a user downloads them.",
        "Personal Windows 11 PC: check Windows Security > App & browser control > Smart App Control; "
        "on many PCs it can only be turned on after a reset or clean install, so otherwise rely on "
        "Defender plus a standard (non-admin) account. Organisations: use App Control for Business "
        "(WDAC) or AppLocker."))

    # 2. Patch applications (needs software inventory: not automated yet)
    checks.append(_check("Patch applications", "MANUAL",
        "SysPilot does not yet inventory every installed app's version",
        "Attackers exploit known bugs in browsers, Office, email clients, PDF readers and security software.",
        "Turn on auto-update for browsers, Office and PDF readers; ASD's maturity model expects these "
        "commonly targeted apps to be patched within two weeks."))

    # 3. Microsoft Office macro settings
    if not f.get("office_installed"):
        checks.append(_check("Configure Microsoft Office macro settings", "N/A",
            "Microsoft Office (16.0) not detected", "Macros in Office files are a classic malware delivery method."))
    else:
        levels = {app: v for app, v in (f.get("office_macros") or {}).items()}
        shown = ", ".join(f"{a}: {_MACRO_LEVELS.get(v, 'default')}" for a, v in levels.items())
        if any(v == 1 for v in levels.values()):
            status = "FAIL"
        elif levels and all(v in (3, 4) for v in levels.values()):
            status = "PASS"
        else:
            status = "WARN"
        checks.append(_check("Configure Microsoft Office macro settings", status, shown,
            "Macros in Office files are a classic malware delivery method.",
            "Set macros to 'Disable all except digitally signed' (Trust Center) and keep "
            "'Block macros from running in Office files from the Internet' on."))

    # 4. User application hardening (mostly needs admin or a browser audit)
    checks.append(_check("User application hardening", "MANUAL",
        "Needs a browser and Windows-features review that a non-admin tool cannot fully do",
        "Removes features attackers abuse, like old PowerShell 2.0, browser ads and Java in browsers.",
        "Check: PowerShell 2.0 and .NET 3.5 features off, browser blocks ads and pop-ups, Internet Explorer not used."))

    # 5. Restrict administrative privileges
    admin = f.get("user_is_admin")
    if admin is None:
        status, ev = "UNKNOWN", "Could not read group membership"
    elif admin:
        status, ev = "FAIL", "Your everyday account is a local Administrator"
    else:
        status, ev = "PASS", "Your everyday account is a standard (non-admin) user"
    checks.append(_check("Restrict administrative privileges", status, ev,
        "Malware runs with your permissions: on an admin account it can change the whole system.",
        "Create a separate admin account and use a standard account for daily work and browsing."))

    # 6. Patch operating systems (ASD maturity level one: workstations within one month)
    last, caption = f.get("last_update"), f.get("os_caption") or "Windows"
    if "Windows 10" in caption:
        status = "FAIL"
        ev = f"{caption}: Windows 10 is past end of support unless covered by paid Extended Security Updates"
    elif not last:
        status, ev = "UNKNOWN", f"{caption}: could not read the last installed update"
    else:
        age = (datetime.now() - datetime.strptime(last, "%Y-%m-%d")).days
        status = "PASS" if age <= 30 else "WARN" if age <= 60 else "FAIL"
        ev = f"{caption}: last update {f.get('last_update_kb', '')} installed {age} days ago ({last})"
    checks.append(_check("Patch operating systems", status, ev,
        "Unpatched Windows is one of the most common ways attackers get in.",
        "Settings > Windows Update > Check for updates. ASD expects workstation OS patches within one month."))

    # 7. Multi-factor authentication (an account setting, not a device setting)
    checks.append(_check("Multi-factor authentication", "MANUAL",
        "MFA is set on your online accounts, so it can't be read from this device",
        "Stolen passwords are useless without the second factor.",
        "Turn on MFA (an authenticator app or passkey) for Microsoft, Google, GitHub, banking and uni accounts."))

    # 8. Regular backups
    if f.get("file_history_used"):
        status, ev = "PASS", "File History has backed up this account"
    elif (f.get("docs_in_onedrive") or f.get("desktop_in_onedrive")) and f.get("onedrive_running"):
        status, ev = "WARN", "Documents/Desktop sync to OneDrive (sync with version history, not a full separate backup)"
    elif f.get("docs_in_onedrive") is None:
        status, ev = "UNKNOWN", "Could not check backup settings"
    else:
        status, ev = "FAIL", "No File History or OneDrive folder backup detected"
    checks.append(_check("Regular backups", status, ev,
        "Backups are what let you recover from ransomware or a dead drive.",
        "Turn on OneDrive folder backup or File History, and keep an offline copy of important files."))
    return checks


def _extra_hardening(f: dict) -> list[dict]:
    """Common endpoint baseline checks outside the Essential Eight."""
    checks = []

    products = [_decode_av(p) for p in (f.get("av_products") or [])]
    active = [p for p in products if p["enabled"]]
    if f.get("av_enabled") and f.get("av_realtime"):
        age = f.get("av_sig_age_days")
        status = "PASS" if age is None or age <= 3 else "WARN"
        ev = f"Microsoft Defender on, real-time protection on, signatures {age} day(s) old"
    elif active:
        outdated = [p["name"] for p in active if p["up_to_date"] is False]
        status = "WARN" if outdated else "PASS"
        note = f.get("defender_detail_error")
        ev = (f"(Defender details unavailable: {str(note)[:90]}) " if note else "") + "Windows Security reports: " + ", ".join(
            f"{p['name']} ({'on' if p['enabled'] else 'off'}, "
            f"{'signatures up to date' if p['up_to_date'] else 'signatures OUT OF DATE' if p['up_to_date'] is False else 'signature status unknown'})"
            for p in active)
    elif products:
        status = "FAIL"
        ev = "Antivirus installed but switched off: " + ", ".join(p["name"] for p in products)
    elif f.get("av_enabled") is None:
        status, ev = "UNKNOWN", "Could not read antivirus status"
    else:
        status, ev = "FAIL", "No active real-time antivirus found"
    checks.append(_check("Antivirus", status, ev, "Blocks known malware in real time.",
                         "Windows Security > Virus & threat protection: turn on real-time protection and update."))

    profiles = f.get("firewall") or []
    off = [p["name"] for p in profiles if str(p.get("enabled")).lower() not in ("true", "1")]
    if not profiles:
        status, ev = "UNKNOWN", "Could not read firewall profiles"
    else:
        status = "FAIL" if off else "PASS"
        ev = f"Firewall off for: {', '.join(off)}" if off else "Firewall on for Domain, Private and Public networks"
    checks.append(_check("Firewall", status, ev, "Blocks unwanted incoming network connections.",
                         "Windows Security > Firewall & network protection: turn every profile on."))

    bl = f.get("bitlocker")
    status, ev = _BITLOCKER.get(bl, ("UNKNOWN", "Not reported (Windows Home may only offer Device Encryption)"))
    checks.append(_check("Disk encryption (BitLocker)", status, f"System drive: {ev}",
        "If the laptop is lost or stolen, encryption keeps your files unreadable.",
        "Settings > Privacy & security > Device encryption (or BitLocker), and save the recovery key safely."))

    sb = f.get("secure_boot")
    status = {1: "PASS", 0: "FAIL"}.get(sb, "UNKNOWN")
    ev = {1: "Secure Boot is on", 0: "Secure Boot is off"}.get(sb, "Not reported (legacy BIOS or blocked)")
    checks.append(_check("Secure Boot", status, ev, "Stops boot-level malware (rootkits) loading before Windows.",
                         "Turn Secure Boot on in the UEFI/BIOS settings."))

    lua, prompt = f.get("uac_enable_lua"), f.get("uac_admin_prompt")
    if lua == 0:
        status, ev = "FAIL", "User Account Control is disabled"
    elif prompt == 0:
        status, ev = "WARN", "UAC elevates admins without asking"
    elif lua is None:
        status, ev = "UNKNOWN", "Could not read UAC settings"
    else:
        status, ev = "PASS", "User Account Control is on and prompts before admin changes"
    checks.append(_check("User Account Control (UAC)", status, ev,
        "Makes programs ask permission before making system-wide changes.",
        "Control Panel > User Accounts > Change User Account Control settings: use the default level or higher."))

    rdp = f.get("rdp_deny")
    status = {1: "PASS", 0: "WARN"}.get(rdp, "UNKNOWN")
    ev = {1: "Remote Desktop is off", 0: "Remote Desktop is on"}.get(rdp, "Could not read Remote Desktop setting")
    checks.append(_check("Remote Desktop exposure", status, ev,
        "An exposed Remote Desktop is a favourite target for password-guessing attacks.",
        "Settings > System > Remote Desktop: turn it off unless you need it."))

    present, start = f.get("smb1_client_present"), f.get("smb1_client_start")
    if present is False or start == 4:
        status, ev = "PASS", "SMBv1 client is disabled or removed"
    elif present is None:
        status, ev = "UNKNOWN", "Could not read SMBv1 setting"
    else:
        status, ev = "FAIL", "SMBv1 client is enabled"
    checks.append(_check("SMBv1 disabled", status, ev,
        "SMBv1 is the outdated file-sharing protocol abused by WannaCry ransomware.",
        "Turn Windows features on or off > untick 'SMB 1.0/CIFS File Sharing Support'."))
    return checks


def _security_posture() -> dict:
    ok, out = _run_powershell(_SECURITY_SCRIPT, timeout=60)
    if not ok:
        return {"supported": True, "error": out[:300]}
    try:
        facts = json.loads(out) if out else {}
    except json.JSONDecodeError:
        return {"supported": True, "error": "Could not read the security check output."}
    if not isinstance(facts, dict):
        return {"supported": True, "error": "Unexpected security check output."}
    # PowerShell may hand back one item instead of a list, or numbers as text
    for key in ("firewall", "av_products"):
        if isinstance(facts.get(key), (dict, str)):
            facts[key] = [facts[key]]
    for key in ("bitlocker", "secure_boot", "rdp_deny", "smb1_client_start", "sac_state",
                "wdac_usermode", "uac_enable_lua", "uac_admin_prompt", "av_sig_age_days"):
        try:
            facts[key] = int(facts[key]) if facts.get(key) not in (None, "") else None
        except (TypeError, ValueError):
            facts[key] = None
    facts["office_macros"] = {app: (int(v) if str(v).isdigit() else None)
                              for app, v in (facts.get("office_macros") or {}).items()}
    e8, extra = _essential_eight(facts), _extra_hardening(facts)
    scored = [c for c in e8 + extra if c["status"] in ("PASS", "WARN", "FAIL")]
    points = sum(1 if c["status"] == "PASS" else 0.5 if c["status"] == "WARN" else 0 for c in scored)
    score = round(100 * points / len(scored)) if scored else None
    rating = (None if score is None else "Strong" if score >= 85 else
              "Fair" if score >= 60 else "Needs attention")
    top_fixes = [f"{c['control']}: {c['how_to_fix']}" for c in e8 + extra
                 if c["status"] == "FAIL" and "how_to_fix" in c]
    return {
        "supported": True,
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "score": score,
        "rating": rating,
        "summary": {s: sum(c["status"] == s for c in e8 + extra)
                    for s in ("PASS", "WARN", "FAIL", "UNKNOWN", "MANUAL", "N/A")},
        "essential_eight": e8,
        "additional_hardening": extra,
        "top_fixes": top_fixes,
        "disclaimer": ("Indicative self-check of one Windows device, loosely aligned to the ASD Essential "
                       "Eight. It is not a formal Essential Eight assessment and does not assign a maturity level."),
    }


@mcp.tool()
def security_posture_check() -> dict:
    """Check this Windows PC's security setup against the Australian Signals
    Directorate (ASD) Essential Eight, plus baseline hardening (antivirus,
    firewall, disk encryption, Secure Boot, UAC, Remote Desktop, SMBv1).
    Returns PASS / WARN / FAIL per control with evidence, why it matters and
    how to fix it, plus an overall score. Use this when the user asks if their
    computer is secure, safe or hardened. Windows only; read-only; no admin
    needed; nothing is changed."""
    if not IS_WINDOWS:
        return {"supported": False, "message": "The security posture check is Windows-only for now."}
    return _security_posture()


# 2) Start the server. 'stdio' means the AI app talks to it
#    through standard input/output (the simplest transport).
if __name__ == "__main__":
    mcp.run(transport="stdio")
