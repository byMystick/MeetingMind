import { shouldRefreshSelected } from "./polling.mjs";

const state = {
  meetings: [],
  selectedId: null,
  pollTimer: null,
};

const list = document.querySelector("#meeting-list");
const emptyState = document.querySelector("#empty-state");
const meetingCount = document.querySelector("#meeting-count");
const rowTemplate = document.querySelector("#meeting-row-template");
const dialog = document.querySelector("#upload-dialog");
const form = document.querySelector("#upload-form");
const fileInput = document.querySelector("#media-input");
const fileLabel = document.querySelector("#file-label");
const dropZone = document.querySelector("#drop-zone");
const uploadError = document.querySelector("#upload-error");
const progress = document.querySelector("#upload-progress");
const progressLabel = document.querySelector("#upload-progress-label");
const progressBar = document.querySelector("#upload-progress-bar");
const submitButton = document.querySelector("#submit-upload");
const inspector = document.querySelector("#inspector");
const inspectorContent = document.querySelector("#inspector-content");
const scrim = document.querySelector("#scrim");

const statusLabels = {
  uploaded: ["Загружена", "working"],
  queued: ["В очереди", "working"],
  preparing: ["Подготовка", "working"],
  ready: ["Аудио готово", "ready"],
  transcription_queued: ["Текст в очереди", "working"],
  transcribing: ["Расшифровка", "working"],
  transcribed: ["Текст готов", "ready"],
  diarization_queued: ["Участники в очереди", "working"],
  diarizing: ["Разделение участников", "working"],
  diarized: ["Участники готовы", "ready"],
  failed: ["Ошибка", "failed"],
};

const stageLabels = {
  upload: "Загрузка",
  prepare: "Подготовка аудио",
  prepared: "Аудио подготовлено",
  transcribe: "Распознавание речи",
  transcribed: "Расшифровка готова",
  diarize: "Разделение участников",
  diarized: "Участники определены",
};

function escapeHtml(value) {
  const node = document.createElement("span");
  node.textContent = value ?? "";
  return node.innerHTML;
}

function formatDate(value) {
  return new Intl.DateTimeFormat("ru", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(value));
}

function formatDuration(milliseconds) {
  if (!milliseconds) return "—";
  const totalSeconds = Math.round(milliseconds / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  return hours
    ? `${hours}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}`
    : `${minutes}:${String(seconds).padStart(2, "0")}`;
}

function formatBytes(bytes) {
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} КБ`;
  return `${(bytes / 1024 / 1024).toFixed(1)} МБ`;
}

function pluralMeetings(count) {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return `${count} встреча`;
  if ([2, 3, 4].includes(mod10) && ![12, 13, 14].includes(mod100)) return `${count} встречи`;
  return `${count} встреч`;
}

async function api(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || "Сервис временно недоступен.");
  }
  return response.json();
}

async function loadMeetings({ silent = false } = {}) {
  try {
    const meetings = await api("/api/meetings");
    const previouslySelected = state.meetings.find(
      (meeting) => meeting.id === state.selectedId,
    );
    const dataChanged = JSON.stringify(meetings) !== JSON.stringify(state.meetings);
    state.meetings = meetings;
    if (dataChanged) renderMeetings();
    if (state.selectedId) {
      const selected = state.meetings.find((meeting) => meeting.id === state.selectedId);
      if (shouldRefreshSelected(previouslySelected?.status, selected?.status)) {
        await openMeeting(state.selectedId, { keepOpen: true });
      }
    }
  } catch (error) {
    if (!silent) {
      list.innerHTML = `<p class="error-message">${escapeHtml(error.message)}</p>`;
    }
  }
}

function renderMeetings() {
  list.replaceChildren();
  meetingCount.textContent = pluralMeetings(state.meetings.length);
  emptyState.hidden = state.meetings.length !== 0;

  state.meetings.forEach((meeting, index) => {
    const row = rowTemplate.content.firstElementChild.cloneNode(true);
    const [label, tone] = statusLabels[meeting.status] || [meeting.status, "working"];
    row.dataset.id = meeting.id;
    row.style.animationDelay = `${Math.min(index * 45, 260)}ms`;
    row.querySelector("[data-title]").textContent = meeting.title;
    row.querySelector("[data-meta]").textContent = meeting.description || "Без описания";
    row.querySelector("[data-date]").textContent = formatDate(meeting.created_at);
    row.querySelector("[data-duration]").textContent = formatDuration(meeting.duration_ms);
    const status = row.querySelector("[data-status]");
    status.textContent = label;
    status.dataset.tone = tone;
    row.addEventListener("click", () => openMeeting(meeting.id));
    list.append(row);
  });
}

async function openMeeting(meetingId, { keepOpen = false } = {}) {
  try {
    const meeting = await api(`/api/meetings/${meetingId}`);
    state.selectedId = meetingId;
    renderInspector(meeting);
    if (!keepOpen) {
      scrim.hidden = false;
      inspector.setAttribute("aria-hidden", "false");
      requestAnimationFrame(() => inspector.classList.add("is-open"));
    }
  } catch (error) {
    inspectorContent.innerHTML = `<p class="error-message">${escapeHtml(error.message)}</p>`;
  }
}

function renderInspector(meeting) {
  const [label, tone] = statusLabels[meeting.status] || [meeting.status, "working"];
  const original = meeting.media_assets.find((asset) => asset.kind === "original");
  const normalized = meeting.media_assets.find((asset) => asset.kind === "normalized_audio");
  const latestJob = [...meeting.jobs].sort(
    (a, b) => new Date(b.created_at) - new Date(a.created_at),
  )[0];
  const transcript = meeting.transcript_segments || [];
  const speakers = meeting.speakers || [];

  inspectorContent.innerHTML = `
    <header class="inspector-title">
      <p class="eyebrow">Встреча</p>
      <h2>${escapeHtml(meeting.title)}</h2>
      <p>${escapeHtml(meeting.description || "Описание не добавлено")}</p>
      <i class="status-badge" data-tone="${tone}">${escapeHtml(label)}</i>
    </header>
    <section class="inspector-block">
      <h3>Обработка</h3>
      <dl class="detail-list">
        <div><dt>Этап</dt><dd>${escapeHtml(stageLabels[meeting.current_stage] || meeting.current_stage)}</dd></div>
        <div><dt>Попытка</dt><dd>${latestJob?.attempt || 1}</dd></div>
        <div><dt>Длительность</dt><dd>${formatDuration(meeting.duration_ms)}</dd></div>
        <div><dt>Добавлена</dt><dd>${formatDate(meeting.created_at)}</dd></div>
      </dl>
    </section>
    <section class="inspector-block">
      <h3>Файлы</h3>
      <dl class="detail-list">
        ${
          original
            ? `<div><dt>Исходник</dt><dd>${escapeHtml(original.original_name || "Запись")} · ${formatBytes(original.size_bytes)}</dd></div>`
            : "<div><dt>Исходник</dt><dd>Нет файла</dd></div>"
        }
        ${
          normalized
            ? `<div><dt>Подготовленный звук</dt><dd>${formatBytes(normalized.size_bytes)}</dd></div>`
            : "<div><dt>Подготовленный звук</dt><dd>Ожидается</dd></div>"
        }
      </dl>
      ${
        normalized
          ? `<audio id="meeting-audio" class="audio-player" controls preload="metadata" src="/api/media/${normalized.id}"></audio>`
          : ""
      }
      ${
        meeting.status === "ready"
          ? `<button class="primary-button transcript-action" data-transcribe="${meeting.id}" type="button">
               Расшифровать локально
             </button>`
          : ""
      }
    </section>
    ${
      meeting.status === "transcribed" || meeting.status === "diarized"
        ? `<section class="inspector-block">
             <label class="speaker-count-field">
               <span>Сколько участников слышно</span>
               <input data-speaker-count type="number" min="1" max="20" value="${meeting.speaker_count || 4}" />
             </label>
             <button class="primary-button diarize-action" data-diarize="${meeting.id}" type="button">
               ${meeting.status === "diarized" ? "Повторить разделение" : "Разделить участников локально"}
             </button>
           </section>`
        : ""
    }
    ${
      speakers.length
        ? `<section class="inspector-block speaker-block">
             <div class="transcript-head"><h3>Участники</h3><span>${speakers.length}</span></div>
             <div class="speaker-list">
               ${speakers.map(renderSpeaker).join("")}
             </div>
           </section>`
        : ""
    }
    ${
      ["transcribed", "diarization_queued", "diarizing", "diarized"].includes(meeting.status)
        ? `<section class="inspector-block transcript-block">
             <div class="transcript-head">
               <h3>Расшифровка</h3>
               <span>${transcript.length} сегм.</span>
             </div>
             ${
               transcript.length
                 ? `<div class="transcript-list">
                      ${transcript.map((segment, index) => renderTranscriptSegment(segment, index, transcript, speakers)).join("")}
                    </div>`
                 : `<p class="transcript-empty">Речь в записи не обнаружена.</p>`
             }
           </section>`
        : ""
    }
    ${
      meeting.safe_error_message
        ? `<section class="inspector-block">
             <h3>Ошибка</h3>
             <p class="error-message">${escapeHtml(meeting.safe_error_message)}</p>
             <button class="primary-button retry-button" data-retry="${meeting.id}" type="button">Повторить обработку</button>
           </section>`
        : ""
    }
  `;

  inspectorContent.querySelector("[data-retry]")?.addEventListener("click", retryMeeting);
  inspectorContent
    .querySelector("[data-transcribe]")
    ?.addEventListener("click", transcribeMeeting);
  inspectorContent.querySelector("[data-diarize]")?.addEventListener("click", diarizeMeeting);
  inspectorContent.querySelectorAll("[data-speaker]").forEach((input) => {
    input.addEventListener("change", saveSpeakerName);
  });
  inspectorContent.querySelectorAll("[data-seek]").forEach((button) => {
    button.addEventListener("click", seekTranscript);
  });
  inspectorContent.querySelectorAll("[data-segment]").forEach((textarea) => {
    textarea.addEventListener("change", saveTranscriptSegment);
  });
  inspectorContent.querySelectorAll("[data-reset-segment]").forEach((button) => {
    button.addEventListener("click", resetTranscriptSegment);
  });
}

function renderSpeaker(speaker) {
  return `<label class="speaker-row">
    <span>${escapeHtml(speaker.label.replace("SPEAKER_", "Участник "))}</span>
    <input data-speaker="${speaker.id}" maxlength="100" value="${escapeHtml(speaker.display_name || "")}" placeholder="Имя" />
  </label>`;
}

function renderTranscriptSegment(segment, index, transcript, speakers) {
  const text = segment.edited_text ?? segment.original_text;
  const speaker = speakers.find((item) => item.id === segment.speaker_id);
  const previous = transcript[index - 1];
  const joinsPrevious = Boolean(
    speaker && previous?.speaker_id === segment.speaker_id && segment.start_ms - previous.end_ms <= 1500,
  );
  return `
    <article class="transcript-segment ${joinsPrevious ? "joins-previous" : ""}">
      <button class="timestamp-button" type="button" data-seek="${segment.start_ms}">
        ${formatDuration(segment.start_ms)}
      </button>
      <div>
        ${speaker && !joinsPrevious ? `<strong class="segment-speaker">${escapeHtml(speaker.display_name || speaker.label.replace("SPEAKER_", "Участник "))}</strong>` : ""}
        <textarea rows="1" data-segment="${segment.id}" data-original="${escapeHtml(segment.original_text)}">${escapeHtml(text)}</textarea>
        <div class="segment-meta">
          <span data-save-state>${segment.edited_text === null ? "Оригинал" : "Изменено"}</span>
          <button type="button" data-reset-segment="${segment.id}" ${segment.edited_text === null ? "hidden" : ""}>
            Вернуть оригинал
          </button>
        </div>
      </div>
    </article>
  `;
}

async function diarizeMeeting(event) {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "Ставим в очередь…";
  try {
    const meeting = await api(`/api/meetings/${button.dataset.diarize}/diarize`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        speaker_count: Number(button.parentElement.querySelector("[data-speaker-count]").value),
      }),
    });
    renderInspector(meeting);
    await loadMeetings({ silent: true });
  } catch (error) {
    button.disabled = false;
    button.textContent = error.message;
  }
}

async function saveSpeakerName(event) {
  const input = event.currentTarget;
  input.disabled = true;
  try {
    await api(`/api/speakers/${input.dataset.speaker}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ display_name: input.value }),
    });
    input.disabled = false;
    await openMeeting(state.selectedId, { keepOpen: true });
  } catch (error) {
    input.disabled = false;
    input.value = error.message;
  }
}

async function transcribeMeeting(event) {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = "Ставим в очередь…";
  try {
    const meeting = await api(`/api/meetings/${button.dataset.transcribe}/transcribe`, {
      method: "POST",
    });
    renderInspector(meeting);
    await loadMeetings({ silent: true });
  } catch (error) {
    button.disabled = false;
    button.textContent = error.message;
  }
}

function seekTranscript(event) {
  const audio = inspectorContent.querySelector("#meeting-audio");
  if (!audio) return;
  audio.currentTime = Number(event.currentTarget.dataset.seek) / 1000;
  audio.play().catch(() => {});
}

async function saveTranscriptSegment(event) {
  const textarea = event.currentTarget;
  const stateLabel = textarea.parentElement.querySelector("[data-save-state]");
  const resetButton = textarea.parentElement.querySelector("[data-reset-segment]");
  stateLabel.textContent = "Сохранение…";
  try {
    const segment = await api(`/api/transcript-segments/${textarea.dataset.segment}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: textarea.value }),
    });
    stateLabel.textContent = segment.edited_text === null ? "Оригинал" : "Сохранено";
    resetButton.hidden = segment.edited_text === null;
  } catch (error) {
    stateLabel.textContent = error.message;
  }
}

async function resetTranscriptSegment(event) {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const segment = await api(`/api/transcript-segments/${button.dataset.resetSegment}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: null }),
    });
    const textarea = button.closest(".transcript-segment").querySelector("[data-segment]");
    textarea.value = segment.original_text;
    button.hidden = true;
    button.disabled = false;
    textarea.parentElement.querySelector("[data-save-state]").textContent = "Оригинал";
  } catch (error) {
    button.disabled = false;
    button.textContent = error.message;
  }
}

async function retryMeeting(event) {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    const meeting = await api(`/api/meetings/${button.dataset.retry}/retry`, {
      method: "POST",
    });
    renderInspector(meeting);
    await loadMeetings({ silent: true });
  } catch (error) {
    button.disabled = false;
    button.textContent = error.message;
  }
}

function closeInspector() {
  inspector.classList.remove("is-open");
  inspector.setAttribute("aria-hidden", "true");
  window.setTimeout(() => {
    scrim.hidden = true;
    state.selectedId = null;
  }, 260);
}

function openUpload() {
  uploadError.hidden = true;
  progress.hidden = true;
  form.reset();
  fileLabel.textContent = "Перетащите запись сюда";
  dialog.showModal();
  window.setTimeout(() => form.elements.title.focus(), 120);
}

function closeUpload() {
  if (!submitButton.disabled) dialog.close();
}

function updateFileLabel() {
  const file = fileInput.files[0];
  fileLabel.textContent = file ? file.name : "Перетащите запись сюда";
}

function uploadMeeting(event) {
  event.preventDefault();
  uploadError.hidden = true;
  progress.hidden = false;
  submitButton.disabled = true;
  const request = new XMLHttpRequest();
  request.open("POST", "/api/meetings");

  request.upload.addEventListener("progress", (uploadEvent) => {
    if (!uploadEvent.lengthComputable) return;
    const percent = Math.round((uploadEvent.loaded / uploadEvent.total) * 100);
    progressLabel.textContent = `Загрузка · ${percent}%`;
    progressBar.style.width = `${percent}%`;
  });

  request.addEventListener("load", async () => {
    submitButton.disabled = false;
    if (request.status >= 200 && request.status < 300) {
      const meeting = JSON.parse(request.responseText);
      dialog.close();
      await loadMeetings();
      openMeeting(meeting.id);
      return;
    }
    const body = JSON.parse(request.responseText || "{}");
    uploadError.textContent = body.detail || "Не удалось загрузить запись.";
    uploadError.hidden = false;
    progress.hidden = true;
  });

  request.addEventListener("error", () => {
    submitButton.disabled = false;
    progress.hidden = true;
    uploadError.textContent = "Соединение с сервисом прервано.";
    uploadError.hidden = false;
  });

  request.send(new FormData(form));
}

document.querySelector("#open-upload").addEventListener("click", openUpload);
document.querySelectorAll("[data-open-upload]").forEach((button) => {
  button.addEventListener("click", openUpload);
});
document.querySelector("#close-upload").addEventListener("click", closeUpload);
document.querySelector("#cancel-upload").addEventListener("click", closeUpload);
document.querySelector("#close-inspector").addEventListener("click", closeInspector);
scrim.addEventListener("click", closeInspector);
fileInput.addEventListener("change", updateFileLabel);
form.addEventListener("submit", uploadMeeting);

["dragenter", "dragover"].forEach((eventName) => {
  dropZone.addEventListener(eventName, (event) => {
    event.preventDefault();
    dropZone.classList.add("is-dragging");
  });
});

["dragleave", "drop"].forEach((eventName) => {
  dropZone.addEventListener(eventName, () => dropZone.classList.remove("is-dragging"));
});

dropZone.addEventListener("drop", (event) => {
  event.preventDefault();
  if (event.dataTransfer.files.length) {
    fileInput.files = event.dataTransfer.files;
    updateFileLabel();
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && inspector.classList.contains("is-open")) closeInspector();
});

loadMeetings();
state.pollTimer = window.setInterval(() => loadMeetings({ silent: true }), 2500);
