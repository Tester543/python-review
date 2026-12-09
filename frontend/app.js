"use strict";

const MAX_FILES = 5;
const MAX_BYTES = 128 * 1024;
const STATUS = {
  reviewed: "Проверен",
  partial: "Частично проверен",
  rejected: "Пропущен",
  error: "Ошибка",
};
const SEVERITY = { high: "Высокая", medium: "Средняя", low: "Низкая" };
const state = { files: [], pending: false, report: null, selectedId: null, previewVersion: 0, cellOffsets: new Map() };
const fileProgress = new Map();
const example = [
  "import os",
  "",
  "def total_order(prices, history=[]):",
  "    try:",
  "        history.append(sum(prices))",
  "    except TypeError:",
  "        pass",
  "    return total",
  "",
].join("\n");

const get = (id) => document.getElementById(id);
const uploadView = get("upload-view");
const resultView = get("result-view");
const input = get("file-input");
const dropArea = get("drop-area");
const chooseButton = get("choose-files");
const clearButton = get("clear-files");
const sampleButton = get("sample-button");
const reviewButton = get("review-button");
const alertBox = get("upload-error");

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

function displayNames(items, getName) {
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
  if (!/\.(py|ipynb)$/i.test(file.name)) return "Будет пропущен · нужен файл .py или .ipynb";
  if (file.size > MAX_BYTES) return "Будет пропущен · больше 128 КиБ";
  if (file.size === 0) return "Будет пропущен · файл пуст";
  return "";
}

function renderQueue() {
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
  get("file-counter").textContent = state.files.length + " из " + MAX_FILES;
  clearButton.disabled = state.pending;
  reviewButton.disabled = state.pending || state.files.length === 0;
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
  sampleButton.disabled = pending;
  reviewButton.textContent = pending ? "Проверяем…" : "Проверить код";
  renderQueue();
}

function showProgress(event) {
  const phase = get("processing-phase");
  const detail = get("processing-detail");
  if (event.event === "word") {
    phase.textContent = "Формируем Word-отчёт";
    detail.textContent = "";
    return;
  }
  const finished = event.event === "file_done";
  const label = finished ? STATUS[event.status]
    : event.event === "retrying" ? "Повторная попытка" : "Проверяем";
  const warning = finished && event.status !== "reviewed";
  const reason = warning && event.message ? " · " + event.message : "";
  fileProgress.set(event.file_id, { label: label + reason, warning });
  phase.textContent = "Файл " + event.file_id + " из " + event.total + " · " + label;
  detail.textContent = event.filename;
  renderQueue();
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
  if (state.pending || state.files.length === 0) return;
  alertUser();
  fileProgress.clear();
  get("processing-phase").textContent = "Принимаем файлы";
  get("processing-detail").textContent = "";
  setPending(true);
  try {
    const form = new FormData();
    for (const file of state.files) form.append("files", file, file.name);
    const response = await fetch("/api/review?include_docx=true&stream=true", { method: "POST", body: form });
    const result = await readReview(response);
    if (!response.ok || !Array.isArray(result?.files)) {
      throw new Error(result?.error?.message || "Сервис проверки вернул ошибку. Попробуйте ещё раз.");
    }
    state.report = result;
    const first = result.files.find((file) => file.findings.length > 0)
      || result.files.find((file) => file.status !== "rejected") || result.files[0];
    state.selectedId = first.file_id;
    renderResult();
    uploadView.hidden = true;
    resultView.hidden = false;
    get("result-title").focus();
    window.scrollTo(0, 0);
  } catch (error) {
    alertUser(error instanceof TypeError || error instanceof SyntaxError
      ? "Связь с сервером прервалась. Файлы сохранены в списке. Нажмите «Проверить код» ещё раз."
      : error.message);
  } finally {
    fileProgress.clear();
    setPending(false);
  }
}

function renderResult() {
  const { files, elapsed_ms: elapsed } = state.report;
  get("download-report").disabled = !state.report.docx_base64;
  const wordError = get("word-error");
  wordError.textContent = state.report.docx_error || "";
  wordError.hidden = !state.report.docx_error;
  const count = files.reduce((total, file) => total + file.findings.length, 0);
  const skipped = files.filter((file) => file.status === "rejected").length;
  const seconds = (elapsed / 1000).toLocaleString("ru", { maximumFractionDigits: 1 });
  const summary = "Файлов: " + files.length + " · замечаний: " + count + " · " + seconds + " с";
  get("report-summary").textContent = skipped === files.length
    ? "Проверка не выполнена · пропущено файлов: " + skipped
    : summary + (skipped ? " · пропущено: " + skipped : "");
  const names = displayNames(files, (file) => file.filename);
  const tabs = get("file-tabs");
  tabs.replaceChildren();
  files.forEach((file, index) => {
    const tab = element("button", "file-tab", names[index] + " · " + STATUS[file.status]);
    tab.type = "button";
    tab.dataset.fileId = String(file.file_id);
    tab.addEventListener("click", () => {
      state.selectedId = file.file_id;
      renderSelected();
    });
    tabs.append(tab);
  });
  renderSelected();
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
    const spacing = parseFloat(getComputedStyle(preview).lineHeight);
    get("source-body").scrollTop = (offset + finding.line_start - 1) * spacing;
  });
  const sources = { ruff: "Ruff" + (finding.rule ? " " + finding.rule : ""), qwen: "Qwen", demo: "Проверка Python" };
  const source = sources[finding.source];
  meta.append(
    element("span", "severity " + finding.severity, SEVERITY[finding.severity]),
    element("span", "source", source), lines,
  );
  card.append(meta, element("h3", "", finding.observation));
  for (const [label, text] of [["Риск", finding.risk], ["Что изменить", finding.recommendation]]) {
    const detail = element("p");
    detail.append(element("strong", "", label + " — "), document.createTextNode(text));
    card.append(detail);
  }
  return card;
}

function sourcePreview(filename, text) {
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
  const result = state.report.files.find((file) => file.file_id === state.selectedId);
  const names = displayNames(state.report.files, (file) => file.filename);
  for (const tab of get("file-tabs").children) {
    tab.setAttribute("aria-pressed", String(tab.dataset.fileId === String(result.file_id)));
  }
  const position = state.report.files.indexOf(result);
  get("source-name").textContent = names[position];
  get("findings-count").textContent = result.status === "rejected"
    ? STATUS[result.status] : STATUS[result.status] + " · " + result.findings.length;
  const panel = get("findings");
  panel.replaceChildren();
  if (result.message) panel.append(element("p", "empty", result.message));
  for (const finding of result.findings) panel.append(findingCard(finding));
  panel.scrollTop = 0;

  const version = ++state.previewVersion;
  const empty = get("source-empty");
  const preview = get("source-code");
  state.cellOffsets.clear();
  preview.hidden = true;
  empty.hidden = false;
  if (result.status === "rejected") {
    empty.textContent = "Файл пропущен при загрузке.";
    return;
  }
  empty.textContent = "Открываем исходник…";
  try {
    const file = state.files[result.file_id - 1];
    const text = await file.text();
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
  const bytes = Uint8Array.from(atob(state.report.docx_base64), (character) => character.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], {
    type: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  }));
  const link = element("a");
  link.href = url;
  link.download = "python-review.docx";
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
sampleButton.addEventListener("click", () => addFiles([new File([example], "orders.py", { type: "text/x-python" })]));
reviewButton.addEventListener("click", submitReview);
get("download-report").addEventListener("click", downloadReport);
get("back-button").addEventListener("click", () => {
  state.previewVersion++;
  state.report = null;
  state.selectedId = null;
  resultView.hidden = true;
  uploadView.hidden = false;
  get("upload-title").focus({ preventScroll: true });
  window.scrollTo(0, 0);
});
renderQueue();
