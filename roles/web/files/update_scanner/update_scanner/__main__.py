import argparse
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import classify, report
from .feed import Feed, ssh_command
from .scan import Scanner
from .tags import Registry
from .trivy import Trivy

log = logging.getLogger("update_scanner")

OUTPUTS = {
    "/metrics": ("metrics.prom", "text/plain; version=0.0.4"),
    "/report.json": ("report.json", "application/json"),
    "/report.md": ("report.md", "text/markdown; charset=utf-8"),
}


def load_config(path):
    return json.loads(Path(path).read_text())


def write_atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def load_state(path):
    if not path.exists():
        return {}
    return {tuple(k.split("/", 1)): v for k, v in json.loads(path.read_text()).items()}


def feed_for(host, config):
    if "command" in host:
        return Feed(host["command"])
    return Feed(ssh_command(host, config["key_file"], config["known_hosts"]))


def run_scan(config):
    work = Path(config["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    for variable in ("HOME", "TMPDIR"):
        if os.environ.get(variable):
            Path(os.environ[variable]).mkdir(parents=True, exist_ok=True)
    scanner = Scanner(Trivy(config["cache_dir"]), Registry(), work)
    started = time.time()
    results = []
    for host in config["hosts"]:
        log.info("scanning %s", host["name"])
        result = scanner.scan_host(host["name"], feed_for(host, config))
        result.findings = classify.apply_pins(result.findings, config.get("pins", []), date.today())
        for layer, messages in result.errors.items():
            for message in messages:
                log.warning("%s %s: %s", host["name"], layer, message)
        results.append(result)
    finished = time.time()
    state_file = work / "state.json"
    state = load_state(state_file)
    for result in results:
        for layer in result.scanned:
            state[(result.host, layer)] = finished
    write_atomic(state_file, json.dumps({"/".join(k): v for k, v in state.items()}))
    write_atomic(work / "metrics.prom", report.metrics(results, state, finished, finished - started))
    write_atomic(work / "report.json", report.as_json(results, finished))
    write_atomic(work / "report.md", report.markdown(results, datetime.fromtimestamp(finished).strftime("%Y-%m-%d %H:%M")))
    counts = {s: sum(1 for r in results for f in r.findings if f.status == s) for s in classify.STATUSES}
    log.info("scan finished in %.0fs: %s", finished - started, counts)
    return results


def next_run(now, run_at):
    hour, minute = (int(x) for x in run_at.split(":"))
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return candidate if candidate > now else candidate + timedelta(days=1)


def scan_is_due(work, now):
    stamp = work / "metrics.prom"
    return not stamp.exists() or now - stamp.stat().st_mtime > 24 * 3600


def handler_for(work):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/healthz":
                self._send(200, b"ok\n", "text/plain")
                return
            entry = OUTPUTS.get(self.path)
            path = work / entry[0] if entry else None
            if not path or not path.exists():
                self._send(404, b"not found\n", "text/plain")
                return
            self._send(200, path.read_bytes(), entry[1])

        def _send(self, code, body, content_type):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def scheduler(config, lock):
    work = Path(config["work_dir"])
    if scan_is_due(work, time.time()):
        with lock:
            run_scan(config)
    while True:
        due = next_run(datetime.now(), config.get("run_at", "04:30"))
        log.info("next scan at %s", due.isoformat(timespec="minutes"))
        time.sleep(max(0.0, (due - datetime.now()).total_seconds()))
        with lock:
            try:
                run_scan(config)
            except Exception:
                log.exception("scan failed")


def main():
    parser = argparse.ArgumentParser(prog="update_scanner")
    parser.add_argument("--config", default=os.environ.get("UPDATE_SCANNER_CONFIG", "/config/config.json"))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config(args.config)
    if args.once:
        run_scan(config)
        return
    work = Path(config["work_dir"])
    work.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=scheduler, args=(config, threading.Lock()), daemon=True).start()
    server = ThreadingHTTPServer(("", int(config.get("port", 9108))), handler_for(work))
    server.serve_forever()


if __name__ == "__main__":
    main()
