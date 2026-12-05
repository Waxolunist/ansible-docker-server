import json
from dataclasses import asdict

from .classify import ACT_NOW, CAN_UPDATE, PINNED, SEVERITY_RANK, SHOULD_UPDATE, STATUSES
from .scan import LAYERS

TITLES = {
    ACT_NOW: "Act now",
    SHOULD_UPDATE: "Should update",
    CAN_UPDATE: "Can update",
    PINNED: "Pinned",
}
MAX_LISTED_IDS = 5


def escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", " ").replace('"', '\\"')


def priority(finding):
    return (STATUSES.index(finding.status) + 1) * 10 + 4 - max(SEVERITY_RANK.get(finding.severity, 0), 0)


def labels(**values):
    return "{" + ",".join(f'{k}="{escape(v)}"' for k, v in values.items()) + "}"


def metrics(results, state, finished_at, duration):
    lines = []

    def family(name, kind, help_text):
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} {kind}")

    family("update_findings", "gauge", "Findings per host, layer and status.")
    for result in results:
        for layer in LAYERS:
            for status in STATUSES:
                count = sum(1 for f in result.findings if f.layer == layer and f.status == status)
                lines.append(f"update_findings{labels(host=result.host, layer=layer, status=status)} {count}")

    family("update_finding", "gauge", "One series per finding, the value is the number of vulnerabilities.")
    for result in results:
        for f in result.findings:
            lines.append("update_finding" + labels(
                host=f.host, layer=f.layer, target=f.target, component=f.component,
                installed=f.installed, fixed=f.fixed, latest=f.latest, status=f.status,
                severity=f.severity, cves=" ".join(f.vulnerabilities),
                note=f.pin_reason or f.note, priority=priority(f),
            ) + f" {len(f.vulnerabilities)}")

    family("update_unfixed_minor_vulnerabilities", "gauge", "Low or unknown severity vulnerabilities without a fix.")
    for result in results:
        for layer, count in sorted(result.unfixed_minor.items()):
            lines.append(f"update_unfixed_minor_vulnerabilities{labels(host=result.host, layer=layer)} {count}")

    family("update_os_eol_days", "gauge", "Days until the OS release loses regular or security support.")
    for result in results:
        for support, days in sorted(result.eol_days.items()):
            lines.append(f"update_os_eol_days{labels(host=result.host, release=result.release, support=support)} {days}")

    family("update_reboot_required", "gauge", "1 when the host needs a reboot for installed updates.")
    for result in results:
        if result.reboot_required is not None:
            lines.append(f"update_reboot_required{labels(host=result.host)} {int(result.reboot_required)}")

    family("update_running_containers", "gauge", "Running containers seen on the host.")
    for result in results:
        lines.append(f"update_running_containers{labels(host=result.host)} {result.containers}")

    family("update_scan_errors", "gauge", "Errors of the last scan per host and layer.")
    for result in results:
        for layer in LAYERS:
            lines.append(f"update_scan_errors{labels(host=result.host, layer=layer)} {len(result.errors.get(layer, []))}")

    family("update_scan_last_success_timestamp_seconds", "gauge", "When each host and layer was last scanned.")
    for (host, layer), stamp in sorted(state.items()):
        lines.append(f"update_scan_last_success_timestamp_seconds{labels(host=host, layer=layer)} {stamp:.0f}")

    family("update_scan_last_run_timestamp_seconds", "gauge", "When the last scan finished.")
    lines.append(f"update_scan_last_run_timestamp_seconds {finished_at:.0f}")
    family("update_scan_duration_seconds", "gauge", "How long the last scan took.")
    lines.append(f"update_scan_duration_seconds {duration:.1f}")
    return "\n".join(lines) + "\n"


def as_json(results, finished_at):
    return json.dumps({
        "finished_at": finished_at,
        "hosts": [
            {
                "host": r.host,
                "release": r.release,
                "eol_days": r.eol_days,
                "reboot_required": r.reboot_required,
                "errors": r.errors,
                "findings": [asdict(f) for f in sorted(r.findings, key=sort_key)],
            }
            for r in results
        ],
    }, indent=2)


def sort_key(finding):
    return (STATUSES.index(finding.status), finding.host, finding.layer, finding.target, finding.component)


def cell(value):
    return str(value).replace("|", "\\|")


def markdown(results, finished_at_text):
    findings = sorted((f for r in results for f in r.findings), key=sort_key)
    lines = [f"# Update report, {finished_at_text}", ""]
    for r in results:
        eol_text = ", ".join(f"{k} support {v} days" for k, v in sorted(r.eol_days.items()))
        lines.append(f"- **{r.host}**: {r.release or 'unknown'}"
                     + (f" ({eol_text})" if eol_text else "")
                     + (", reboot required" if r.reboot_required else ""))
        for layer, messages in sorted(r.errors.items()):
            for message in messages:
                lines.append(f"  - scan error ({layer}): {message}")
    for status in STATUSES:
        group = [f for f in findings if f.status == status]
        if not group:
            continue
        lines += ["", f"## {TITLES[status]} ({len(group)})", "",
                  "| Host | Layer | Target | Component | Installed | Fixed | Latest | Severity | CVEs | Note |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for f in group:
            ids = ", ".join(f.vulnerabilities[:MAX_LISTED_IDS])
            if len(f.vulnerabilities) > MAX_LISTED_IDS:
                ids += f" (+{len(f.vulnerabilities) - MAX_LISTED_IDS})"
            lines.append("| " + " | ".join(cell(v) for v in (
                f.host, f.layer, f.target, f.component, f.installed, f.fixed, f.latest,
                f.severity, ids, f.pin_reason or f.note)) + " |")
    return "\n".join(lines) + "\n"
