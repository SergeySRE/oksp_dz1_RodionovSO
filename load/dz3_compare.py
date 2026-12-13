"""Summarize saved stages on the common load window; never launches k6."""
import csv
import json
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median


def timestamp(raw):
    return datetime.fromisoformat(raw.replace("Z", "+00:00"))


def read_lines(path):
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def read_stage(directory):
    stage = json.loads((directory / "stage.json").read_text(encoding="utf-8"))
    metrics = json.loads((directory / "summary.json").read_text(encoding="utf-8"))["metrics"]
    timings = metrics["http_req_duration{phase:load}"]
    points = read_lines(directory / "k6.jsonl")
    start = timestamp(next(p["data"]["time"] for p in points if p["metric"] == "load_window_start" and p["type"] == "Point"))
    end = start + timedelta(seconds=stage["duration_seconds"])
    responses = [p for p in points if p["metric"] == "http_req_duration" and p["type"] == "Point"
                 and p["data"]["tags"].get("phase") == "load"]
    assert timings["count"] == len(responses)
    ok = [r for r in responses if 200 <= int(r["data"]["tags"]["status"]) < 300]
    success_window = sum(start <= timestamp(r["data"]["time"]) < end for r in ok)
    free = sorted(r["data"]["value"] for r in responses if r["data"]["tags"]["operation"] == "free_slots")
    cpu = {"app": [], "db": []}
    for r in read_lines(directory / "docker.jsonl"):
        if not (start + timedelta(seconds=5) <= timestamp(r["time_utc"]) < end):
            continue
        service = r["Name"].rsplit("-", 2)[-2]
        if service in cpu:
            cpu[service].append(float(r["CPUPerc"].rstrip("%")))
    http_errors = metrics["http_req_failed{phase:load}"]["value"]
    operation_errors = metrics["operation_errors"]["value"]
    dropped = metrics.get("dropped_iterations", {}).get("count", 0)
    return {
        "stage": directory.name, "version": directory.name.split("-", 1)[0],
        "mode": stage["mode"], "rps": stage["offered_rps"], "seconds": stage["duration_seconds"],
        "vus": stage["configured_vus"], "actual_rps": metrics["iterations"]["rate"],
        "p50": timings["med"], "p95": timings["p(95)"], "maximum": timings["max"],
        "errors_pct": http_errors * 100, "contract_errors_pct": operation_errors * 100,
        "dropped": dropped, "completed": len(responses), "success_window": success_window,
        "free_count": len(free), "free_median": median(free) if free else None,
        "app_cpu_median": median(cpu["app"]), "app_cpu_min": min(cpu["app"]),
        "db_cpu_median": median(cpu["db"]), "status": stage["k6_exit_code"],
        "pass": timings["p(95)"] < 500 and max(http_errors, operation_errors) < 0.01 and dropped == 0,
        "commit": stage["code_head"],
    }


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    cases = ("mixed-1", "mixed-half", "mixed-quarter", "heavy-1", "heavy-2", "heavy-2-vu32")
    rows = [read_stage(args.evidence / f"{version}-{case}")
            for version in ("before", "after") for case in cases]
    with (args.evidence / "comparison.csv").open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
