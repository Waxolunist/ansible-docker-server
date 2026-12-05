from dataclasses import dataclass, field, replace
from datetime import date
from fnmatch import fnmatchcase

ACT_NOW = "act_now"
SHOULD_UPDATE = "should_update"
CAN_UPDATE = "can_update"
PINNED = "pinned"
STATUSES = (ACT_NOW, SHOULD_UPDATE, CAN_UPDATE, PINNED)

SEVERITY_RANK = {"CRITICAL": 4, "HIGH": 3, "MEDIUM": 2, "LOW": 1, "UNKNOWN": 0, "": -1}
SERIOUS = ("CRITICAL", "HIGH")


@dataclass(frozen=True)
class Finding:
    host: str
    layer: str
    target: str
    component: str
    installed: str
    status: str
    severity: str = ""
    fixed: str = ""
    latest: str = ""
    vulnerabilities: tuple = ()
    note: str = ""
    pin_reason: str = ""

    def key(self):
        return (self.host, self.layer, self.target, self.component)


@dataclass
class PackageVulns:
    package: str
    installed: str
    vulns: list = field(default_factory=list)


def group_by_package(vulns, library=None):
    packages = {}
    for vuln in vulns:
        if library is not None and vuln.library != library:
            continue
        entry = packages.setdefault((vuln.package, vuln.installed), PackageVulns(vuln.package, vuln.installed))
        entry.vulns.append(vuln)
    return list(packages.values())


def top_severity(vulns):
    return max((v.severity for v in vulns), key=lambda s: SEVERITY_RANK.get(s, 0), default="")


def package_status(vulns, upgradable, actionable):
    fixed = [v for v in vulns if v.fixed]
    unfixed = [v for v in vulns if not v.fixed]
    if any(v.severity in SERIOUS for v in fixed):
        return ACT_NOW if actionable else SHOULD_UPDATE
    if any(v.severity == "MEDIUM" for v in fixed) or any(v.severity in SERIOUS for v in unfixed):
        return SHOULD_UPDATE
    if fixed or upgradable:
        return CAN_UPDATE
    return None


def fixed_version(vulns):
    ranked = sorted((v for v in vulns if v.fixed), key=lambda v: -SEVERITY_RANK.get(v.severity, 0))
    return ranked[0].fixed if ranked else ""


def package_finding(host, layer, target, package, upgrade, actionable):
    status = package_status(package.vulns, upgrade is not None, actionable)
    if status is None:
        return None
    relevant = [v for v in package.vulns if v.fixed or v.severity in SERIOUS + ("MEDIUM",)] or package.vulns
    return Finding(
        host=host,
        layer=layer,
        target=target,
        component=package.package,
        installed=package.installed,
        status=status,
        severity=top_severity(relevant),
        fixed=fixed_version(package.vulns),
        latest=upgrade.candidate if upgrade else "",
        vulnerabilities=tuple(sorted({v.id for v in relevant})),
    )


def unfixed_minor_count(packages):
    return sum(
        1 for p in packages for v in p.vulns
        if not v.fixed and v.severity not in SERIOUS + ("MEDIUM",)
    )


def pin_matches(pin, finding):
    for name in ("host", "layer", "target", "component"):
        pattern = pin.get(name)
        if pattern is not None and not fnmatchcase(getattr(finding, name), pattern):
            return False
    return True


def apply_pins(findings, pins, today):
    result = []
    for finding in findings:
        pin = next((p for p in pins if pin_matches(p, finding)), None)
        if pin and date.fromisoformat(pin["until"]) >= today:
            finding = replace(finding, status=PINNED, pin_reason=f"{pin['reason']} (until {pin['until']})")
        result.append(finding)
    return result
