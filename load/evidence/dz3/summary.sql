EXPLAIN (ANALYZE, BUFFERS)
SELECT specialist_id, starts_at, ends_at FROM sergey_rodionov.slots
WHERE starts_at < TIMESTAMPTZ '2027-01-01 00:00:00+03'
AND ends_at > TIMESTAMPTZ '2026-01-01 00:00:00+03';
