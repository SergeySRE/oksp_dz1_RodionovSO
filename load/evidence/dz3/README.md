# ДЗ № 3. Измерения 13.12.2026

Исходный сервис снят на `f7948f5`. Версии всех прогонов, параметры, образ приложения и коды k6 приведены в `stage.json` в папках ступеней. Испытания проведены в отдельном Compose-проекте `sergey_rodionov_dz3` с собственным томом. Сценарий `load/step.js` взят из ДЗ № 2 без изменений. Перед каждой ступенью восстановлено WORKING. Перед итоговыми ступенями выполнен сброс кеша отдельным HTTP-запросом. После исходной сводки при двух запросах в секунду CPU не вернулся к простою за отведённое время. Перед дополнительной ступенью 32 VU перезапущено приложение того же образа. Сведения о перезапусках сохранены в файлах подготовки.

- Исходные тесты и одиночные HTTP-замеры: [pytest](before-pytest.txt), [сводка](before-summary.jsonl), [расписание](before-schedule.jsonl).
- SQL: [журнал PostgreSQL](before-postgres.txt) и [план](summary-plan.txt), [исходный SELECT с EXPLAIN](summary.sql). Журнал включает служебный старт и логин. Фрагмент отчёта содержит четыре SELECT от запроса сводки.
- Итоговая проверка: [pytest](after-pytest.txt), [HTTP-проверка расписания и двух бронирований](after-schedule.jsonl).
- Нагрузка: [сводная таблица](comparison.csv). В каждой папке лежат сводка и исходный поток k6, журнал приложения и временные ряды CPU, памяти и соединений.
- Фактическая частота в CSV взята из k6 и включает время ожидания завершения итераций. `success_window` считает только ответы HTTP 2xx, полученные до конца заданного окна. CPU из docker stats выражен в процентах одного ядра, медиана рассчитана с пятой секунды до конца окна.

Сборка итогового стенда:

```bash
DZ_CACHE_ENABLED=true DZ_CACHE_INSPECT=true docker compose -p sergey_rodionov_dz3 -f load/compose.yaml up -d --build app
docker compose -p sergey_rodionov_dz3 -f load/compose.yaml exec -T app pytest -q
```

Контрольный вызов расписания, смена фильтров, два одновременных бронирования и отмена. Команда `seed` заменяет данные выделенного тома ДЗ3 на синтетическое наполнение.

```bash
docker compose -p sergey_rodionov_dz3 -f load/compose.yaml exec -T app python -m app.cli init-db
docker compose -p sergey_rodionov_dz3 -f load/compose.yaml exec -T app python -m app.cli seed --size working
docker compose -p sergey_rodionov_dz3 -f load/compose.yaml exec -T app python - --behaviour < load/dz3_probe.py
```

Два сценария k6. В итоговых прогонах имена папок имеют префикс `dz3-after-`. Для нового прогона нужен свободный идентификатор.

```bash
python3 load/run_step.py mixed dz3-after-mixed-half --project sergey_rodionov_dz3 --clear-schedule-cache --rate 1 --time-unit-seconds 2 --seconds 240 --vus 20
python3 load/run_step.py heavy dz3-after-heavy-1 --project sergey_rodionov_dz3 --clear-schedule-cache --rate 1 --seconds 30 --vus 20
```

Остальные сочетания (частота, длительность, VU): смешанный (1; 30 с; 20), (0,25; 480 с; 20), сводка (2; 30 с; 20), сводка контрольная (2; 30 с; 32). Частота 0,25 задаётся как один старт за 4 секунды. В основной версии один процесс Uvicorn, на котором хранится кеш расписания. Для нескольких рабочих процессов кеш следует отключать. Диагностические маршруты открываются только настройкой тестового стенда после входа.

Пересчёт CSV из сохранённых данных:

```bash
python3 load/dz3_compare.py load/evidence/dz3
```
