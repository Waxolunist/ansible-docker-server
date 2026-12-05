import io
import tarfile
from datetime import date

from update_scanner import report
from update_scanner.classify import ACT_NOW, CAN_UPDATE, SHOULD_UPDATE
from update_scanner.feed import FeedError
from update_scanner.scan import Scanner
from update_scanner.trivy import Vulnerability

OS = "ID=debian\nVERSION_ID=\"12\"\nKERNEL=6.1.0-test\nREBOOT_REQUIRED=1\n"
CONTAINERS = (
    "/proxy\texample/proxy:v2.4.0\tsha256:a\t[example/proxy@sha256:111]\tlinux/arm64\n"
    "/app\tlocal_app:abc1234\tsha256:b\t[]\tlinux/arm64\n"
    "/tool\tlocal-tool:v1.0.0-local\tsha256:c\t[]\tlinux/arm64\n"
)


def sbom_tar(*names):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for name in names:
            info = tarfile.TarInfo(name)
            info.size = 2
            archive.addfile(info, io.BytesIO(b"{}"))
    return buffer.getvalue()


class FakeFeed:
    def __init__(self, answers):
        self.answers = answers

    def fetch(self, word):
        answer = self.answers[word]
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, bytes) else answer.encode()

    def text(self, word):
        return self.fetch(word).decode()


def v(package, severity, fixed="", library=False, id="CVE-1"):
    return Vulnerability(id=id, package=package, installed="1.0", fixed=fixed, severity=severity, library=library)


class FakeTrivy:
    def __init__(self):
        self.calls = []

    def rootfs(self, path):
        self.calls.append(("rootfs", path))
        return [v("libexample3", "HIGH", "3.0.9"), v("bash", "LOW")]

    def image(self, ref, platform):
        self.calls.append(("image", ref, platform))
        return [v("busybox", "CRITICAL", "1.37"), v("golang.org/x/net", "MEDIUM", "0.40", library=True)]

    def sbom(self, path):
        self.calls.append(("sbom", path))
        return [v("example-lib", "HIGH", "44.0.1", library=True)]


class FakeRegistry:
    def tags(self, repo):
        return ["v2.4.0", "v2.4.1", "latest"]


def eol_fetch(product, release):
    return {"regular": "2026-07-11", "security": "2028-06-30"}


def scan(tmp_path, answers):
    trivy = FakeTrivy()
    scanner = Scanner(trivy, FakeRegistry(), tmp_path, eol_fetch=eol_fetch, today=lambda: date(2026, 12, 5))
    return scanner.scan_host("Pi", FakeFeed(answers)), trivy


def answers(**overrides):
    base = {
        "os": OS,
        "packages": b"Package: bash\n",
        "upgradable": "Listing...\nvim/stable 2:9.0.2 arm64 [upgradable from: 2:9.0.1]\n",
        "containers": CONTAINERS,
        "sboms": sbom_tar("local_app_abc1234.cdx.json"),
    }
    base.update(overrides)
    return base


def by_component(result):
    return {(f.layer, f.target, f.component): f for f in result.findings}


def test_full_host_scan(tmp_path):
    result, trivy = scan(tmp_path, answers())
    found = by_component(result)

    assert found[("os", "host", "libexample3")].status == ACT_NOW
    assert found[("os", "host", "vim")].status == CAN_UPDATE
    assert ("os", "host", "bash") not in found
    assert result.unfixed_minor["os"] == 1

    assert found[("release", "host", "kernel")].status == SHOULD_UPDATE
    assert found[("release", "host", "debian")].note.startswith("regular support ended 2026-07-11")
    assert result.eol_days == {"regular": -147, "security": 573}

    assert found[("container", "example/proxy:v2.4.0", "example/proxy")].latest == "v2.4.1"
    assert found[("container", "example/proxy:v2.4.0", "busybox")].status == ACT_NOW
    assert found[("library", "example/proxy:v2.4.0", "golang.org/x/net")].status == SHOULD_UPDATE
    assert found[("library", "local_app:abc1234", "example-lib")].status == ACT_NOW
    assert ("image", "example/proxy@sha256:111", "linux/arm64") in trivy.calls

    assert result.errors == {"container": ["local-tool:v1.0.0-local: built locally and no SBOM found (release it with ./pi release)"]}
    assert result.scanned == {"os", "release", "container", "library"}
    assert (tmp_path / "hosts/Pi/rootfs/var/lib/dpkg/status").read_bytes() == b"Package: bash\n"


def test_public_image_without_newer_tag_is_not_act_now(tmp_path):
    result, _ = scan(tmp_path, answers(containers="/proxy\texample/proxy:v2.4.1\tsha256:a\t[example/proxy@sha256:2]\tlinux/arm64\n"))
    assert by_component(result)[("container", "example/proxy:v2.4.1", "busybox")].status == SHOULD_UPDATE


def test_unreachable_host_reports_errors_for_every_layer(tmp_path):
    result, _ = scan(tmp_path, answers(os=FeedError("feed os failed (255): Connection timed out")))
    assert set(result.errors) == {"os", "release", "container", "library"}
    assert result.scanned == set()
    assert result.findings == []


def test_metrics_and_markdown_render(tmp_path):
    result, _ = scan(tmp_path, answers())
    text = report.metrics([result], {("Pi", "os"): 1000.0}, 2000.0, 12.3)
    assert 'update_findings{host="Pi",layer="os",status="act_now"} 1' in text
    assert 'component="libexample3",installed="1.0",fixed="3.0.9",latest="",status="act_now",severity="HIGH",cves="CVE-1",note="",priority="11"} 1' in text
    assert 'update_scan_errors{host="Pi",layer="container"} 1' in text
    assert 'update_os_eol_days{host="Pi",release="debian 12",support="security"} 573' in text
    assert 'update_reboot_required{host="Pi"} 1' in text
    assert 'update_scan_last_success_timestamp_seconds{host="Pi",layer="os"} 1000' in text
    md = report.markdown([result], "2026-12-05 04:30")
    assert md.index("## Act now") < md.index("## Should update") < md.index("## Can update")
    assert "scan error (container)" in md
