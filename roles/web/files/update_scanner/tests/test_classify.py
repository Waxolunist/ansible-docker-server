from datetime import date

from update_scanner import classify
from update_scanner.classify import ACT_NOW, CAN_UPDATE, PINNED, SHOULD_UPDATE, Finding
from update_scanner.trivy import Vulnerability


def vuln(severity, fixed="1.1", id="CVE-1", package="pkg"):
    return Vulnerability(id=id, package=package, installed="1.0", fixed=fixed, severity=severity, library=False)


def test_serious_with_fix_is_act_now_only_when_actionable():
    assert classify.package_status([vuln("HIGH")], False, actionable=True) == ACT_NOW
    assert classify.package_status([vuln("CRITICAL")], False, actionable=False) == SHOULD_UPDATE


def test_medium_with_fix_or_serious_without_fix_should_update():
    assert classify.package_status([vuln("MEDIUM")], False, True) == SHOULD_UPDATE
    assert classify.package_status([vuln("CRITICAL", fixed="")], False, True) == SHOULD_UPDATE


def test_low_with_fix_or_plain_upgrade_can_update():
    assert classify.package_status([vuln("LOW")], False, True) == CAN_UPDATE
    assert classify.package_status([], True, True) == CAN_UPDATE


def test_unfixed_minor_is_not_a_finding():
    assert classify.package_status([vuln("LOW", fixed=""), vuln("MEDIUM", fixed="")], False, True) is None


def test_package_finding_lists_relevant_ids_and_the_fix_of_the_worst():
    package = classify.PackageVulns("openssl", "3.0.1", [
        vuln("LOW", fixed="", id="CVE-3"),
        vuln("HIGH", fixed="3.0.9", id="CVE-2"),
        vuln("MEDIUM", fixed="3.0.5", id="CVE-1"),
    ])
    finding = classify.package_finding("Pi", "os", "host", package, None, actionable=True)
    assert finding.status == ACT_NOW
    assert finding.severity == "HIGH"
    assert finding.fixed == "3.0.9"
    assert finding.vulnerabilities == ("CVE-1", "CVE-2")


def test_unfixed_minor_count():
    packages = [classify.PackageVulns("a", "1", [vuln("LOW", fixed=""), vuln("UNKNOWN", fixed=""), vuln("LOW")])]
    assert classify.unfixed_minor_count(packages) == 2


def test_pins_apply_until_their_review_date():
    finding = Finding("Pi", "container", "psa-car-controller:v3.7.10-local", "cryptography", "44.0.0", ACT_NOW)
    pins = [{"target": "psa-car-controller:*", "component": "cryptography", "until": "2027-01-31", "reason": "upstream pin"}]
    assert classify.apply_pins([finding], pins, date(2027, 1, 31))[0].status == PINNED
    assert classify.apply_pins([finding], pins, date(2027, 2, 1))[0].status == ACT_NOW
    assert classify.apply_pins([finding], [{"host": "VPS", "until": "2099-01-01", "reason": "x"}], date(2027, 1, 1))[0].status == ACT_NOW
