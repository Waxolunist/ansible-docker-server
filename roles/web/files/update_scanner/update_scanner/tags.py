import re
import subprocess

NUMBER = re.compile(r"\d+")
DATE_DIGITS = 6


def split_ref(ref):
    name = ref.split("@", 1)[0]
    last = name.rsplit("/", 1)[-1]
    if ":" in last:
        repo, tag = name.rsplit(":", 1)
    else:
        repo, tag = name, "latest"
    return repo, tag


def tag_pattern(tag):
    if not NUMBER.search(tag):
        return None
    pieces, position = [], 0
    for match in NUMBER.finditer(tag):
        pieces.append(re.escape(tag[position:match.start()]))
        digits = len(match.group())
        pieces.append(rf"(\d{{{digits}}})" if digits >= DATE_DIGITS else r"(\d+)")
        position = match.end()
    pieces.append(re.escape(tag[position:]))
    return re.compile("^" + "".join(pieces) + "$")


def version_key(pattern, tag):
    match = pattern.match(tag)
    return tuple(int(n) for n in match.groups()) if match else None


def newer_tag(current, tags):
    pattern = tag_pattern(current)
    if pattern is None:
        return None
    current_key = version_key(pattern, current)
    best, best_key = None, current_key
    for tag in tags:
        key = version_key(pattern, tag)
        if key is not None and key > best_key:
            best, best_key = tag, key
    return best


def is_major_jump(current, newer):
    pattern = tag_pattern(current)
    return version_key(pattern, current)[0] != version_key(pattern, newer)[0]


class Registry:
    def __init__(self, run=subprocess.run, timeout=120):
        self.run = run
        self.timeout = timeout

    def tags(self, repo):
        result = self.run(["regctl", "tag", "ls", repo], capture_output=True, timeout=self.timeout)
        if result.returncode != 0:
            lines = result.stderr.decode(errors="replace").strip().splitlines()
            raise RuntimeError(lines[-1] if lines else f"regctl exited with {result.returncode}")
        return result.stdout.decode().split()
