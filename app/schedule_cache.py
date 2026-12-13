from collections import OrderedDict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from threading import Lock


@dataclass(frozen=True)
class ScheduleKey:
    service_id: int
    specialist_id: int | None
    date_from: date
    date_to: date
    page: int
    size: int


class ScheduleCache:
    def __init__(self, capacity: int = 128):
        self.capacity = capacity
        self.entries: OrderedDict[ScheduleKey, dict] = OrderedDict()
        self.lock = Lock()
        self.generation = 0

    def read(self, key: ScheduleKey, load: Callable[[], dict]) -> dict:
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
            generation = self.generation

        result = load()
        with self.lock:
            # A concurrent write may have invalidated this result while SQL ran.
            if generation == self.generation:
                self.entries[key] = result
                self.entries.move_to_end(key)
                if len(self.entries) > self.capacity:
                    self.entries.popitem(last=False)
        return result

    def invalidate(self, specialist_id: int) -> None:
        with self.lock:
            self.generation += 1
            for key in list(self.entries):
                if key.specialist_id is None or key.specialist_id == specialist_id:
                    del self.entries[key]

    def clear(self) -> None:
        with self.lock:
            self.generation += 1
            self.entries.clear()

    def snapshot(self) -> list[dict]:
        with self.lock:
            return [
                {"key": asdict(key), "value": value}
                for key, value in self.entries.items()
            ]


schedule_cache = ScheduleCache()
