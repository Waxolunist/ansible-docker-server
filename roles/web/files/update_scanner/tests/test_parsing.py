import io
import tarfile

from update_scanner import feed, tags, trivy


def test_parse_upgradable_skips_the_header():
    text = (
        "Listing...\n"
        "libexample3/stable-security 3.0.17-1~deb12u3 arm64 [upgradable from: 3.0.17-1~deb12u2]\n"
        "docker-ce/bookworm 5:29.9.2-1~debian.12~bookworm arm64 [upgradable from: 5:29.9.1-1~debian.12~bookworm]\n"
    )
    upgrades = feed.parse_upgradable(text)
    assert upgrades["libexample3"] == feed.Upgrade("libexample3", "3.0.17-1~deb12u2", "3.0.17-1~deb12u3")
    assert upgrades["docker-ce"].candidate == "5:29.9.2-1~debian.12~bookworm"
    assert len(upgrades) == 2


def test_parse_os_reads_quoted_values():
    values = feed.parse_os('ID=debian\nVERSION_ID="12"\nKERNEL=6.1.0-test-arm64\nREBOOT_REQUIRED=1\n')
    assert values == {"ID": "debian", "VERSION_ID": "12", "KERNEL": "6.1.0-test-arm64", "REBOOT_REQUIRED": "1"}


def test_parse_containers():
    text = (
        "/proxy\texample/proxy:v2.4.0\tsha256:aaa\t[example/proxy@sha256:111]\tlinux/arm64/v8\n"
        "/tool\tlocal-tool:v1.0.0-local\tsha256:bbb\t[]\tlinux/arm64\n"
        "garbage line\n"
    )
    containers = feed.parse_containers(text)
    assert containers[0] == feed.Container("proxy", "example/proxy:v2.4.0", "sha256:aaa", ("example/proxy@sha256:111",), "linux/arm64/v8")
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
    assert feed.sbom_name("local_app:abc1234") == "local_app_abc1234.cdx.json"


def test_split_ref():
    assert tags.split_ref("example/proxy:v2.4.0") == ("example/proxy", "v2.4.0")
    assert tags.split_ref("registry.example:5000/app") == ("registry.example:5000/app", "latest")
    assert tags.split_ref("tecnativa/docker-socket-proxy:lts@sha256:be1") == ("tecnativa/docker-socket-proxy", "lts")


def test_newer_tag_keeps_the_tag_shape():
    available = ["v2.4.0", "v2.4.1", "v2.5.0-rc1", "v2.5.0", "latest", "2.6.0", "v3.0.0-beta"]
    assert tags.newer_tag("v2.4.0", available) == "v2.5.0"
    assert tags.newer_tag("v2.5.0", available) is None
    assert tags.newer_tag("lts", available) is None
    assert tags.newer_tag("4.1.0-ls10", ["4.1.0-ls11", "4.2.0-ls12", "4.2.0"]) == "4.2.0-ls12"
    assert tags.newer_tag("v2.9.0", ["v2.10.0"]) == "v2.10.0"


def test_newer_tag_keeps_the_width_of_date_tags():
    assert tags.newer_tag("261029", ["20220121", "261007", "261112"]) == "261112"
    assert tags.newer_tag("261029", ["20220121", "260919"]) is None
    assert tags.is_major_jump("db1.2-ext3.4.5", "db2.0-ext3.5.0")
    assert not tags.is_major_jump("v2.4.0", "v2.5.0")


def test_trivy_vulnerabilities_treat_unfixed_status_as_no_fix():
    report = {"Results": [
        {"Class": "os-pkgs", "Vulnerabilities": [
            {"VulnerabilityID": "CVE-1", "PkgName": "libc6", "InstalledVersion": "2.36", "FixedVersion": "2.36-9", "Status": "fixed", "Severity": "HIGH"},
            {"VulnerabilityID": "CVE-2", "PkgName": "libc6", "InstalledVersion": "2.36", "FixedVersion": "", "Status": "will_not_fix", "Severity": "low"},
        ]},
        {"Class": "lang-pkgs", "Vulnerabilities": [
            {"VulnerabilityID": "GHSA-1", "PkgName": "example-lib", "InstalledVersion": "44.0.0", "FixedVersion": "44.0.1", "Status": "fixed", "Severity": "MEDIUM"},
        ]},
        {"Class": "os-pkgs"},
    ]}
    found = trivy.vulnerabilities(report)
    assert [(v.id, v.fixed, v.severity, v.library) for v in found] == [
        ("CVE-1", "2.36-9", "HIGH", False),
        ("CVE-2", "", "LOW", False),
        ("GHSA-1", "44.0.1", "MEDIUM", True),
    ]
