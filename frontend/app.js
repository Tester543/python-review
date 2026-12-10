"use strict";

const MAX_FILES = 5;
const MAX_FILE_KIB = 256;
const STATUS = {
  reviewed: "Проверен",
  partial: "Частично проверен",
  rejected: "Пропущен",
  error: "Ошибка",
};
const SEVERITY = { high: "Высокая", medium: "Средняя", low: "Низкая" };
// Текущая проверка live продолжает идти, когда view показывает историю.
const state = { files: [], pending: false, live: null, view: null, previewVersion: 0, cellOffsets: new Map() };
const fileProgress = new Map();
const TOTALS = { reviewed: "Полностью", partial: "Частично", rejected: "Пропущено", error: "Со сбоем" };

const get = (id) => document.getElementById(id);
const uploadView = get("upload-view");
const resultView = get("result-view");
const input = get("file-input");
const dropArea = get("drop-area");
const chooseButton = get("choose-files");
const clearButton = get("clear-files");
const reviewButton = get("review-button");
const alertBox = get("upload-error");
const liveButton = get("live-button");
const historyDate = new Intl.DateTimeFormat("ru", { dateStyle: "short", timeStyle: "short" });
let historyRefresh = 0;

function element(tag, className, text = "") {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text) item.textContent = text;
  return item;
}

function alertUser(text = "") {
  alertBox.textContent = text;
  alertBox.hidden = !text;
}

function historyNotice(text = "") {
  const note = get("history-notice");
  note.textContent = text;
  note.hidden = !text;
}

async function refreshHistory() {
  const revision = ++historyRefresh;
  const entries = await reviewHistory.recent();
  // Более позднее обновление списка имеет приоритет.
  if (revision !== historyRefresh) return;
  const list = get("recent-files");
  list.replaceChildren();
  for (const entry of entries) {
    const item = element("li", "");
    const button = element("button", "recent-file");
    button.type = "button";
    const name = element("strong", "", entry.result.filename);
    const details = element("span", "", `${historyDate.format(entry.date)} · ${STATUS[entry.result.status]} · замечаний: ${entry.result.findings.length}`);
    const action = element("span", "recent-action", "Открыть →");
    const description = element("span", "recent-description");
    description.append(name, details);
    button.append(description, action);
    button.addEventListener("click", () => {
      if (state.live) state.live.autoOpen = false;
      openReport({
        report: {
          files: [entry.result], docx_base64: entry.docx_base64,
          docx_error: entry.docx_base64 ? "" : "Для этого файла Word-отчёт не сохранился.",
        },
        sources: new Map([[entry.result.file_id, entry.source]]),
        selectedId: entry.result.file_id,
        date: entry.date,
      });
    });
    item.append(button);
    list.append(item);
  }
  get("recent").hidden = !entries.length;
}

async function remember(event, source) {
  if (!source || !["reviewed", "partial"].includes(event.file.status)) return;
  try {
    await reviewHistory.save({
      result: event.file, source, docx_base64: event.docx_base64, date: Date.now(),
    });
    await refreshHistory();
    historyNotice();
  } catch {
    historyNotice("Не удалось сохранить недавнюю проверку в этом браузере.");
  }
}

function updateNavigation() {
  const active = state.live;
  liveButton.hidden = !active || state.view === active || (!state.pending && !active.report.files.length);
  liveButton.textContent = state.pending ? "Текущая проверка" : "Последний запуск";
}

function displayNames(items, getName) {
  // Для файлов с одинаковыми именами добавляем позицию в загрузке.
  const counts = new Map();
  for (const item of items) {
    const key = getName(item).toLowerCase();
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  return items.map((item, index) => {
    const name = getName(item);
    return counts.get(name.toLowerCase()) > 1 ? name + " · файл " + (index + 1) : name;
  });
}

function fileSize(size) {
  return size < 1024 ? size + " байт" : (size / 1024).toLocaleString("ru", { maximumFractionDigits: 1 }) + " КиБ";
}

function precheck(file) {
  // Предупреждения формы дублируют простые проверки API.
  if (!/\.(py|ipynb)$/i.test(file.name)) return "Будет пропущен · нужен файл .py или .ipynb";
  if (file.size > MAX_FILE_KIB * 1024) return `Будет пропущен · больше ${MAX_FILE_KIB} КиБ`;
  if (file.size === 0) return "Будет пропущен · файл пуст";
  return "";
}

function renderQueue() {
  const eligible = state.files.filter((file) => !precheck(file)).length;
  const names = displayNames(state.files, (file) => file.name);
  const list = get("file-list");
  list.replaceChildren();
  state.files.forEach((file, index) => {
    const row = element("li", "file-entry");
    const description = element("div", "file-info");
    const warning = precheck(file);
    const progress = fileProgress.get(index + 1);
    description.append(
      element("strong", "", names[index]),
      element("small", progress?.warning || (!progress && warning) ? "invalid" : "",
        progress?.label || warning || fileSize(file.size)),
    );
    const remove = element("button", "button remove", "Убрать");
    remove.type = "button";
    remove.disabled = state.pending;
    remove.setAttribute("aria-label", "Убрать " + names[index]);
    remove.addEventListener("click", () => {
      state.files.splice(index, 1);
      alertUser();
      renderQueue();
      const remaining = list.querySelectorAll("button");
      (remaining[Math.min(index, remaining.length - 1)] || chooseButton).focus();
    });
    row.append(description, remove);
    list.append(row);
  });
  get("queue").hidden = state.files.length === 0;
  get("upload-actions").hidden = state.files.length === 0;
  get("queue-summary").textContent = eligible === state.files.length ? "Выбранные файлы"
    : eligible ? `Будут проверены ${eligible} из ${state.files.length}` : "Нет подходящих файлов для проверки";
  get("file-counter").textContent = state.files.length + " из " + MAX_FILES;
  clearButton.disabled = state.pending;
  reviewButton.disabled = state.pending || eligible === 0;
}

function addFiles(added) {
  if (state.pending || !added.length) return;
  if (state.files.length + added.length > MAX_FILES) {
    alertUser("За одну проверку можно выбрать до 5 файлов. Уберите лишние и повторите выбор.");
    return;
  }
  state.files.push(...added);
  alertUser();
  renderQueue();
}

function setPending(pending) {
  state.pending = pending;
  get("drop-content").hidden = pending;
  get("processing").hidden = !pending;
  input.disabled = pending;
  chooseButton.disabled = pending;
  reviewButton.textContent = pending ? "Проверяем…" : "Проверить код";
  renderQueue();
  updateNavigation();
}

function showProgress(event) {
  // События обновляют форму и отчёт независимо от открытого экрана.
  const setPhase = (title, detail = "") => {
    get("processing-phase").textContent = get("report-phase").textContent = title;
    get("processing-detail").textContent = get("report-detail").textContent = detail;
  };
  if (event.event === "word") {
    setPhase("Формируем Word-отчёт");
    return;
  }
  if (!["checking", "retrying", "phase", "file_done"].includes(event.event)) return;
  const finished = event.event === "file_done";
  const label = finished ? STATUS[event.status]
    : event.stage === "ruff" ? "Проверка Ruff"
    : event.stage === "qwen" ? `Qwen · фрагмент ${event.fragment} из ${event.fragments}`
    : event.event === "retrying" ? "Повторная попытка" : "Проверяем";
  const warning = finished && event.status !== "reviewed";
  const reason = warning && event.message ? " · " + event.message : "";
  fileProgress.set(event.file_id, { label: label + reason, warning });
  setPhase("Файл " + event.file_id + " из " + event.total + " · " + label, event.filename);
  if (!uploadView.hidden) renderQueue();
  if (finished && event.file) {
    const run = state.live;
    run.report.files.push(event.file);
    const first = run.selectedId === null;
    if (first) run.selectedId = event.file.file_id;
    void remember(event, run.sources.get(event.file.file_id));
    if (state.view === run) renderResult(first);
    else if (!state.view && run.autoOpen) openReport(run);
  }
}

function openReport(view) {
  state.previewVersion++;
  state.view = view;
  get("file-tabs").replaceChildren();
  get("filter-source").value = get("filter-severity").value = "";
  uploadView.hidden = true;
  resultView.hidden = false;
  setPanel("findings");
  renderResult();
  updateNavigation();
  get("result-title").focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

async function readReview(response) {
  if (!response.headers.get("content-type")?.includes("application/x-ndjson")) {
    return await response.json().catch(() => null);
  }

  let buffer = "";
  let report = null;
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      // Одна строка события может прийти в нескольких сетевых блоках.
      const lines = (buffer + value).split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        const event = JSON.parse(line);
        if (event.event === "result") report = event.report;
        else showProgress(event);
      }
    }
  } finally {
    reader.releaseLock();
  }
  return report;
}

async function submitReview() {
  if (state.pending || !state.files.some((file) => !precheck(file))) return;
  alertUser();
  fileProgress.clear();
  get("processing-phase").textContent = "Принимаем файлы";
  get("processing-detail").textContent = "";
  get("report-phase").textContent = "Принимаем файлы";
  get("report-detail").textContent = "";
  // Позиции источников остаются привязаны к отчёту этого запуска.
  const run = {
    report: { files: [] }, sources: new Map(state.files.map((file, index) => [index + 1, file])),
    selectedId: null, autoOpen: true, date: Date.now(),
  };
  state.live = run;
  const started = performance.now();
  const tick = () => {
    const seconds = Math.floor((performance.now() - started) / 1000);
    get("upload-timer").textContent = get("report-timer").textContent = `${seconds} с`;
  };
  tick();
  const timer = setInterval(tick, 1000);
  setPending(true);
  try {
    const form = new FormData();
    for (const file of state.files) form.append("files", file, file.name);
    const response = await fetch("/api/review?include_docx=true&stream=true&history=true", { method: "POST", body: form });
    const result = await readReview(response);
    if (!response.ok || !Array.isArray(result?.files)) {
      throw new Error(result?.error?.message || "Сервис проверки вернул ошибку. Попробуйте ещё раз.");
    }
    run.report = result;
    const first = result.files.find((file) => file.findings.length > 0)
      || result.files.find((file) => file.status !== "rejected") || result.files[0];
    const refresh = run.selectedId === null;
    if (refresh) run.selectedId = first.file_id;
    if (state.view === run) renderResult(refresh);
    else if (!state.view && run.autoOpen) openReport(run);
  } catch (error) {
    const detail = error instanceof TypeError || error instanceof SyntaxError
      ? "Связь с сервером прервалась. Файлы остались в списке. Запустите проверку ещё раз."
      : error.message;
    run.report.docx_error = detail;
    if (state.view === run) {
      renderResult(false);
    } else {
      alertUser(detail);
    }
  } finally {
    clearInterval(timer);
    fileProgress.clear();
    setPending(false);
    if (state.view === run) renderResult(false);
  }
}

function renderResult(refreshSelected = true) {
  const view = state.view;
  const { files, elapsed_ms: elapsed } = view.report;
  const archived = view !== state.live;
  get("download-report").disabled = !view.report.docx_base64;
  get("report-progress").hidden = !state.pending || archived;
  get("report-details").hidden = !files.length;
  get("report-metrics").hidden = !files.length;
  const wordError = get("word-error");
  wordError.textContent = view.report.docx_error || "";
  wordError.hidden = !view.report.docx_error;
  const count = files.reduce((total, file) => total + file.findings.length, 0);
  const seconds = (elapsed / 1000).toLocaleString("ru", { maximumFractionDigits: 1 });
  get("report-summary").textContent = archived
    ? `Из истории · ${historyDate.format(view.date)} · замечаний: ${count}`
    : `Результаты по ${files.length} из ${view.sources.size} · замечаний: ${count}`
      + (elapsed == null ? "" : ` · ${seconds} с`);
  get("report-metrics").replaceChildren(...Object.entries(TOTALS).map(([status, label]) => {
    const card = element("div", "metric " + status);
    card.append(element("strong", "", String(files.filter((file) => file.status === status).length)),
      element("span", "", label));
    return card;
  }));
  const names = displayNames(files, (file) => file.filename);
  const tabs = get("file-tabs");
  files.forEach((file, index) => {
    let tab = tabs.children[index];
    if (!tab) {
      tab = element("button", "file-tab");
      tab.type = "button";
      tab.dataset.fileId = String(file.file_id);
      tab.addEventListener("click", () => {
        if (view.selectedId === file.file_id) return;
        view.selectedId = file.file_id;
        setPanel("findings");
        get("filter-source").value = get("filter-severity").value = "";
        renderSelected();
      });
      tabs.append(tab);
    }
    tab.replaceChildren(element("strong", "", names[index]),
      element("span", "tab-status " + file.status, STATUS[file.status]));
    tab.setAttribute("aria-pressed", String(view.selectedId === file.file_id));
  });
  if (refreshSelected && files.length) renderSelected();
}

function locationLabel(finding) {
  const lines = finding.line_start === finding.line_end ? "Строка " + finding.line_start
    : "Строки " + finding.line_start + "–" + finding.line_end;
  return finding.cell == null ? lines : "Ячейка " + finding.cell + " · " + lines.toLowerCase();
}

function findingCard(finding) {
  const card = element("article", "finding");
  const meta = element("div", "finding-meta");
  const location = locationLabel(finding);
  const lines = element("button", "finding-lines", location);
  lines.type = "button";
  lines.setAttribute("aria-label", "Перейти к исходнику · " + location);
  lines.addEventListener("click", () => {
    const preview = get("source-code");
    const offset = finding.cell == null ? 0 : state.cellOffsets.get(finding.cell);
    if (preview.hidden || offset === undefined) return;
    setPanel("source");
    const spacing = parseFloat(getComputedStyle(preview).lineHeight);
    const top = (offset + finding.line_start - 1) * spacing;
    const highlight = get("source-highlight");
    highlight.style.setProperty("--highlight-top", `${top}px`);
    highlight.style.height = `${(finding.line_end - finding.line_start + 1) * spacing}px`;
    highlight.hidden = false;
    const body = get("source-body");
    body.scrollTop = Math.max(0, top - spacing * 2);
    body.focus({ preventScroll: true });
    get("source-panel").scrollIntoView({ block: "nearest" });
  });
  const sources = { ruff: "Ruff" + (finding.rule ? " " + finding.rule : ""), qwen: "Qwen", demo: "Проверка Python" };
  const source = finding.source === "qwen" ? "Qwen · гипотеза" : sources[finding.source];
  meta.append(
    element("span", "severity " + finding.severity, SEVERITY[finding.severity]),
    element("span", "source", source), lines,
  );
  card.append(meta, element("h3", "", finding.observation));
  if (finding.evidence) card.append(element("code", "finding-evidence", finding.evidence));
  for (const [label, text] of [
    ["Риск", finding.risk], ["Сценарий", finding.scenario], ["Ожидалось", finding.expected],
    ["По оценке модели", finding.actual],
    [finding.source === "qwen" ? "Что проверить" : "Что изменить", finding.recommendation],
  ]) {
    if (!text) continue;
    const detail = element("p");
    detail.append(element("strong", "", label + " — "), document.createTextNode(text));
    card.append(detail);
  }
  return card;
}

function setPanel(view) {
  get("report-view").dataset.view = view;
  get("view-findings").setAttribute("aria-pressed", String(view === "findings"));
  get("view-source").setAttribute("aria-pressed", String(view === "source"));
}

function renderCoverage(result) {
  const coverage = get("coverage");
  coverage.replaceChildren();
  const ruff = { complete: `Весь код · ${result.total_lines} стр.`, partial: "Частичная проверка", unavailable: "Недоступен" };
  const qwen = { disabled: "Не подключена", failed: "Сбой модели", partial: "Частичная проверка", complete: "Весь код" };
  for (const [name, text] of [["Ruff", ruff[result.ruff_status]], ["Qwen", qwen[result.qwen_status]]]) {
    if (!text) continue;
    const label = element("div", "coverage-item");
    label.append(element("strong", "", name), element("span", "", text));
    if (name === "Qwen" && result.qwen_ranges?.length) {
      label.append(element("small", "", result.qwen_ranges.map(locationLabel).join(" · ")
        + ` · всего ${result.total_lines} стр.`));
    }
    coverage.append(label);
  }
  coverage.hidden = !coverage.childElementCount;
}

function renderFindings(result) {
  const source = get("filter-source").value;
  const severity = get("filter-severity").value;
  const visible = result.findings.filter((finding) => (!source || finding.source === source)
    && (!severity || finding.severity === severity));
  get("filters").hidden = !result.findings.length;
  get("findings-count").textContent = visible.length === result.findings.length
    ? STATUS[result.status] + " · " + visible.length : `${visible.length} из ${result.findings.length}`;
  const panel = get("findings");
  panel.replaceChildren();
  if (result.message) panel.append(element("p", "empty report-note", result.message));
  if (!visible.length && result.findings.length) {
    panel.append(element("p", "empty", "По этим фильтрам замечаний нет."));
  } else if (!visible.length && !result.message) {
    panel.append(element("p", "empty", "На проверенных строках замечаний нет."));
  }
  for (const finding of visible) panel.append(findingCard(finding));
  panel.scrollTop = 0;
}

function sourcePreview(filename, text) {
  // Смещения переводят номера строк в ячейке в позицию на экране.
  const numbers = [];
  const rows = [];
  const offsets = new Map();
  const addSource = (source) => {
    const lines = source.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n");
    lines.forEach((line, index) => {
      rows.push(line);
      numbers.push(index + 1);
    });
  };
  if (/\.ipynb$/i.test(filename)) {
    JSON.parse(text).cells.forEach((cell, index) => {
      if (cell.cell_type !== "code") return;
      const source = Array.isArray(cell.source) ? cell.source.join("") : cell.source;
      if (!source.trim()) return;
      rows.push("# Ячейка " + (index + 1));
      numbers.push("");
      offsets.set(index + 1, rows.length);
      addSource(source);
    });
  } else {
    addSource(text);
  }
  return { text: rows.join("\n"), numbers: numbers.join("\n"), offsets };
}

async function renderSelected() {
  const view = state.view;
  const result = view.report.files.find((file) => file.file_id === view.selectedId);
  const names = displayNames(view.report.files, (file) => file.filename);
  for (const tab of get("file-tabs").children) {
    tab.setAttribute("aria-pressed", String(tab.dataset.fileId === String(result.file_id)));
  }
  const position = view.report.files.indexOf(result);
  get("source-name").textContent = names[position];
  renderCoverage(result);
  renderFindings(result);

  const version = ++state.previewVersion;
  const empty = get("source-empty");
  const preview = get("source-code");
  state.cellOffsets.clear();
  preview.hidden = true;
  get("source-highlight").hidden = true;
  empty.hidden = false;
  if (result.status === "rejected") {
    empty.textContent = "Файл пропущен при загрузке.";
    return;
  }
  empty.textContent = "Открываем исходник…";
  try {
    const file = view.sources.get(result.file_id);
    const text = await file.text();
    // Чтение могло завершиться после переключения на другой файл.
    if (version !== state.previewVersion) return;
    const source = sourcePreview(result.filename, text);
    state.cellOffsets = source.offsets;
    get("line-numbers").textContent = source.numbers;
    get("code-text").textContent = source.text;
    preview.hidden = false;
    empty.hidden = true;
    get("source-body").scrollTop = 0;
  } catch {
    if (version === state.previewVersion) empty.textContent = "Не удалось открыть исходник.";
  }
}

function downloadReport() {
  // Преобразуем полученный DOCX из base64 в браузерную загрузку.
  const view = state.view;
  const bytes = Uint8Array.from(atob(view.report.docx_base64), (character) => character.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], {
    type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  }));
  const link = element("a");
  link.href = url;
  link.download = "python-review-" + new Date(view.date).toISOString().slice(0, 10) + ".docx";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

chooseButton.addEventListener("click", () => input.click());
clearButton.addEventListener("click", () => {
  if (state.pending) return;
  state.files.length = 0;
  alertUser();
  renderQueue();
  chooseButton.focus();
});
input.addEventListener("change", () => {
  addFiles([...input.files]);
  input.value = "";
});
dropArea.addEventListener("dragover", (event) => {
  event.preventDefault();
  if (!state.pending) dropArea.classList.add("drag-active");
});
dropArea.addEventListener("dragleave", (event) => {
  if (!dropArea.contains(event.relatedTarget)) dropArea.classList.remove("drag-active");
});
dropArea.addEventListener("drop", (event) => {
  event.preventDefault();
  dropArea.classList.remove("drag-active");
  addFiles([...event.dataTransfer.files]);
});
window.addEventListener("dragover", (event) => {
  if (Array.from(event.dataTransfer?.types || []).includes("Files")) event.preventDefault();
});
window.addEventListener("drop", (event) => {
  if (event.dataTransfer?.files.length) event.preventDefault();
});
reviewButton.addEventListener("click", submitReview);
get("download-report").addEventListener("click", downloadReport);
get("view-findings").addEventListener("click", () => setPanel("findings"));
get("view-source").addEventListener("click", () => setPanel("source"));
for (const id of ["filter-source", "filter-severity"]) {
  get(id).addEventListener("change", () => {
    const view = state.view;
    renderFindings(view.report.files.find((file) => file.file_id === view.selectedId));
  });
}
get("back-button").addEventListener("click", () => {
  state.previewVersion++;
  if (state.live) state.live.autoOpen = false;
  state.view = null;
  resultView.hidden = true;
  uploadView.hidden = false;
  get("upload-title").focus({ preventScroll: true });
  window.scrollTo(0, 0);
  updateNavigation();
});
liveButton.addEventListener("click", () => openReport(state.live));
get("clear-history").addEventListener("click", async () => {
  try {
    await reviewHistory.clear();
    await refreshHistory();
    historyNotice("История очищена.");
    (chooseButton.disabled ? get("upload-title") : chooseButton).focus();
  } catch {
    historyNotice("Не удалось очистить историю.");
  }
});
renderQueue();
refreshHistory().catch(() => historyNotice("История проверок недоступна в этом браузере."));
