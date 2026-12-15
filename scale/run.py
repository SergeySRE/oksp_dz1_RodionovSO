"""Repeat the DZ2 heavy request through one or two backends on the isolated stand."""

import argparse
import csv
import json
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1]
PROJECT = "sergey_rodionov_scale"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", "scale/compose.yaml", "--profile", "two"]
SECONDS = 30
RATE = 1
VUS = 20


def compose(*args, backends=1, **kwargs):
    servers = " ".join(f"server app{i}:8080;" for i in range(1, backends + 1))
    env = {**os.environ, "SCALE_SERVERS": servers}
    return subprocess.run(COMPOSE + list(args), cwd=ROOT, env=env, **kwargs)


def capture(*args, **kwargs):
    return compose(*args, capture_output=True, text=True, check=True, **kwargs).stdout.strip()


def container(service):
    name = capture("ps", "--status", "running", "-q", service)
    if not name or "\n" in name:
        raise RuntimeError(f"Expected one running container for {service}")
    return name


def inspect(container_id):
    return json.loads(subprocess.check_output(["docker", "inspect", container_id], text=True))[0]


def check_database():
    volume = f"{PROJECT}_scale_data"
    db = inspect(container("db"))
    if not any(m["Name"] == volume and m["Destination"] == "/var/lib/postgresql/data"
               for m in db["Mounts"] if m["Type"] == "volume"):
        raise RuntimeError("The test database must use the dedicated scaling volume")


def wait_ready():
    command = ("exec", "-T", "app", "wget", "-q", "-O", "/dev/null",
               "http://127.0.0.1:8080/openapi.json")
    for _ in range(25):
        if compose(*command, capture_output=True).returncode == 0:
            return
        time.sleep(1)
    raise RuntimeError("The service behind Nginx did not respond")


def wait_idle(ids):
    stable = 0
    for _ in range(18):
        output = subprocess.check_output(
            ["docker", "stats", "--no-stream", "--format", "{{.CPUPerc}}", *ids], text=True)
        values = [float(s.removesuffix("%")) for s in output.split()]
        stable = stable + 1 if len(values) == len(ids) and max(values) <= 5 else 0
        if stable == 2:
            return
    raise RuntimeError("App and database did not settle before the stage")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def prepare(directory, n):
    compose("stop", "app", "app1", "app2", check=True, capture_output=True)
    names = [f"app{i}" for i in range(1, n + 1)]
    compose("up", "-d", "--no-deps", "--force-recreate", *names, check=True)
    with (directory / "seed.txt").open("w") as log:
        for arguments in (("init-db",), ("seed", "--size", "working")):
            compose("exec", "-T", "app1", "python", "-m", "app.cli", *arguments,
                    check=True, stdout=log, stderr=subprocess.STDOUT)
    compose("up", "-d", "--no-deps", "--force-recreate", "app", backends=n, check=True)
    wait_ready()
    processes = {service: container(service) for service in [*names, "db", "app"]}
    wait_idle([processes[service] for service in [*names, "db"]])
    return processes


def sample_cpu(stats, log):
    decoder = json.JSONDecoder()
    for line in stats.stdout:
        start = line.find("{")
        if start >= 0:
            row, _ = decoder.raw_decode(line[start:])
            print(json.dumps({"time_utc": utc(), **row}), file=log, flush=True)


def points(path):
    for line in path.read_text().splitlines():
        obj = json.loads(line)
        if obj["type"] == "Point":
            yield obj


def summarize(directory, info):
    summary = json.loads((directory / "summary.json").read_text())["metrics"]
    rows = list(points(directory / "k6.jsonl"))
    load = [r["data"] for r in rows if r["metric"] == "http_req_duration"
            and r["data"]["tags"].get("phase") == "load"]
    start = datetime.fromisoformat(next(r["data"]["time"] for r in rows if r["metric"] == "load_window_start"))
    successful = [r for r in load if 200 <= int(r["tags"]["status"]) < 300]
    in_window = sum(0 <= (datetime.fromisoformat(r["time"]) - start).total_seconds() < SECONDS
                    for r in successful)
    by_address = {ip + ":8080": name for name, ip in info["backend_ips"].items()}
    routed = {name: 0 for name in info["backend_ips"]}
    for line in (directory / "nginx.txt").read_text().splitlines():
        start_json = line.find('{"msec"')
        if start_json < 0:
            continue
        row = json.loads(line[start_json:])
        if row["path"] == "/api/summary":
            routed[by_address[row["upstream"]]] += 1
    assert all(routed.values()), "Each configured backend must receive summary requests"
    assert sum(routed.values()) == len(load), "Every summary request must match an Nginx log entry"
    cpus = {}
    for line in (directory / "docker.jsonl").read_text().splitlines():
        row = json.loads(line)
        offset = (datetime.fromisoformat(row["time_utc"]) - start).total_seconds()
        if 5 <= offset < SECONDS:
            cpus.setdefault(row["Name"].rsplit("-", 2)[-2], []).append(float(row["CPUPerc"].rstrip("%")))
    timing = summary["http_req_duration{phase:load}"]
    return {
        "stage": directory.name, "backends": info["backends"], "offered_rps": RATE,
        "duration_s": SECONDS, "vus": VUS, "completed": len(load),
        "actual_rps": summary["iterations"]["rate"],
        "p50_ms": timing["med"], "p95_ms": timing["p(95)"], "max_ms": timing["max"],
        "errors_pct": summary["http_req_failed{phase:load}"]["value"] * 100,
        "dropped": summary.get("dropped_iterations", {}).get("count", 0),
        "http_2xx_in_window": in_window, "http_2xx_total": len(successful),
        "app1_requests": routed["app1"], "app2_requests": routed.get("app2", 0),
        "app1_cpu_median": median(cpus["app1"]),
        "app2_cpu_median": median(cpus["app2"]) if "app2" in cpus else None,
        "db_cpu_median": median(cpus["db"]),
    }


def stage(directory, n, commit):
    directory.mkdir()
    processes = prepare(directory, n)
    apps = {name: inspect(cid) for name, cid in processes.items() if name in ("app1", "app2")}
    info = {
        "backends": n, "commit": commit, "rate": RATE, "seconds": SECONDS, "vus": VUS,
        "cache_enabled": False, "backend_images": {name: a["Image"] for name, a in apps.items()},
        "backend_ips": {name: a["NetworkSettings"]["Networks"][f"{PROJECT}_default"]["IPAddress"]
                        for name, a in apps.items()},
    }
    assert len(set(info["backend_images"].values())) == 1
    (directory / "nginx.conf").write_text(capture("exec", "-T", "app", "cat",
                                                "/etc/nginx/conf.d/default.conf") + "\n")
    with (directory / "docker.jsonl").open("w") as cpu_log, (directory / "k6.txt").open("w") as k6_log:
        stats = subprocess.Popen(
            ["docker", "stats", "--format", "{{json .}}", *processes.values()],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        reader = threading.Thread(target=sample_cpu, args=(stats, cpu_log))
        reader.start()
        started = utc()
        try:
            result = compose(
                "run", "--rm", "-T", "--no-deps", "--user", f"{os.getuid()}:{os.getgid()}",
                "-v", f"{directory}:/run-data", "-e", "MODE=heavy", "-e", f"RATE={RATE}",
                "-e", f"SECONDS_PER_STEP={SECONDS}", "-e", f"VUS={VUS}",
                "k6", "run", "--no-color", "--quiet", "--out", "json=/run-data/k6.jsonl",
                "--summary-export", "/run-data/summary.json", "/load/step.js",
                stdout=k6_log, stderr=subprocess.STDOUT,
            )
        finally:
            stats.terminate()
            stats.wait()
            reader.join()
    summary_path = directory / "summary.json"
    if summary_path.exists():
        summary = json.loads(summary_path.read_text())
        summary.pop("setup_data", None)  # k6 includes the demo session cookie here.
        summary_path.write_text(json.dumps(summary, indent=2) + "\n")
    info.update(start_utc=started, finish_utc=utc(), k6_exit_code=result.returncode)
    (directory / "stage.json").write_text(json.dumps(info, indent=2) + "\n")
    (directory / "nginx.txt").write_text(capture("logs", "--no-color", "--since", started, "app") + "\n")
    if result.returncode not in (0, 99):
        raise RuntimeError(f"k6 exit {result.returncode}: see {directory/'k6.txt'}")
    return summarize(directory, info)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for all results")
    parser.add_argument("--repeats", type=int, default=2)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be positive")
    output = args.output.resolve()
    output.mkdir()
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    compose("up", "-d", "--wait", "db", check=True)
    check_database()
    compose("build", "app1", check=True)
    rows = []
    for repeat in range(1, args.repeats + 1):
        for n in (1, 2):
            row = stage(output / f"r{repeat}-{n}-backend", n, commit)
            print(json.dumps(row), flush=True)
            rows.append(row)
            with (output / "comparison.csv").open("w", newline="") as file:
                writer = csv.DictWriter(file, fieldnames=row.keys())
                writer.writeheader()
                writer.writerows(rows)


if __name__ == "__main__":
    main()
