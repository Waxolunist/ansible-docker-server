import io
import subprocess
import tarfile
from dataclasses import dataclass
from pathlib import Path

SSH_OPTIONS = (
    "-o", "BatchMode=yes",
    "-o", "IdentitiesOnly=yes",
    "-o", "StrictHostKeyChecking=accept-new",
    "-o", "ConnectTimeout=20",
    "-o", "ServerAliveInterval=15",
)


class FeedError(Exception):
    pass


@dataclass(frozen=True)
class Container:
    name: str
    image: str
    image_id: str
    repo_digests: tuple
    platform: str


@dataclass(frozen=True)
class Upgrade:
    package: str
    installed: str
    candidate: str


def ssh_command(host, key_file, known_hosts):
    return [
        "ssh", *SSH_OPTIONS,
        "-o", f"UserKnownHostsFile={known_hosts}",
        "-i", key_file,
        "-p", str(host.get("port", 22)),
        f"{host.get('user', 'scanner')}@{host['address']}",
    ]


class Feed:
    def __init__(self, command, run=subprocess.run, timeout=300):
        self.command = list(command)
        self.run = run
        self.timeout = timeout

    def fetch(self, word):
        result = self.run(self.command + [word], capture_output=True, timeout=self.timeout)
        if result.returncode != 0:
            message = result.stderr.decode(errors="replace").strip().splitlines()
            raise FeedError(f"feed {word} failed ({result.returncode}): {message[-1] if message else 'no output'}")
        return result.stdout

    def text(self, word):
        return self.fetch(word).decode(errors="replace")


def parse_os(text):
    values = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip():
            values[key.strip()] = value.strip().strip('"')
    return values


def parse_upgradable(text):
    upgrades = {}
    for line in text.splitlines():
        if "[upgradable from:" not in line:
            continue
        head, _, tail = line.partition("[upgradable from:")
        parts = head.split()
        if len(parts) < 2:
            continue
        package = parts[0].split("/", 1)[0]
        upgrades[package] = Upgrade(package, tail.rstrip("] ").strip(), parts[1])
    return upgrades


def parse_containers(text):
    containers = []
    for line in text.splitlines():
        fields = line.split("\t")
        if len(fields) != 5:
            continue
        name, image, image_id, digests, platform = (f.strip() for f in fields)
        containers.append(Container(
            name=name.lstrip("/"),
            image=image,
            image_id=image_id,
            repo_digests=tuple(d for d in digests.strip("[]").replace(",", " ").split() if d),
            platform=platform,
        ))
    return containers


def extract_sboms(data, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    found = {}
    if not data:
        return found
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive.getmembers():
            name = Path(member.name).name
            if not member.isfile() or not name.endswith(".cdx.json"):
                continue
            target = dest / name
            source = archive.extractfile(member)
            target.write_bytes(source.read())
            found[name] = target
    return found


def sbom_name(image):
    return image.replace("/", "_").replace(":", "_").replace("@", "_") + ".cdx.json"
