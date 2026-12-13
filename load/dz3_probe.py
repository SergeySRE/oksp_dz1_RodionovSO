"""Check one fixed WORKING schedule over HTTP on the isolated DZ3 stand."""

import argparse
import hashlib
import http.cookiejar
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import perf_counter_ns
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

from sqlalchemy import func, select

from app.auth import hash_password
from app.db import engine
from app.models import Appointment, User

BASE = "http://127.0.0.1:8080/api"
FILTERS = {
    "service_id": 1, "specialist_id": 1,
    "date_from": "2026-01-01", "date_to": "2026-01-01",
}


def client(login="demo"):
    opener = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
    code, _, _ = call(opener, "/auth/login", {"login": login, "password": "demo"})
    assert code == 200
    return opener


def call(opener, path, body=None, method=None, observation=None):
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if observation:
        headers.update({"X-Measure-SQL": "1", "X-Measurement-ID": observation})
    request = Request(BASE + path, json.dumps(body).encode() if body is not None else None,
                      headers=headers, method=method)
    start = perf_counter_ns()
    try:
        response = opener.open(request, timeout=40)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        return response.status, raw, {
            "ms": (perf_counter_ns() - start) / 1e6,
            "sql_count": response.headers.get("X-SQL-Query-Count"),
        }


def schedule(opener, label, **changes):
    path = "/slots?" + urlencode({**FILTERS, **changes})
    status, raw, stats = call(opener, path, observation=label)
    assert status == 200
    result = json.loads(raw)
    ids = [row["id"] for row in result["items"]]
    record = {
        "step": label, "path": "/api" + path, "status": status, **stats,
        "sql_count": int(stats["sql_count"]), "total": result["total"],
        "ids": ids, "sha256": hashlib.sha256(raw).hexdigest(),
    }
    print(json.dumps(record, ensure_ascii=False), flush=True)
    return record


def verify_changes(opener):
    by_specialist = schedule(opener, "other-specialist", specialist_id=2)
    by_date = schedule(opener, "other-day", date_from="2026-01-02", date_to="2026-01-02")
    by_service = schedule(opener, "other-service", service_id=2)
    assert all(1 not in row["ids"] for row in (by_specialist, by_date, by_service))
    assert all(row["sql_count"] == 5 for row in (by_specialist, by_date, by_service))
    assert schedule(opener, "original-still-cached")["sql_count"] == 1

    with engine.begin() as connection:
        connection.execute(User.__table__.insert().values(
            login="demo_dz3", password_hash=hash_password("demo"),
            full_name="Оператор ДЗ3",
        ))
    operators = [opener, client("demo_dz3")]
    barrier = Barrier(2)

    def try_booking(number):
        barrier.wait(timeout=10)
        return call(operators[number], "/appointments", {
            "slot_id": 1, "client_name": f"Проверка ДЗ3 {number + 1}",
            "client_contact": "dz3@example.test",
        })

    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = list(pool.map(try_booking, range(2)))
    assert sorted(status for status, _, _ in attempts) == [201, 409]
    winner = next(json.loads(raw) for status, raw, _ in attempts if status == 201)
    with engine.connect() as connection:
        active = connection.scalar(
            select(func.count()).select_from(Appointment)
            .where(Appointment.slot_id == 1, Appointment.status == "booked")
        )
    assert active == 1
    print(json.dumps({"step": "race", "statuses": [a[0] for a in attempts],
                      "appointment": winner["id"], "active": active}), flush=True)
    assert schedule(opener, "after-booking")["ids"] == []
    status, raw, _ = call(opener, f"/appointments/{winner['id']}/cancel", method="POST")
    assert status == 200 and json.loads(raw)["status"] == "cancelled"
    assert schedule(opener, "after-cancellation")["ids"] == [1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disabled", action="store_true", help="Read once with the cache disabled")
    parser.add_argument("--behaviour", action="store_true", help="Verify key and booking on a fresh WORKING seed")
    args = parser.parse_args()
    opener = client()
    if args.disabled:
        assert schedule(opener, "disabled")["sql_count"] == 5
        return
    status, _, _ = call(opener, "/_schedule-cache/reset", method="POST")
    assert status == 204
    cold = schedule(opener, "cold")
    hot = schedule(opener, "hot")
    assert cold["ids"] == hot["ids"] == [1]
    assert cold["sha256"] == hot["sha256"]
    assert (cold["sql_count"], hot["sql_count"]) == (5, 1)
    if args.behaviour:
        verify_changes(opener)


if __name__ == "__main__":
    main()
