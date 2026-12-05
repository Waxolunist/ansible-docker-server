import io
import tarfile

from update_scanner import feed, tags, trivy


def test_parse_upgradable_skips_the_header():
    text = (
        "Listing...\n"
        "libssl3/stable-security 3.0.17-1~deb12u3 arm64 [upgradable from: 3.0.17-1~deb12u2]\n"
        "docker-ce/bookworm 5:29.9.2-1~debian.12~bookworm arm64 [upgradable from: 5:29.9.1-1~debian.12~bookworm]\n"
    )
    upgrades = feed.parse_upgradable(text)
    assert upgrades["libssl3"] == feed.Upgrade("libssl3", "3.0.17-1~deb12u2", "3.0.17-1~deb12u3")
    assert upgrades["docker-ce"].candidate == "5:29.9.2-1~debian.12~bookworm"
    assert len(upgrades) == 2


def test_parse_os_reads_quoted_values():
    values = feed.parse_os('ID=debian\nVERSION_ID="12"\nKERNEL=6.12.109+rpt-rpi-v8\nREBOOT_REQUIRED=1\n')
    assert values == {"ID": "debian", "VERSION_ID": "12", "KERNEL": "6.12.109+rpt-rpi-v8", "REBOOT_REQUIRED": "1"}


def test_parse_containers():
    text = (
        "/proxy\ttraefik:v3.7.20\tsha256:aaa\t[traefik@sha256:111]\tlinux/arm64/v8\n"
        "/peugeot\tpsa-car-controller:v3.7.10-local\tsha256:bbb\t[]\tlinux/arm64\n"
        "garbage line\n"
    )
    containers = feed.parse_containers(text)
    assert containers[0] == feed.Container("proxy", "traefik:v3.7.20", "sha256:aaa", ("traefik@sha256:111",), "linux/arm64/v8")
    assert containers[1].repo_digests == ()
    assert len(containers) == 2


def test_extract_sboms_keeps_only_sbom_files(tmp_path):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name, body in (("./a_1.cdx.json", b"{}"), ("./notes.txt", b"x"), ("../evil.cdx.json", b"{}")):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            archive.addfile(info, io.BytesIO(body))
    found = feed.extract_sboms(buffer.getvalue(), tmp_path / "sbom")
    assert sorted(found) == ["a_1.cdx.json", "evil.cdx.json"]
    assert all(p.parent == tmp_path / "sbom" for p in found.values())


def test_sbom_name():
    assert feed.sbom_name("home_data_collector:9e5406e") == "home_data_collector_9e5406e.cdx.json"


def test_split_ref():
    assert tags.split_ref("traefik:v3.7.20") == ("traefik", "v3.7.20")
    assert tags.split_ref("registry.example:5000/app") == ("registry.example:5000/app", "latest")
    assert tags.split_ref("tecnativa/docker-socket-proxy:lts@sha256:be1") == ("tecnativa/docker-socket-proxy", "lts")


def test_newer_tag_keeps_the_tag_shape():
    available = ["v3.7.20", "v3.7.21", "v3.8.0-rc1", "v3.8.0", "latest", "3.9.0", "v4.0.0-beta"]
    assert tags.newer_tag("v3.7.20", available) == "v3.8.0"
    assert tags.newer_tag("v3.8.0", available) is None
    assert tags.newer_tag("lts", available) is None
    assert tags.newer_tag("4.146.0-ls378", ["4.146.0-ls379", "4.147.0-ls380", "4.147.0"]) == "4.147.0-ls380"
    assert tags.is_major_jump("pg16.16-ts2.32.1", "pg17.2-ts2.33.0")
    assert not tags.is_major_jump("v3.7.20", "v3.8.0")


def test_trivy_vulnerabilities_treat_unfixed_status_as_no_fix():
    report = {"Results": [
        {"Class": "os-pkgs", "Vulnerabilities": [
            {"VulnerabilityID": "CVE-1", "PkgName": "libc6", "InstalledVersion": "2.36", "FixedVersion": "2.36-9", "Status": "fixed", "Severity": "HIGH"},
            {"VulnerabilityID": "CVE-2", "PkgName": "libc6", "InstalledVersion": "2.36", "FixedVersion": "", "Status": "will_not_fix", "Severity": "low"},
        ]},
        {"Class": "lang-pkgs", "Vulnerabilities": [
            {"VulnerabilityID": "GHSA-1", "PkgName": "cryptography", "InstalledVersion": "44.0.0", "FixedVersion": "44.0.1", "Status": "fixed", "Severity": "MEDIUM"},
        ]},
        {"Class": "os-pkgs"},
    ]}
    found = trivy.vulnerabilities(report)
    assert [(v.id, v.fixed, v.severity, v.library) for v in found] == [
        ("CVE-1", "2.36-9", "HIGH", False),
        ("CVE-2", "", "LOW", False),
        ("GHSA-1", "44.0.1", "MEDIUM", True),
    ]
