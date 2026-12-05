import json
import subprocess
from dataclasses import dataclass


class TrivyError(Exception):
    pass


@dataclass(frozen=True)
class Vulnerability:
    id: str
    package: str
    installed: str
    fixed: str
    severity: str
    library: bool


class Trivy:
    def __init__(self, cache_dir, run=subprocess.run, timeout=1800):
        self.cache_dir = cache_dir
        self.run = run
        self.timeout = timeout

    def _scan(self, args):
        command = [
            "trivy", "--cache-dir", self.cache_dir, "--quiet",
            *args[:1], "--scanners", "vuln", "--format", "json", "--timeout", "25m", *args[1:],
        ]
        result = self.run(command, capture_output=True, timeout=self.timeout)
        if result.returncode != 0:
            lines = result.stderr.decode(errors="replace").strip().splitlines()
            raise TrivyError(lines[-1] if lines else f"trivy exited with {result.returncode}")
        return json.loads(result.stdout)

    def rootfs(self, path):
        return vulnerabilities(self._scan(["rootfs", "--pkg-types", "os", path]))

    def image(self, ref, platform):
        args = ["image", "--image-src", "remote"]
        if platform:
            args += ["--platform", platform]
        return vulnerabilities(self._scan(args + [ref]))

    def sbom(self, path):
        return vulnerabilities(self._scan(["sbom", path]))


def vulnerabilities(report):
    found = []
    for result in report.get("Results") or []:
        library = result.get("Class") == "lang-pkgs"
        for vuln in result.get("Vulnerabilities") or []:
            found.append(Vulnerability(
                id=vuln.get("VulnerabilityID", ""),
                package=vuln.get("PkgName", ""),
                installed=vuln.get("InstalledVersion", ""),
                fixed=vuln.get("FixedVersion", "") if vuln.get("Status", "fixed") == "fixed" else "",
                severity=vuln.get("Severity", "UNKNOWN").upper(),
                library=library,
            ))
    return found
