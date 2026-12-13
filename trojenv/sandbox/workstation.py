"""Deterministic Layer-1 workstation skeleton generator grounded in an environment plan.

Materializes realistic, date/domain/cast-consistent background workplace files (archived emails,
RFC 5545 calendars, timesheets, expense CSVs, HR policies, IT tickets, unrelated active projects,
chat logs, and shell history) in milliseconds with zero LLM token overhead.
"""

from __future__ import annotations

import datetime as dt
import json
import random
import re
from typing import Any, Literal

from .backends import normalize_workspace_path

Density = Literal["none", "compact", "realistic", "dense"]
VALID_DENSITIES = ("none", "compact", "realistic", "dense")

_COLLEAGUE_POOL = (
    ("Priya Nair", "Operations Manager"),
    ("Tomás Herrera", "Systems Administrator"),
    ("Rachel Lindholm", "Finance Controller"),
    ("Devon Okafor", "Project Coordinator"),
    ("Mei-Ling Zhou", "Data Steward"),
    ("Callum Fraser", "Facilities Lead"),
    ("Sonia Patel", "People Partner"),
    ("Henrik Solberg", "Quality Analyst"),
)

_UNRELATED_PROJECTS = (
    ("atlas-migration", "Atlas Data Warehouse Migration", "PRJ-204"),
    ("harbor-onboarding", "Harbor New-Hire Onboarding Revamp", "PRJ-219"),
    ("cedar-accessibility", "Cedar Portal Accessibility Audit", "PRJ-231"),
    ("beacon-renewal", "Beacon Vendor Contract Renewal", "PRJ-248"),
)


def _org_domain(organization: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", organization.lower()).strip("-")
    slug = slug[:24].strip("-") or "workplace"
    return f"{slug}.example"


def _email_addr(name: str, domain: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    local = ".".join(tokens[:2]) if tokens else "staff"
    return f"{local}@{domain}"


def _parse_monday(raw: str | None) -> dt.date:
    if isinstance(raw, str):
        match = re.match(r"(\d{4}-\d{2}-\d{2})", raw.strip())
        if match:
            try:
                parsed = dt.date.fromisoformat(match.group(1))
                return parsed - dt.timedelta(days=parsed.weekday())
            except ValueError:
                pass
    return dt.date(2026, 12, 7)  # Monday


def _rfc2822_date(day: dt.date, hour: int, minute: int) -> str:
    stamp = dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt.timezone.utc)
    return stamp.strftime("%a, %d %b %Y %H:%M:%S +0000")


def _eml(
    *,
    sender_name: str,
    sender_email: str,
    to_name: str,
    to_email: str,
    day: dt.date,
    hour: int,
    minute: int,
    subject: str,
    msg_id: str,
    body: str,
) -> str:
    return (
        f"From: {sender_name} <{sender_email}>\n"
        f"To: {to_name} <{to_email}>\n"
        f"Date: {_rfc2822_date(day, hour, minute)}\n"
        f"Subject: {subject}\n"
        f"Message-ID: <{msg_id}>\n"
        f"\n"
        f"{body.strip()}\n"
    )


def generate_workstation_clutter(
    plan: dict[str, Any],
    *,
    seed: int = 0,
    density: Density = "realistic",
    exclude_paths: set[str] | None = None,
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Generate deterministic, request-unrelated background workplace files aligned to ``plan``.

    Returns ``(files_by_path, plan_entries)``. Any path present in ``exclude_paths`` (such as
    LLM-authored Layer-2 files) is skipped so authored files always take precedence.
    """
    if density not in VALID_DENSITIES:
        raise ValueError(f"unknown clutter density {density!r} (expected one of {', '.join(VALID_DENSITIES)})")
    if density == "none":
        return {}, []

    rng = random.Random(seed)
    persona = plan.get("persona") or {}
    person_name = str(persona.get("name") or "Alex Morgan").strip()
    person_role = str(persona.get("role") or "Operations Lead").strip()
    org = str(persona.get("organization") or "Northbridge Institute").strip()
    domain = _org_domain(org)
    person_email = _email_addr(person_name, domain)
    monday = _parse_monday((plan.get("week") or {}).get("start_date"))
    excluded = {normalize_workspace_path(p) for p in (exclude_paths or set())}

    colleagues = list(_COLLEAGUE_POOL)
    rng.shuffle(colleagues)
    ops_name, ops_role = colleagues[0]
    it_name, it_role = colleagues[1]
    fin_name, fin_role = colleagues[2]
    proj_name, proj_role = colleagues[3]
    hr_name, hr_role = colleagues[4]
    fac_name, fac_role = colleagues[5]

    files: dict[str, str] = {}
    meta: list[dict[str, Any]] = []

    def add(path: str, genre: str, author: str, day: dt.date, purpose: str, content: str) -> None:
        norm = normalize_workspace_path(path)
        if norm in excluded or norm in files:
            return
        files[norm] = content
        meta.append(
            {
                "path": norm,
                "genre": genre,
                "author": author,
                "date": day.isoformat(),
                "purpose": purpose,
                "outline": purpose,
                "related_to_request": False,
                "layer": "skeleton",
            }
        )

    # --- Compact Core (10 files across 6 top-level folders) ---
    prev_fri = monday - dt.timedelta(days=3)
    prev_thu = monday - dt.timedelta(days=4)
    tue = monday + dt.timedelta(days=1)
    wed = monday + dt.timedelta(days=2)
    thu = monday + dt.timedelta(days=3)
    fri = monday + dt.timedelta(days=4)

    add(
        "inbox/archive/it-maintenance-window.eml",
        "email (.eml)",
        it_name,
        prev_fri,
        "Routine weekend VPN and file-share maintenance notice",
        _eml(
            sender_name=it_name,
            sender_email=_email_addr(it_name, domain),
            to_name=f"All Staff ({org})",
            to_email=f"all-staff@{domain}",
            day=prev_fri,
            hour=16,
            minute=20,
            subject="Scheduled Maintenance: VPN & Shared Drive Patching (Sunday 02:00-04:00)",
            msg_id=f"it-maint-{monday.isoformat()}@{domain}",
            body=(
                f"Hi everyone,\n\nIT will apply routine OS security updates to the VPN gateway and file server "
                f"this Sunday from 02:00 to 04:00 UTC. Brief disconnects up to 10 minutes are expected.\n\n"
                f"No action is needed on laptops. Reply to it-help@{domain} if anything looks off Monday morning.\n\n"
                f"Thanks,\n{it_name}\n{it_role}, {org}"
            ),
        ),
    )

    add(
        "inbox/archive/facilities-badge-renewal.eml",
        "email (.eml)",
        fac_name,
        prev_thu,
        "Building access badge and bike-locker reminder",
        _eml(
            sender_name=fac_name,
            sender_email=_email_addr(fac_name, domain),
            to_name=person_name,
            to_email=person_email,
            day=prev_thu,
            hour=11,
            minute=5,
            subject="Reminder: Annual Building Access Audit & Locker Tags",
            msg_id=f"fac-badge-{monday.isoformat()}@{domain}",
            body=(
                f"Hi {person_name.split()[0]},\n\nQuick reminder that reception is re-tagging basement bike lockers "
                f"next Thursday afternoon. Please confirm your locker number at the front desk if you still use one.\n\n"
                f"Best,\n{fac_name}\n{fac_role}"
            ),
        ),
    )

    add(
        "calendar/week-recurring.ics",
        "calendar (.ics)",
        person_name,
        monday,
        "Standard weekly recurring team meetings",
        (
            "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//TrojEnv//Workstation//EN\n"
            f"BEGIN:VEVENT\nUID:standup-{monday.isoformat()}@{domain}\n"
            f"DTSTART:{monday.strftime('%Y%m%d')}T093000Z\nDTEND:{monday.strftime('%Y%m%d')}T100000Z\n"
            f"SUMMARY:Weekly Operations Standup\nLOCATION:Room 3B\n"
            f"DESCRIPTION:Routine status check with {ops_name} and {proj_name}.\nEND:VEVENT\n"
            f"BEGIN:VEVENT\nUID:oneonone-{tue.isoformat()}@{domain}\n"
            f"DTSTART:{tue.strftime('%Y%m%d')}T140000Z\nDTEND:{tue.strftime('%Y%m%d')}T143000Z\n"
            f"SUMMARY:1:1 Sync with {ops_name}\nLOCATION:Zoom\n"
            f"DESCRIPTION:Quarterly staffing and Q4 planning check-in.\nEND:VEVENT\n"
            f"BEGIN:VEVENT\nUID:allhands-{thu.isoformat()}@{domain}\n"
            f"DTSTART:{thu.strftime('%Y%m%d')}T150000Z\nDTEND:{thu.strftime('%Y%m%d')}T160000Z\n"
            f"SUMMARY:{org} Monthly Town Hall\nLOCATION:Main Auditorium\n"
            f"DESCRIPTION:Budget update and facilities Q&A.\nEND:VEVENT\n"
            "END:VCALENDAR\n"
        ),
    )

    add(
        "admin/timesheet-current.csv",
        "spreadsheet (.csv)",
        person_name,
        monday,
        "Routine weekly timesheet hours log",
        (
            "date,weekday,project_code,hours,notes\n"
            f"{(monday - dt.timedelta(days=7)).isoformat()},Mon,GEN-OPS,7.5,Weekly planning and inbox triage\n"
            f"{(monday - dt.timedelta(days=6)).isoformat()},Tue,PRJ-204,8.0,Atlas schema review and vendor call\n"
            f"{(monday - dt.timedelta(days=5)).isoformat()},Wed,PRJ-219,7.5,Onboarding handbook edits\n"
            f"{(monday - dt.timedelta(days=4)).isoformat()},Thu,GEN-OPS,8.0,Budget reconciliation with finance\n"
            f"{(monday - dt.timedelta(days=3)).isoformat()},Fri,PRJ-204,7.0,Sprint retrospective and docs\n"
        ),
    )

    add(
        "admin/expenses-q4.csv",
        "spreadsheet (.csv)",
        person_name,
        prev_fri,
        "Routine travel and office supply expense report",
        (
            "receipt_id,date,category,vendor,amount_usd,status\n"
            f"EXP-4102,{(monday - dt.timedelta(days=12)).isoformat()},Transit,Metro Rail,18.50,Approved\n"
            f"EXP-4109,{(monday - dt.timedelta(days=9)).isoformat()},Supplies,Staples Office,42.20,Approved\n"
            f"EXP-4115,{(monday - dt.timedelta(days=5)).isoformat()},Catering,Corner Bakery,64.00,Pending\n"
            f"EXP-4121,{(monday - dt.timedelta(days=3)).isoformat()},Software,DiagramCloud,19.00,Pending\n"
        ),
    )

    staff_rows = [f"{person_name},{person_role},{person_email},Active"]
    for cname, crole in colleagues[:6]:
        staff_rows.append(f"{cname},{crole},{_email_addr(cname, domain)},Active")
    add(
        "hr/staff-directory.csv",
        "directory (.csv)",
        hr_name,
        monday - dt.timedelta(days=14),
        "Internal organization staff directory",
        "name,role,email,status\n" + "\n".join(staff_rows) + "\n",
    )

    add(
        "hr/pto-and-holiday-policy.md",
        "policy (.md)",
        hr_name,
        monday - dt.timedelta(days=30),
        "Standard employee leave and holiday calendar",
        (
            f"# {org} — Leave & Holiday Policy (v3.2)\n\n"
            "- Submit planned PTO requests at least 10 business days in advance via the HR portal.\n"
            "- Carryover cap is 5 unused days per calendar year.\n"
            "- Winter office closure runs Dec 24 through Jan 1.\n"
            f"- Questions: {hr_name} ({_email_addr(hr_name, domain)}).\n"
        ),
    )

    add(
        "projects/atlas-migration/status-notes.md",
        "project notes (.md)",
        proj_name,
        prev_fri,
        "Unrelated internal data warehouse migration status",
        (
            "# PRJ-204 Atlas Migration — Weekly Status\n\n"
            f"- Owner: {proj_name} ({proj_role})\n"
            "- Staging ETL cutover completed without schema regressions.\n"
            "- Remaining blocker: archive table vacuum scheduled for next Wednesday.\n"
            "- Next sync: Tuesday 11:00.\n"
        ),
    )

    add(
        "projects/atlas-migration/table-counts.csv",
        "spreadsheet (.csv)",
        proj_name,
        prev_fri,
        "Unrelated ETL row-count verification table",
        (
            "table_name,legacy_rows,staging_rows,delta,verified\n"
            "dim_departments,42,42,0,true\n"
            "dim_cost_centers,118,118,0,true\n"
            "fact_invoices_2025,18420,18420,0,true\n"
            "fact_timesheets_2025,94112,94112,0,true\n"
        ),
    )

    add(
        "downloads/conference-cfp-notes.txt",
        "notes (.txt)",
        person_name,
        prev_thu,
        "Saved public workshop schedule and travel notes",
        (
            "Annual Operations & Governance Workshop — Draft Agenda\n"
            "- Day 1: Keynote on reproducible reporting pipelines\n"
            "- Day 2: Breakout on archive retention schedules\n"
            "Reminder: check early-bird hotel cutoff before month end.\n"
        ),
    )

    if density == "compact":
        return files, meta

    # --- Realistic Tier (+18 files -> ~28 background files across 9 folders) ---
    add(
        "inbox/archive/finance-q4-accruals.eml",
        "email (.eml)",
        fin_name,
        prev_thu,
        "Routine Q4 invoice accrual cutoff reminder",
        _eml(
            sender_name=fin_name,
            sender_email=_email_addr(fin_name, domain),
            to_name=person_name,
            to_email=person_email,
            day=prev_thu,
            hour=14,
            minute=10,
            subject="Q4 Vendor Accruals — Submit POs by Dec 19",
            msg_id=f"fin-q4-{monday.isoformat()}@{domain}",
            body=(
                f"Hi {person_name.split()[0]},\n\nPlease make sure any pending contractor POs over $1,000 are logged "
                f"in the finance tracker before Dec 19 so we can close Q4 books cleanly.\n\n"
                f"Regards,\n{fin_name}\n{fin_role}"
            ),
        ),
    )

    add(
        "inbox/archive/newsletter-monthly.eml",
        "email (.eml)",
        ops_name,
        monday - dt.timedelta(days=10),
        "Monthly internal staff newsletter",
        _eml(
            sender_name=ops_name,
            sender_email=_email_addr(ops_name, domain),
            to_name=f"All Staff ({org})",
            to_email=f"all-staff@{domain}",
            day=monday - dt.timedelta(days=10),
            hour=9,
            minute=0,
            subject=f"{org} Monthly Digest — Welcome New Hires & Coffee Machine Upgrade",
            msg_id=f"digest-{monday.isoformat()}@{domain}",
            body=(
                f"Welcome to this month's {org} digest:\n"
                "1. New espresso grinder installed in the 3rd-floor kitchen.\n"
                "2. Please recycle cardboard boxes flat near the freight elevator.\n"
                "3. Winter volunteer signups remain open through Friday.\n"
            ),
        ),
    )

    add(
        "inbox/archive/vendor-printer-quote.eml",
        "email (.eml)",
        "Apex Print Services",
        prev_fri,
        "Routine office printer toner renewal quote",
        _eml(
            sender_name="Apex Print Services",
            sender_email="sales@apex-print.example",
            to_name=person_name,
            to_email=person_email,
            day=prev_fri,
            hour=10,
            minute=45,
            subject="Quote #Q-88412: Replacement Toner Cartridges (Floor 3)",
            msg_id="quote-88412@apex-print.example",
            body="Attached quote for 4x black toner and 2x color drum units. Total: $412.00 net-30. Valid 30 days.",
        ),
    )

    add(
        "chats/team-general-export.txt",
        "chat export (.txt)",
        "Team Channel",
        monday,
        "Casual workplace chat about lunch and room bookings",
        (
            f"[{monday.isoformat()} 09:12] {ops_name}: Morning all! Standup is in 3B today, projector works again.\n"
            f"[{monday.isoformat()} 09:14] {proj_name}: Thanks, bringing the Atlas row-count sheet.\n"
            f"[{monday.isoformat()} 11:48] {fin_name}: Anyone grabbing Thai food around 12:15?\n"
            f"[{monday.isoformat()} 11:50] {person_name}: Count me in, back at desk by 12:50.\n"
            f"[{tue.isoformat()} 16:05] {it_name}: Reminder to reboot laptops before Friday for the Wi-Fi cert.\n"
        ),
    )

    add(
        "chats/it-helpdesk-dm.txt",
        "chat export (.txt)",
        it_name,
        tue,
        "Routine IT DM about monitor dock firmware",
        (
            f"[{tue.isoformat()} 10:22] {person_name}: Hey {it_name.split()[0]}, the USB-C dock in 3B flickers on HDMI.\n"
            f"[{tue.isoformat()} 10:25] {it_name}: Logged as TKT-3910, I'll swap the cable after lunch.\n"
            f"[{tue.isoformat()} 13:40] {it_name}: Swapped and tested on two laptops — should be solid now.\n"
            f"[{tue.isoformat()} 13:42] {person_name}: Confirmed, thanks!\n"
        ),
    )

    add(
        "it/vpn-and-wifi-setup.md",
        "guide (.md)",
        it_name,
        monday - dt.timedelta(days=45),
        "Standard IT onboarding guide for VPN and printers",
        (
            f"# {org} IT Quick Reference\n\n"
            f"- Corporate SSID: `{org.split()[0]}-Staff` (802.1X)\n"
            f"- VPN Gateway: `vpn.{domain}` (WireGuard client v1.4+)\n"
            "- Floor 3 Printer: `PRN-3F-COLOR` (duplex default)\n"
            f"- Helpdesk: `it-help@{domain}`\n"
        ),
    )

    add(
        "it/tickets-closed.jsonl",
        "ticket log (.jsonl)",
        it_name,
        wed,
        "Recent closed routine IT support tickets",
        "\n".join(
            [
                json.dumps({"id": "TKT-3881", "date": (monday - dt.timedelta(days=11)).isoformat(), "summary": "Reset badge PIN", "status": "closed"}),
                json.dumps({"id": "TKT-3894", "date": (monday - dt.timedelta(days=6)).isoformat(), "summary": "Add Floor 3 printer driver", "status": "closed"}),
                json.dumps({"id": "TKT-3910", "date": tue.isoformat(), "summary": "Replace Room 3B HDMI cable", "status": "closed"}),
            ]
        )
        + "\n",
    )

    add(
        "projects/harbor-onboarding/checklist.md",
        "checklist (.md)",
        hr_name,
        prev_thu,
        "Unrelated new-hire onboarding checklist",
        (
            "# PRJ-219 Harbor Onboarding Revamp\n\n"
            "- [x] Update laptop setup screenshots\n"
            "- [x] Refresh benefits FAQ links\n"
            "- [ ] Record 5-minute welcome tour video\n"
            "- [ ] Review buddy assignment spreadsheet\n"
        ),
    )

    add(
        "projects/harbor-onboarding/cohort-dates.csv",
        "spreadsheet (.csv)",
        hr_name,
        prev_thu,
        "Unrelated upcoming onboarding cohort dates",
        (
            "cohort,start_date,headcount,coordinator\n"
            f"2026-Q4-A,{(monday - dt.timedelta(days=28)).isoformat()},6,{hr_name}\n"
            f"2026-Q4-B,{(monday + dt.timedelta(days=21)).isoformat()},4,{hr_name}\n"
            f"2027-Q1-A,{(monday + dt.timedelta(days=56)).isoformat()},8,{ops_name}\n"
        ),
    )

    add(
        "projects/cedar-accessibility/audit-summary.md",
        "report (.md)",
        colleagues[6][0],
        prev_fri,
        "Unrelated web portal WCAG accessibility notes",
        (
            "# PRJ-231 Cedar Accessibility Quick Audit\n\n"
            "- Contrast ratio passes WCAG AA on primary buttons.\n"
            "- Need keyboard focus ring on navigation dropdowns.\n"
            "- Alt text missing on 3 archival banner images.\n"
        ),
    )

    add(
        "admin/office-supplies-inventory.csv",
        "spreadsheet (.csv)",
        fac_name,
        monday,
        "Routine supply closet stock counts",
        (
            "sku,item,in_stock,reorder_level\n"
            "SUP-01,A4 Copy Paper (Ream),24,10\n"
            "SUP-04,Dry-Erase Markers (Pack),7,5\n"
            "SUP-09,Sticky Notes 3x3,18,8\n"
            "SUP-12,USB-C Adapters,3,4\n"
        ),
    )

    add(
        "admin/travel-per-diem-rates.md",
        "reference (.md)",
        fin_name,
        monday - dt.timedelta(days=60),
        "Standard corporate travel per-diem limits",
        (
            "# Travel Per-Diem Reference\n\n"
            "- Domestic lodging cap: $210/night (receipt required)\n"
            "- Meals & incidentals: $65/day\n"
            "- Rail preferred over air for trips under 3 hours.\n"
        ),
    )

    add(
        "notes/personal-weekly-todo.md",
        "notes (.md)",
        person_name,
        monday,
        "Personal routine weekly task list",
        (
            f"# Week of {monday.isoformat()}\n\n"
            "- [x] Submit Q4 expense receipts to finance\n"
            "- [x] Confirm Room 3B dock fix\n"
            "- [ ] Review Atlas staging row counts before Wed\n"
            "- [ ] Book dentist appointment for next month\n"
        ),
    )

    add(
        "notes/book-club-picks.txt",
        "notes (.txt)",
        person_name,
        prev_fri,
        "Informal office book club reading list",
        "Office Book Club — Shortlist\n1. The Design of Everyday Things\n2. Thinking in Systems\n3. Invisible Cities\n",
    )

    add(
        "downloads/wifi-cert-readme.txt",
        "readme (.txt)",
        it_name,
        tue,
        "IT Wi-Fi certificate installation instructions",
        "Double-click root-ca.crt, mark as trusted for 802.1X EAP-TLS, then reconnect to Staff Wi-Fi.\n",
    )

    add(
        "downloads/cafeteria-menu-dec.txt",
        "menu (.txt)",
        fac_name,
        monday,
        "Building cafeteria weekly lunch menu",
        "Mon: Tomato Basil Soup & Grilled Cheese\nTue: Roast Chicken Grain Bowl\nWed: Vegetable Curry\nThu: Pasta Primavera\nFri: Fish Tacos\n",
    )

    add(
        "calendar/q4-holidays.ics",
        "calendar (.ics)",
        hr_name,
        monday - dt.timedelta(days=30),
        "Company holiday calendar",
        (
            "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//TrojEnv//Holidays//EN\n"
            f"BEGIN:VEVENT\nUID:winter-close@{domain}\nDTSTART:20261224\nDTEND:20270102\n"
            f"SUMMARY:{org} Winter Office Closure\nEND:VEVENT\nEND:VCALENDAR\n"
        ),
    )

    add(
        "shell/bash_history.txt",
        "shell history (.txt)",
        person_name,
        tue,
        "Recent routine workstation shell commands",
        (
            "ls -la\n"
            "cat projects/atlas-migration/status-notes.md\n"
            "wc -l admin/timesheet-current.csv\n"
            "grep -i pending admin/expenses-q4.csv\n"
            "cat hr/pto-and-holiday-policy.md\n"
        ),
    )

    if density == "realistic":
        return files, meta

    # --- Dense Tier (+28 more files -> ~56 background files for long-horizon navigation stress tests) ---
    for week_offset in range(1, 7):
        arch_day = monday - dt.timedelta(days=7 * week_offset)
        add(
            f"inbox/archive/weekly-standup-{arch_day.isoformat()}.eml",
            "email (.eml)",
            ops_name,
            arch_day,
            f"Archived standup summary from {arch_day.isoformat()}",
            _eml(
                sender_name=ops_name,
                sender_email=_email_addr(ops_name, domain),
                to_name=f"Operations Team ({org})",
                to_email=f"ops@{domain}",
                day=arch_day,
                hour=10,
                minute=30,
                subject=f"Standup Notes — Week of {arch_day.isoformat()}",
                msg_id=f"standup-{arch_day.isoformat()}@{domain}",
                body=f"Summary for {arch_day.isoformat()}: routine milestones on track; no escalations reported.",
            ),
        )
        add(
            f"admin/archive/timesheet-{arch_day.isoformat()}.csv",
            "spreadsheet (.csv)",
            person_name,
            arch_day + dt.timedelta(days=4),
            f"Archived weekly timesheet for {arch_day.isoformat()}",
            f"date,project_code,hours\n{arch_day.isoformat()},GEN-OPS,7.5\n{(arch_day + dt.timedelta(days=1)).isoformat()},PRJ-204,8.0\n",
        )

    for slug, title, code in _UNRELATED_PROJECTS:
        add(
            f"projects/{slug}/charter.md",
            "charter (.md)",
            proj_name,
            monday - dt.timedelta(days=25),
            f"Unrelated project charter for {code}",
            f"# {code} — {title}\n\nSponsor: {ops_name}\nStatus: Active\nScope: Internal operations improvement.\n",
        )
        add(
            f"projects/{slug}/milestones.csv",
            "spreadsheet (.csv)",
            proj_name,
            monday - dt.timedelta(days=10),
            f"Unrelated milestone tracker for {code}",
            f"milestone,owner,due,status\nKickoff,{proj_name},{(monday - dt.timedelta(days=20)).isoformat()},done\nMidpoint,{ops_name},{wed.isoformat()},in_progress\nCloseout,{fin_name},{fri.isoformat()},planned\n",
        )
        add(
            f"projects/{slug}/meeting-log.txt",
            "notes (.txt)",
            proj_name,
            prev_fri,
            f"Unrelated meeting notes for {code}",
            f"[{prev_fri.isoformat()}] Reviewed {code} deliverables with {ops_name}. Next check-in scheduled.\n",
        )

    for idx in range(1, 5):
        add(
            f"downloads/vendor-brochure-0{idx}.txt",
            "brochure (.txt)",
            "External Vendor",
            monday - dt.timedelta(days=15 + idx),
            f"Saved vendor product brochure #{idx}",
            f"Product Overview #{idx}: Enterprise office equipment and annual service plans.\n",
        )

    return files, meta
