# Локальная разработка

## Требования

- Docker Desktop;
- Docker Compose;
- Git;
- браузер.
- Node.js для модульного теста логики интерфейса.

Python, FFmpeg и `whisper.cpp` устанавливать на хост не обязательно: они
находятся в контейнере.

## Запуск

```bash
docker compose up -d --build
```

При первом запуске отдельный служебный контейнер загружает мультиязычную модель
Whisper `small` размером около 466 МБ, проверяет её checksum и сохраняет в
именованном volume `whisper-models`. Записи и тексты при этом никуда не
передаются.

По умолчанию интерфейс и API доступны на `http://localhost:8000`. Чтобы выбрать
другой порт:

```bash
MM_PORT=8025 docker compose up -d
```

Состояние:

```bash
docker compose ps
curl http://localhost:8000/health
curl http://localhost:8000/ready
```

Остановка без удаления данных:

```bash
docker compose stop
```

Команда `docker compose down` удаляет контейнеры и сеть, но сохраняет именованные
volumes. Не использовать `docker compose down -v`, если рабочие встречи нужны.

## Тесты

```bash
docker compose --profile test run --rm test
node --test tests/frontend_polling.test.mjs
```

Статические проверки:

```bash
docker compose --profile test run --rm test ruff check app tests migrations scripts
docker compose --profile test run --rm test mypy app
```

## Логи

```bash
docker compose logs -f api
docker compose logs -f worker
```

В обычных логах не должно быть текста встреч или содержимого файлов. Для
диагностики используются `meeting_id`, `job_id`, стадия и попытка.

## Данные

PostgreSQL, Redis, медиа и модель распознавания используют именованные Docker
volumes. Локальный каталог `video/` предназначен только для ручной приёмки и
исключён из Git и Docker build context. Модели и `benchmark-output/` также не
попадают в репозиторий.

## Миграции

API автоматически выполняет `alembic upgrade head` перед запуском. Новое
изменение модели должно сопровождаться новой миграцией:

```bash
docker compose run --rm api alembic revision --autogenerate -m "описание"
```

Резервное копирование, восстановление и безопасное обновление описаны в
[`OPERATIONS.md`](OPERATIONS.md).
