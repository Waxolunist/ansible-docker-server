#!/usr/bin/env python3
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROVISIONING = ROOT / "roles/web/templates/grafana/provisioning/datasources"
DASHBOARDS = ROOT / "roles/web/files/grafana"
BUILT_IN = {"", "grafana", "-- Grafana --", "-- Mixed --", "-- Dashboard --"}
EMBEDDED_UID = re.compile(r"""datasource\W{1,12}uid\W{1,6}([A-Za-z0-9_-]+)""")


def provisioned():
    known = set()
    for path in PROVISIONING.glob("*.yml.j2"):
        for _, value in re.findall(r"^\s*-?\s*(name|uid):\s*([^\s#]+)", path.read_text(), re.M):
            known.add(value.strip("'\""))
    return known


def references(node):
    if isinstance(node, dict):
        ds = node.get("datasource")
        if isinstance(ds, str):
            yield ds
        elif isinstance(ds, dict):
            yield from (ds[key] for key in ("uid", "name") if isinstance(ds.get(key), str))
        for value in node.values():
            yield from references(value)
    elif isinstance(node, list):
        for value in node:
            yield from references(value)


def main():
    known = provisioned()
    problems = []
    for path in sorted(DASHBOARDS.rglob("*.json")):
        text = path.read_text()
        try:
            refs = set(references(json.loads(text)))
        except json.JSONDecodeError:
            refs = set()
        refs |= set(EMBEDDED_UID.findall(text))
        for ref in sorted(refs - known - BUILT_IN):
            if not ref.startswith("$") and not ref.startswith("@@"):
                problems.append(f"{path.relative_to(ROOT)}: datasource {ref!r} is not provisioned")
    print("\n".join(problems) or f"All datasource references are provisioned ({len(known)} names and uids).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
