# Модель данных

Это логическая модель. Точные SQL-типы, индексы и ограничения фиксируются в
миграциях на этапе реализации.

## Meeting

- `id`
- `title`
- `description` (необязательно)
- `meeting_date` (необязательно)
- `language`
- `status`
- `current_stage`
- `duration_ms` (необязательно до подготовки)
- `speaker_count` (заданное пользователем число участников)
- `created_at`, `updated_at`

В первой однопользовательской версии `owner_id` не требуется. Он добавляется
вместе с авторизацией, а не заранее.

## MediaAsset

- `id`, `meeting_id`
- `kind`: `original`, `normalized_audio`
- `original_name`
- `storage_key`
- `mime_type`
- `size_bytes`
- `sha256`
- `duration_ms`
- `created_at`

Ограничение уникальности на `(meeting_id, kind)` не позволяет повторной
обработке плодить артефакты одного назначения.

## ProcessingJob

- `id`, `meeting_id`
- `stage`
- `status`: `queued`, `running`, `succeeded`, `failed`
- `attempt`
- `error_code`, `safe_error_message`
- `started_at`, `finished_at`

## Speaker

- `id`, `meeting_id`
- `label`: исходное имя вида `SPEAKER_00`
- `display_name`: имя, заданное пользователем
- `sort_order`

Голосовые биометрические шаблоны в первой версии не хранятся.

## TranscriptSegment

- `id`, `meeting_id`
- `start_ms`, `end_ms`
- `original_text`
- `edited_text` (необязательно)
- `confidence` (необязательно)
- `sequence`
- `speaker_id` (необязательно, если нет надёжного пересечения с речью)

Показываемый текст равен `edited_text`, если он задан, иначе `original_text`.
Правка не уничтожает результат распознавания.

`speaker_id` указывает на изменяемое имя спикера. Повтор диаризации не
перезаписывает имена совпавших меток кластеров.

## AnalysisRun

- `id`, `meeting_id`
- `provider`, `model`, `prompt_version`
- `input_revision`
- `status`
- `created_at`

`input_revision` связывает анализ с конкретной версией расшифровки. После правок
старый анализ можно пометить устаревшим.

## Finding

Единая сущность для выводов:

- `id`, `analysis_run_id`
- `kind`: `summary`, `decision`, `action_item`, `risk`, `open_question`
- `title` (необязательно)
- `text`
- `assignee` и `due_date` (только для задач)
- `review_status`: `proposed`, `confirmed`, `rejected`
- `confidence` (необязательно)
- `edited_by_user`
- `sort_order`

## FindingEvidence

- `finding_id`
- `segment_id`

Связь многие-ко-многим позволяет одному выводу опираться на несколько реплик.
Решение или задача без evidence сохраняется как предложение, но не считается
подтверждённым фактом.

## Инварианты

- интервалы сегмента неотрицательны, `start_ms < end_ms`;
- порядок сегментов стабилен в пределах встречи;
- все связанные сущности принадлежат одной встрече;
- успешная стадия имеет сохранённый результат;
- повтор стадии не создаёт дубликаты;
- пользовательская правка не перезаписывает исходные данные модели.
