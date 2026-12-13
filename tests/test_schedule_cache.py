from datetime import date

from app.schedule_cache import ScheduleCache, ScheduleKey


def key(specialist_id):
    day = date(2026, 1, 1)
    return ScheduleKey(1, specialist_id, day, day, 1, 20)


def test_invalidates_specialist_and_common_schedule():
    cache = ScheduleCache()
    for specialist_id in (None, 1, 2):
        cache.read(key(specialist_id), lambda: {"items": [1]})

    cache.invalidate(1)

    assert [entry["key"]["specialist_id"] for entry in cache.snapshot()] == [2]


def test_read_interleaved_with_invalidation_cannot_restore_old_value():
    cache = ScheduleCache()

    def previous_value():
        cache.invalidate(1)
        return {"items": [1]}

    assert cache.read(key(1), previous_value) == {"items": [1]}
    assert cache.snapshot() == []
    assert cache.read(key(1), lambda: {"items": []}) == {"items": []}
