from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import classify, eol, feed as feeds, tags
from .classify import CAN_UPDATE, SHOULD_UPDATE, Finding

LAYERS = ("os", "release", "container", "library")
EOL_WARN_DAYS = 90


@dataclass
class HostResult:
    host: str
    findings: list = field(default_factory=list)
    errors: dict = field(default_factory=dict)
    scanned: set = field(default_factory=set)
    unfixed_minor: dict = field(default_factory=dict)
    release: str = ""
    eol_days: dict = field(default_factory=dict)
    reboot_required: bool | None = None
    containers: int = 0

    def error(self, layer, message):
        self.errors.setdefault(layer, []).append(message)


class Scanner:
    def __init__(self, trivy, registry, work_dir, eol_fetch=eol.fetch, today=date.today):
        self.trivy = trivy
        self.registry = registry
        self.work_dir = Path(work_dir)
        self.eol_fetch = eol_fetch
        self.today = today

    def scan_host(self, name, feed):
        result = HostResult(name)
        try:
            os_text = feed.text("os")
        except feeds.FeedError as e:
            for layer in LAYERS:
                result.error(layer, str(e))
            return result
        os_info = feeds.parse_os(os_text)
        self._release(result, os_info)
        self._packages(result, feed, os_text)
        self._containers(result, feed)
        return result

    def _release(self, result, os_info):
        product, version = os_info.get("ID", ""), os_info.get("VERSION_ID", "")
        result.release = f"{product} {version}".strip()
        result.reboot_required = os_info.get("REBOOT_REQUIRED") == "1"
        if result.reboot_required:
            result.findings.append(Finding(
                host=result.host, layer="release", target="host", component="kernel",
                installed=os_info.get("KERNEL", ""), status=SHOULD_UPDATE,
                note="reboot required to run the installed updates",
            ))
        try:
            dates = self.eol_fetch(product, version)
        except Exception as e:
            result.error("release", f"end of life lookup for {result.release}: {e}")
            return
        today = self.today()
        result.eol_days = {support: eol.days_until(day, today) for support, day in dates.items() if day}
        regular, security = result.eol_days.get("regular"), result.eol_days.get("security")
        if security is not None and security < EOL_WARN_DAYS:
            note = f"security support ends {dates['security']}"
        elif regular is not None and regular < 0:
            note = f"regular support ended {dates['regular']}, LTS security updates until {dates['security']}"
        else:
            note = ""
        if note:
            result.findings.append(Finding(
                host=result.host, layer="release", target="host", component=product,
                installed=version, status=SHOULD_UPDATE, note=note,
            ))
        result.scanned.add("release")

    def _packages(self, result, feed, os_text):
        root = self.work_dir / "hosts" / result.host / "rootfs"
        try:
            status = feed.fetch("packages")
            upgrades = feeds.parse_upgradable(feed.text("upgradable"))
            (root / "etc").mkdir(parents=True, exist_ok=True)
            (root / "var/lib/dpkg").mkdir(parents=True, exist_ok=True)
            (root / "etc/os-release").write_text(os_text)
            (root / "var/lib/dpkg/status").write_bytes(status)
            vulns = self.trivy.rootfs(str(root))
        except Exception as e:
            result.error("os", str(e))
            return
        packages = classify.group_by_package(vulns)
        seen = set()
        for package in packages:
            seen.add(package.package)
            finding = classify.package_finding(
                result.host, "os", "host", package, upgrades.get(package.package), actionable=True)
            if finding:
                result.findings.append(finding)
        for name, upgrade in sorted(upgrades.items()):
            if name not in seen:
                result.findings.append(Finding(
                    host=result.host, layer="os", target="host", component=name,
                    installed=upgrade.installed, latest=upgrade.candidate, status=CAN_UPDATE,
                ))
        result.unfixed_minor["os"] = classify.unfixed_minor_count(packages)
        result.scanned.add("os")

    def _containers(self, result, feed):
        try:
            containers = feeds.parse_containers(feed.text("containers"))
            sboms = feeds.extract_sboms(feed.fetch("sboms"), self.work_dir / "hosts" / result.host / "sbom")
        except Exception as e:
            result.error("container", str(e))
            result.error("library", str(e))
            return
        result.containers = len(containers)
        images = {}
        for container in containers:
            images.setdefault((container.image, container.image_id), container)
        minor = {"container": 0, "library": 0}
        for container in images.values():
            try:
                self._image(result, container, sboms, minor)
            except Exception as e:
                result.error("container", f"{container.image}: {e}")
        result.unfixed_minor.update(minor)
        result.scanned.update(("container", "library"))

    def _image(self, result, container, sboms, minor):
        sbom = sboms.get(feeds.sbom_name(container.image))
        newer = None
        if sbom:
            vulns = self.trivy.sbom(str(sbom))
            actionable = True
        else:
            repo, tag = tags.split_ref(container.image)
            digest = next((d for d in container.repo_digests if d.split("@", 1)[0] == repo), None)
            if digest is None and container.repo_digests:
                digest = container.repo_digests[0]
            if digest is None:
                raise RuntimeError("built locally and no SBOM found (release it with ./pi release)")
            vulns = self.trivy.image(digest, container.platform)
            newer = self._newer_tag(result, repo, tag)
            actionable = newer is not None
            if newer:
                result.findings.append(Finding(
                    host=result.host, layer="container", target=container.image, component=repo,
                    installed=tag, latest=newer, status=CAN_UPDATE,
                    note="new major version" if tags.is_major_jump(tag, newer) else "",
                ))
        for layer, library in (("container", False), ("library", True)):
            packages = classify.group_by_package(vulns, library=library)
            minor[layer] += classify.unfixed_minor_count(packages)
            for package in packages:
                finding = classify.package_finding(
                    result.host, layer, container.image, package, None, actionable=actionable)
                if finding:
                    result.findings.append(finding)

    def _newer_tag(self, result, repo, tag):
        if tags.tag_pattern(tag) is None:
            return None
        try:
            return tags.newer_tag(tag, self.registry.tags(repo))
        except Exception as e:
            result.error("container", f"tags of {repo}: {e}")
            return None
