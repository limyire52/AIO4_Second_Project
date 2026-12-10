"use strict";

const $ = (id) => document.getElementById(id);
const state = { selectedFiles: [], uploaded: [], request: null, sessionId: null, busy: false, preview: null, previewUrl: null, previewSeq: 0 };
const supported = new Set(["pdf", "png", "jpg", "jpeg", "docx"]);
const maxFileCount = 5;
const maxFileBytes = 20 * 1024 * 1024;
const progressStepIntervalMs = 2000;
const statusText = {
  completed: "분석이 완료됐습니다. 문서 수치와 적용 조건은 원본으로 확인해 주세요.",
  partial: "일부만 확인됐습니다. ‘추가 확인’ 탭을 살펴보세요.",
  needs_input: "분석에 필요한 입력이 더 있습니다.",
  out_of_scope: "현재 제공 범위에서 확인할 결과가 없습니다.",
  failed: "분석에 실패했습니다. 요청 또는 서버 상태를 확인해 주세요."
};
const fieldNames = {
  monthly_salary: "월급", hourly_wage: "시급", base_pay: "기본급", base_salary: "기본급",
  overtime_pay: "연장수당", night_pay: "야간수당", holiday_pay: "휴일수당",
  payment_period: "귀속기간", work_hours: "근무시간", contract_period: "계약기간",
  employee_name: "성명", employee_count: "사업장 인원", overtime_hours: "연장근로시간",
  weekly_scheduled_hours: "주 소정근로시간"
};
const assessmentText = {
  issue_suspected: "계산 결과에서 차이가 확인되어 추가 검토가 필요합니다.",
  no_issue_found: "검토한 항목의 범위에서 이상을 찾지 못했습니다.",
  needs_review: "판독 내용·적용 조건을 더 확인해야 합니다."
};
const calculationInputNames = {
  applicability_confirmed: "해당 법령의 적용 조건 확인",
  minimum_wage_rate_confirmed: "적용 연도의 최저임금 확인",
  included_wage_scope_confirmed: "최저임금에 포함되는 임금 항목 확인",
  minimum_wage_hours_confirmed: "최저임금 비교 대상 근로시간 확인",
  single_rate_period_confirmed: "비교 기간에 적용할 최저임금 확인",
  included_wage: "최저임금에 포함되는 임금액 확인",
  minimum_wage_basis_hours: "최저임금 비교 기준시간 확인",
  minimum_hourly_wage: "적용 최저시급 확인",
  ordinary_wage_confirmed: "통상임금에 포함되는 임금 항목 확인",
  base_salary_is_monthly_ordinary_wage: "기본급이 월 통상임금에 해당하는지 확인",
  article_56_applies: "연장근로 가산 규정의 적용 여부 확인",
  daytime_overtime_only: "근무시간에 야간·휴일근로가 포함되는지 확인",
  base_salary: "확인된 월 기본급 입력",
  ordinary_monthly_basis_hours: "월 통상임금 산정 기준시간 확인",
  ordinary_hourly_wage: "확인된 통상시급 입력",
  overtime_hours: "휴게시간을 제외한 연장근로시간 확인",
  unused_leave_payable_confirmed: "미사용 연차수당 지급 대상 여부 확인",
  daily_wage_basis_confirmed: "연차수당의 1일 임금 기준 확인",
  unused_days: "지급 대상 미사용 연차일수 확인",
  daily_leave_wage: "연차 1일의 지급 기준 임금 확인",
  weekly_holiday_eligible: "주휴수당 적용 요건 확인",
  weekly_holiday_not_already_included: "주휴수당이 기존 임금에 포함됐는지 확인",
  standard_40h_5day_basis_confirmed: "주 40시간·5일 기준 적용 여부 확인",
  weekly_scheduled_hours: "주별 소정근로시간 확인",
  actual_paid_same_scope_confirmed: "기지급액과 계산액의 대상 기간·범위 확인",
  minimum_wage_reduction_confirmed: "최저임금 감액 적용 여부 확인"
};
function displayMissingInputs(values, reviewId) {
  const visible = [];
  let hasCalculationInputs = false;
  for (const value of values) {
    if (typeof value !== "string" || !value.trim()) continue;
    if (Object.hasOwn(calculationInputNames, value)) {
      if (reviewId) visible.push(calculationInputNames[value]);
      else hasCalculationInputs = true;
    } else if (/^[a-z][a-z0-9_. /:-]*$/.test(value) || /(?:confirmed_fact_fields|law_result\.sources)/.test(value)) {
      if (reviewId) visible.push("계산 입력 또는 근거 확인이 필요합니다.");
      else hasCalculationInputs = true;
    } else if (/^(?:overtime|minwage|annual|injury) 계산/.test(value)) {
      visible.push("수당 계산 결과를 확인할 수 없습니다.");
    } else {
      visible.push(value);
    }
  }
  if (hasCalculationInputs) visible.push("계산은 문서 수치와 법령 적용 조건을 검토·승인한 뒤 제공됩니다.");
  return [...new Set(visible)];
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}
function clear(node) { node.replaceChildren(); }
function text(id, value) { $(id).textContent = value == null ? "" : String(value); }
function appendMessage(container, message) {
  container.append(element("p", "quiet", message));
}
function formatNumber(value) {
  return typeof value === "number" ? new Intl.NumberFormat("ko-KR").format(value) + "원" : String(value ?? "");
}
function safeUrl(value) {
  try {
    const url = new URL(String(value));
    return url.protocol === "https:" ? url.href : null;
  } catch { return null; }
}
function externalLink(label, urlValue) {
  const href = safeUrl(urlValue);
  if (!href) return element("span", "", label);
  const link = element("a", "", label);
  link.href = href;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}
function errorMessage(error) {
  if (error instanceof Error) return error.message;
  return "요청을 처리하지 못했습니다.";
}
async function api(path, options = {}) {
  let response;
  try { response = await fetch(path, options); }
  catch { throw new Error("서버에 연결할 수 없습니다. 실행 상태를 확인해 주세요."); }
  let body;
  try { body = await response.json(); }
  catch { throw new Error("서버 오류가 발생했습니다 (HTTP " + response.status + "). 잠시 후 다시 시도해 주세요."); }
  if (!response.ok) {
    const detail = body.detail;
    const message = typeof detail === "string" ? detail : JSON.stringify(detail || body);
    throw new Error(message || "요청에 실패했습니다.");
  }
  return body;
}
function setBusy(value) {
  state.busy = value;
  $("analyze-button").disabled = value;
  $("files").disabled = value;
  $("question").readOnly = value;
  $("followup-submit").disabled = value;
  $("followup-answer").readOnly = value;
}
function defaultDate() {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit"
  }).formatToParts(new Date());
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return values.year + "-" + values.month + "-" + values.day;
}
function validateFile(file) {
  const extension = file.name.split(".").pop().toLowerCase();
  if (!supported.has(extension)) throw new Error("PDF·이미지·DOCX·XLSX·HWPX·HWP를 첨부하세요. XLS는 XLSX로 저장해 주세요.");
  if (file.size === 0) throw new Error("빈 파일은 업로드할 수 없습니다.");
  if (file.size > maxFileBytes) throw new Error("파일은 각각 20MB 이하여야 합니다.");
}
function renderSelectedFiles() {
  const list = $("selected-files");
  clear(list);
  state.selectedFiles.forEach((file, index) => {
    const chip = element("span", "file-chip");
    chip.append(element("span", "file-badge", file.name.split(".").pop().toUpperCase()));
    chip.append(element("strong", "", file.name));
    const remove = element("button", "", "×");
    remove.type = "button";
    remove.setAttribute("aria-label", file.name + " 제거");
    remove.disabled = state.busy;
    remove.addEventListener("click", () => {
      state.selectedFiles.splice(index, 1);
      renderSelectedFiles();
    });
    chip.append(remove);
    list.append(chip);
  });
}
function addFiles(files) {
  const errors = $("file-errors");
  clear(errors);
  for (const file of files) {
    try {
      validateFile(file);
      if (state.selectedFiles.length >= maxFileCount) {
        throw new Error("최대 " + maxFileCount + "개까지 첨부할 수 있습니다.");
      }
      state.selectedFiles.push(file);
      if (file.name.toLowerCase().endsWith('.xlsx')) $("roster-options").open = true;
    } catch (error) {
      errors.append(element("li", "", file.name + " — " + errorMessage(error)));
    }
  }
  renderSelectedFiles();
  $("files").value = "";
}
function selectedCategories() {
  return Array.from(document.querySelectorAll('input[name="category"]:checked')).map((node) => node.value);
}
function showProgress() {
  const progress = $("progress");
  progress.hidden = false;
  $("progress-animation").hidden = false;
  $("progress-message").hidden = false;
  $("progress-confirm").hidden = true;
  $("results").hidden = true;
  text("progress-title", "AI가 문서를 살펴보고 있습니다");
  text("results-link-message", "");
  const files = $("progress-files");
  const firstFile = state.selectedFiles[0];
  text("progress-icon", firstFile ? firstFile.name.split(".").pop().toUpperCase() : "문서");
  clear(files);
  state.selectedFiles.forEach((file) => files.append(element("div", "result-file", file.name)));
  if (!state.selectedFiles.length) appendMessage(files, "첨부 문서 없음 · 질문으로 분석합니다.");
  const steps = $("progress-steps");
  clear(steps);
  const uploadStep = firstFile ? element("li", "active", "파일 업로드·판독") : null;
  if (uploadStep) steps.append(uploadStep);
  text("progress-message", firstFile
    ? firstFile.name + " 업로드·판독 응답을 기다리는 중입니다."
    : "분석 단계를 확인하고 있습니다.");
  progress.scrollIntoView({ block: "start" });
  return uploadStep;
}
async function uploadFile(file) {
  const form = new FormData();
  form.append("file", file, file.name);
  const result = await api("/v1/files", { method: "POST", body: form });
  if (result.status !== "success" || !result.file_id || !result.access_token || !result.masked) {
    throw new Error(result.error || file.name + " 파일 처리에 실패했습니다.");
  }
  return result;
}
function makeRequest() {
  const question = $("question").value.trim();
  if (!question) throw new Error("질문을 입력해 주세요.");
  const referenceDate = $("reference-date").value;
  if (!referenceDate) throw new Error("법령 기준일을 선택해 주세요.");
  const payroll = state.selectedFiles.some((file) => file.name.toLowerCase().endsWith('.xlsx')) ? rosterSettings() : null;
  return {
    question, categories: selectedCategories(),
    additional_note: $("additional-note").value.trim() || null,
    file_ids: state.uploaded.map((item) => item.file_id),
    file_access_tokens: Object.fromEntries(state.uploaded.map((item) => [item.file_id, item.access_token])),
    confirmed_inputs: {}, reference_date: referenceDate, review_id: null, payroll
  };
}
function rosterSettings() {
  const weekly = {};
  for (const line of $("roster-weekly").value.split(/[\n,]+/).map((v) => v.trim()).filter(Boolean)) {
    const match = /^(\d{4}-\d{2}-\d{2})\s*=\s*(\d+(?:\.\d+)?)$/.exec(line);
    if (!match || Object.hasOwn(weekly, match[1])) throw new Error("주휴 시간은 중복 없이 YYYY-MM-DD=시간 형식으로 입력하세요.");
    weekly[match[1]] = match[2];
  }
  return { worker_name: $("worker-name").value.trim(), hourly_wage: $("roster-wage").value.trim(),
    record_type: $("roster-type").value, inputs_confirmed: $("roster-confirm").checked,
    premium_applies: $("roster-premium").value === "" ? null : $("roster-premium").value === "yes",
    holiday_dates: $("roster-holidays").value.split(/[\s,]+/).filter(Boolean),
    holidays_confirmed: $("roster-holiday-confirm").checked, overnight_confirmed: $("roster-overnight").checked,
    weekly_paid_hours: weekly, other_paid_hours: $("roster-paid").value.trim() || "0",
    paid_hours_confirmed: $("roster-paid-confirm").checked };
}
async function cleanupUploads() {
  const uploads = state.uploaded.splice(0);
  await Promise.allSettled(uploads.map((item) => api("/v1/files/" + encodeURIComponent(item.file_id), {
    method: "DELETE", headers: { "X-M1-File-Token": item.access_token }
  })));
}
// Streaming reference (no copied code): https://github.com/encode/starlette (BSD-3-Clause).
// Show only server-approved progress labels; never show model reasoning or document contents.
async function renderProgressEvent(event, lastStepShownAt) {
  if (!["running", "completed", "failed"].includes(event.status)) return lastStepShownAt;
  if (typeof event.message !== "string" || !event.message) return lastStepShownAt;
  const list = $("progress-steps");
  const current = list.firstElementChild;
  const updatesCurrent = current && event.status !== "running" && current.dataset.stage === event.stage &&
    current.classList.contains("active");
  if (!updatesCurrent) {
    if (lastStepShownAt !== null) {
      const remaining = Math.ceil(progressStepIntervalMs - (performance.now() - lastStepShownAt));
      if (remaining > 0) await new Promise((resolve) => setTimeout(resolve, remaining));
    }
  }
  const item = updatesCurrent ? current : element("li", "", "");
  item.className = event.status === "running" ? "active" : event.status === "completed" ? "done" : "error";
  item.textContent = event.message;
  if (!updatesCurrent) {
    item.dataset.stage = event.stage || "step";
    list.replaceChildren(item);
    lastStepShownAt = performance.now();
  }
  $("progress-message").hidden = true;
  return lastStepShownAt;
}
async function streamAnalysis(request, lastStepShownAt) {
  const response = await fetch("/v1/analyze/stream", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request), cache: "no-store"
  });
  if (!response.ok) {
    let detail;
    try { detail = (await response.json()).detail; } catch {}
    throw new Error(typeof detail === "string" ? detail : "분석 요청에 실패했습니다 (HTTP " + response.status + ").");
  }
  if (!response.body) throw new Error("진행 응답을 읽을 수 없습니다.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let pending = "", result = null;
  async function consume(line) {
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (event.type === "progress") lastStepShownAt = await renderProgressEvent(event, lastStepShownAt);
    else if (event.type === "result") result = event.data;
    else if (event.type === "error") throw new Error(event.message || "분석에 실패했습니다.");
  }
  try {
    while (true) {
      const { value, done } = await reader.read();
      pending += decoder.decode(value || new Uint8Array(), { stream: !done });
      if (pending.length > 4_000_000) throw new Error("분석 응답이 너무 큽니다.");
      let newline;
      while ((newline = pending.indexOf("\n")) >= 0) {
        await consume(pending.slice(0, newline));
        pending = pending.slice(newline + 1);
      }
      if (done) break;
    }
    await consume(pending);
  } finally {
    reader.releaseLock();
  }
  if (!result) throw new Error("최종 분석 결과를 받지 못했습니다.");
  return result;
}
async function analyze(event) {
  event.preventDefault();
  if (state.busy) return;
  setBusy(true);
  await cleanupUploads();
  try {
    makeRequest();
    const uploadStep = showProgress();
    const lastStepShownAt = uploadStep ? performance.now() : null;
    for (const file of state.selectedFiles) {
      text("progress-message", file.name + " 업로드·판독 응답을 기다리는 중입니다.");
      state.uploaded.push(await uploadFile(file));
    }
    if (uploadStep) uploadStep.className = "done";
    text("progress-message", "분석 단계를 확인하고 있습니다.");
    state.request = makeRequest();
    state.sessionId = null;
    clear($("followup-history"));
    const result = await streamAnalysis(state.request, lastStepShownAt);
    renderResult(result);
  } catch (error) {
    const message = errorMessage(error);
    await cleanupUploads();
    state.request = null;
    renderFailure(message);
  } finally {
    setBusy(false);
    renderSelectedFiles();
  }
}
function renderFailure(message) {
  $("roster-result").hidden = true;
  clear($("roster-result"));
  clearPreview();
  $("progress").hidden = true;
  $("results").hidden = false;
  const banner = $("result-state");
  banner.dataset.state = "failed";
  banner.textContent = message;
  text("result-question", $("question").value.trim());
  ["result-files", "summary-list", "calculation-list", "evidence-list", "law-ref-list", "document-list"].forEach((id) => clear($(id)));
  renderMissingInputs([]);
  $("calculation-panel").hidden = true;
  $("document-details").hidden = true;
  $("results").scrollIntoView({ behavior: "smooth" });
}
function uniqueDocuments(result) {
  const seen = new Set();
  return (Array.isArray(result.documents) ? result.documents : []).filter((doc) => {
    if (!doc || !doc.file_id || seen.has(doc.file_id)) return false;
    seen.add(doc.file_id);
    return true;
  });
}
// Preview design references (no source copied): https://github.com/pypdfium2-team/pypdfium2
// and https://github.com/RapidAI/RapidOCR. Coordinates are returned only for exact OCR matches.
function previewButton(fileId, page, rawText) {
  const button = element("button", "evidence-open", "원문에서 보기");
  button.type = "button";
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    openPreview(fileId, Number(page) || 1, rawText || "");
  });
  return button;
}
function clearPreview() {
  state.previewSeq += 1;
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = null;
  state.preview = null;
  if ($("preview-panel").open) $("preview-panel").close();
  document.body.classList.remove("preview-open");
  $("preview-stage").hidden = true;
  $("preview-image").removeAttribute("src");
  clear($("preview-marks"));
}
function firstDocumentEvidence(result) {
  for (const issue of result.matched_issues || []) {
    for (const fact of issue.document_evidence || []) {
      if (fact.file_id && fact.page && fact.raw_text) return fact;
    }
  }
  for (const doc of result.documents || []) {
    for (const fact of doc.facts || []) {
      if (doc.file_id && fact.page && fact.raw_text) return { ...fact, file_id: doc.file_id };
    }
  }
  return null;
}
async function openPreview(fileId, page, rawText = "") {
  const file = state.uploaded.find((item) => item.file_id === fileId);
  if (!file) return;
  const sequence = ++state.previewSeq;
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = null;
  state.preview = { fileId, page, pages: file.pages || 1 };
  // M4: 원문 이미지는 결과 화면을 밀어내지 않고 모달 위에서 확인한다.
  if (!$("preview-panel").open) $("preview-panel").showModal();
  document.body.classList.add("preview-open");
  $("preview-stage").hidden = true;
  clear($("preview-marks"));
  const docx = /\.(docx|xlsx|hwpx|hwp)$/i.test(file.filename);
  text("preview-title", file.filename + (docx ? " · 추출 내용 이미지" : " · 원본 이미지"));
  text("preview-page", (docx ? "블록 " : "") + page + " / " + (file.pages || 1) + (docx ? "" : "쪽"));
  $("preview-prev").disabled = page <= 1;
  $("preview-next").disabled = page >= (file.pages || 1);
  text("preview-status", "원문 이미지를 불러오는 중입니다.");
  $("preview-viewport").scrollTop = 0;
  try {
    const url = "/v1/files/" + encodeURIComponent(fileId) + "/pages/" + page;
    const response = await fetch(url, { headers: { "X-M1-File-Token": file.access_token }, cache: "no-store" });
    if (!response.ok) throw new Error("원문 이미지를 불러오지 못했습니다.");
    const blob = await response.blob();
    if (sequence !== state.previewSeq) return;
    const objectUrl = URL.createObjectURL(blob);
    state.previewUrl = objectUrl;
    $("preview-image").src = objectUrl;
    $("preview-stage").hidden = false;
    text("preview-status", rawText ? "근거 위치를 확인하는 중입니다."
      : (docx ? "문서 추출 내용을 이미지로 표시했습니다. 원본 서식과 다를 수 있습니다." : "원본 쪽을 표시했습니다."));
    if (!rawText) return;
    const location = await fetch("/v1/files/" + encodeURIComponent(fileId) + "/locations/" + page, {
      method: "POST", headers: { "X-M1-File-Token": file.access_token, "Content-Type": "application/json" },
      body: JSON.stringify({ text: rawText }), cache: "no-store"
    });
    if (!location.ok) throw new Error("근거 위치를 확인하지 못했습니다.");
    const data = await location.json();
    if (sequence !== state.previewSeq) return;
    for (const box of data.boxes || []) {
      if (![box.x, box.y, box.width, box.height].every((value) => Number.isFinite(value) && value >= 0 && value <= 1)) continue;
      const mark = element("div", "preview-mark");
      mark.style.left = box.x * 100 + "%";
      mark.style.top = box.y * 100 + "%";
      mark.style.width = box.width * 100 + "%";
      mark.style.height = box.height * 100 + "%";
      $("preview-marks").append(mark);
    }
    if (data.matched && data.boxes?.length) {
      const box = data.boxes[0];
      const viewport = $("preview-viewport");
      const stage = $("preview-stage");
      await $("preview-image").decode().catch(() => {});
      if (sequence === state.previewSeq) viewport.scrollTop = Math.max(0,
        (box.y + box.height / 2) * stage.clientHeight - viewport.clientHeight / 2);
    }
    text("preview-status", data.matched ? (docx
      ? "근거가 있는 문서 추출 블록을 표시했습니다. 원본 서식과 대조해 주세요."
      : "일치하는 원문 위치를 표시했습니다. OCR 결과를 원본과 대조해 주세요.")
      : "정확히 일치하는 위치를 찾지 못해 해당 부분의 이미지만 표시했습니다.");
  } catch (error) {
    if (sequence === state.previewSeq) text("preview-status", errorMessage(error));
  }
}
function renderMissingInputs(values) {
  const items = displayMissingInputs(Array.isArray(values) ? values : [], state.request?.review_id);
  $("missing-list").replaceChildren(...items.map((item) => element("li", "", item)));
  $("missing-panel").hidden = items.length === 0;
  $("missing-content").hidden = items.length === 0;
  $("missing-empty").hidden = items.length > 0;
}
function renderResult(result) {
  // M1 스트리밍 응답의 세션 ID로 같은 질문과 문서를 다시 분석한다.
  state.sessionId = result.session_id || state.sessionId;
  $("progress-animation").hidden = true;
  $("progress-message").hidden = true;
  text("progress-title", "AI 문서 분석 진행 내역");
  if (result.status === "completed" || result.status === "partial") {
    $("progress-steps").replaceChildren(element("li", "analysis-complete", "문서 분석이 완료되었습니다."));
    $("progress-confirm").hidden = false;
  }
  $("results").hidden = false;
  const banner = $("result-state");
  banner.dataset.state = result.status || "partial";
  banner.textContent = (assessmentText[result.overall_assessment] || "") + " " +
    (statusText[result.status] || "분석 응답을 확인해 주세요.");
  text("result-question", result.payroll ? "이름은 서버 내부에서 선택에만 사용했습니다." : state.request?.question || $("question").value.trim());
  const resultFiles = $("result-files");
  clear(resultFiles);
  state.uploaded.forEach((file) => {
    const row = element("div", "result-file");
    row.append(element("strong", "", file.filename));
    row.append(element("small", "", "자동 가림 적용 · 원본 확인 필요 · " + (file.pages || "?") + "쪽"));
    const open = element("button", "evidence-open", "원문 보기");
    open.type = "button";
    open.addEventListener("click", () => openPreview(file.file_id, 1, ""));
    row.append(open);
    resultFiles.append(row);
  });
  if (!state.uploaded.length) appendMessage(resultFiles, "첨부 문서 없음");

  renderMissingInputs(result.missing_inputs);
  $("followup-form").hidden = !(state.sessionId && Array.isArray(result.missing_inputs) && result.missing_inputs.length);
  text("followup-error", "");
  renderIssueWorkspace(result);
  renderDocuments(uniqueDocuments(result));
  clearPreview();
}

// M4: 각 결과는 M1의 issue_id 하나에 속한 법령·문서 근거만 펼친다.
function renderIssueWorkspace(result) {
  const issues = Array.isArray(result.matched_issues) ? result.matched_issues : [];
  const summaries = $("summary-list"), laws = $("law-ref-list"), evidence = $("evidence-list");
  clear(summaries); clear(laws); clear(evidence);
  $("calculation-panel").hidden = true;
  $("law-panel-hint").hidden = false;
  $("evidence-panel-hint").hidden = false;
  if (!issues.length) {
    appendMessage(summaries, result.answer || "확인된 분석 항목이 없습니다.");
    return;
  }
  function showIssue(issue, panel) {
    clear(laws); clear(evidence);
    clearPreview();
    $("law-panel-hint").hidden = panel === "law";
    $("evidence-panel-hint").hidden = panel === "evidence";
    document.querySelectorAll(".analysis-item").forEach((card) => {
      card.classList.toggle("is-active", card.dataset.issue === String(issue.issue_id));
    });
    if (panel === "law") {
      const refs = (issue.law_refs || []).filter((ref) => ref.verified === "verified" || ref.verified == null);
      if (!refs.length) appendMessage(laws, "이 항목에서 확인된 조문이 없습니다.");
      refs.forEach((ref) => {
        const card = element("article", "source-compact");
        card.append(element("strong", "", (ref.law || "법령") + " " + (ref.article || "")));
        if (ref.effective_date) card.append(element("small", "match-note", "시행일 " + ref.effective_date));
        card.append(externalLink("원문 보기 ↗", ref.url));
        laws.append(card);
      });
    } else {
      const facts = Array.isArray(issue.document_evidence) ? issue.document_evidence : [];
      const checks = Array.isArray(issue.document_checks) ? issue.document_checks : [];
      const narratives = Array.isArray(issue.narrative_evidence) ? issue.narrative_evidence : [];
      facts.forEach((fact) => {
        const card = element("article", "source-compact");
        const file = state.uploaded.find((item) => item.file_id === fact.file_id);
        const block = file?.filename?.toLowerCase().endsWith(".docx");
        card.append(element("strong", "", fieldNames[fact.field] || fact.field || "문서 항목"));
        card.append(element("p", "source-excerpt", fact.raw_text || ""));
        card.append(element("small", "match-note", (file?.filename || "첨부 문서") + " · " +
          (fact.page || "?") + (block ? "블록" : "쪽") + (fact.needs_review ? " · 원본 대조 필요" : "")));
        if (fact.file_id && fact.page) card.append(previewButton(fact.file_id, fact.page, fact.raw_text));
        evidence.append(card);
      });
      checks.forEach((check) => {
        const card = element("article", "source-compact");
        card.append(element("strong", "", check.label || check.field || "기재 항목"));
        card.append(element("p", "source-excerpt", check.message || "기재 상태를 확인해 주세요."));
        (check.evidence || []).filter((entry) => check.file_id && entry.page && entry.raw_text).slice(0, 1).forEach((entry) => {
          card.append(previewButton(check.file_id, entry.page, entry.raw_text));
        });
        evidence.append(card);
      });
      narratives.forEach((fact) => {
        const card = element("article", "source-compact");
        card.append(element("strong", "", "사용자 설명 · " + (fieldNames[fact.field] || fact.field || "사실")));
        card.append(element("p", "source-excerpt", fact.raw_text || ""));
        evidence.append(card);
      });
      (issue.calculations || []).forEach((calc) => {
        const detail = element("details", "source-compact calc-detail");
        detail.append(element("summary", "", "계산식·가정 보기"));
        if (calc.expected_amount != null) detail.append(element("p", "", "확인된 계산액: " + formatNumber(calc.expected_amount)));
        if (calc.actual_amount != null) detail.append(element("p", "", "같은 범위의 지급액: " + formatNumber(calc.actual_amount)));
        if (calc.formula) detail.append(element("p", "", "산식: " + calc.formula));
        (calc.assumptions || []).forEach((value) => detail.append(element("small", "match-note", "가정: " + value)));
        evidence.append(detail);
      });
      if (!evidence.childElementCount) appendMessage(evidence, "이 항목에 연결된 문서 근거가 없습니다.");
    }
  }
  issues.forEach((issue, index) => {
    const status = issue.assessment?.status || "needs_review";
    const known = ["issue_suspected", "needs_review", "no_issue_found"].includes(status) ? status : "needs_review";
    // M4: 판정 색상과 별도로 쟁점 유형을 구분한다. 파란 카드도 '확인 필요' 배지는 그대로 유지한다.
    const articles = new Set((issue.law_refs || []).map((ref) => String(ref.article || "").split(" ")[0]));
    const title = String(issue.title || "");
    const kind = /근로조건|근로계약/.test(title) ? "contract" : /근로시간/.test(title) ? "hours" :
      articles.has("제50조") ? "hours" : articles.has("제17조") ? "contract" : "";
    const card = element("article", "analysis-item assessment-" + known + (kind ? " topic-" + kind : ""));
    card.dataset.issue = String(issue.issue_id);
    if (kind) card.append(element("span", "analysis-kind", kind === "contract" ? "계약서 기재 점검" : "근로시간 검토"));
    card.append(element("h4", "", (index + 1) + ". " + (issue.title || "확인 사항")));
    if (issue.assessment?.label) card.append(element("span", "assessment-label", issue.assessment.label));
    card.append(element("p", "", issue.assessment?.reason || "판단에 필요한 조건을 확인해 주세요."));
    const actions = element("div", "analysis-actions");
    for (const [label, panel] of [["관련법령 보기", "law"], ["근거 보기", "evidence"]]) {
      const button = element("button", "text-button", label);
      button.type = "button";
      button.addEventListener("click", () => showIssue(issue, panel));
      actions.append(button);
    }
    card.append(actions);
    summaries.append(card);
  });
}
function renderRoster(payroll) {
  const panel = $("roster-result");
  clear(panel);
  panel.hidden = !payroll;
  if (!payroll) return;
  panel.append(element("h3", "", "선택한 근무자 · " + (payroll.worker_id || "선택 필요")));
  panel.append(element("p", "", "외부 LLM 전송 없음 · " + (payroll.record_type === "actual" ? "실제 기록 기준 조건부 예상액" : "예정 근무표 기준 예상액")));
  if (payroll.expected_amount != null) panel.append(element("h4", "", "세전 예상 합계: " + formatNumber(payroll.expected_amount)));
  const labels = { base: "순근무시간 기본분", overtime: "연장 가산분", night: "야간 가산분", holiday: "휴일 가산분", weekly_paid: "확인한 주휴분", other_paid: "확인한 기타 유급휴일분" };
  for (const [key, value] of Object.entries(payroll.components || {})) panel.append(element("p", "", (labels[key] || key) + ": " + value + "원"));
  if (payroll.minutes) panel.append(element("p", "", "순근무 " + payroll.minutes.work + "분 · 연장 " + payroll.minutes.overtime + "분 · 야간 " + payroll.minutes.night + "분"));
  const table = element("table", "");
  const header = element("tr", "");
  ["날짜", "출근", "퇴근", "순근무(분)", "야간(분)", "휴일"].forEach((v) => header.append(element("th", "", v)));
  table.append(header);
  for (const record of payroll.records || []) {
    const row = element("tr", "");
    [record.date, record.off ? "휴무" : record.check_in, record.off ? "—" : (record.check_out_day_offset ? "익일 " : "") + record.check_out,
      record.work_minutes, record.night_minutes, record.holiday ? "확인된 휴일" : ""].forEach((v) => row.append(element("td", "", v)));
    table.append(row);
  }
  const tableWrap = element("div", "roster-table-wrap");
  tableWrap.append(table);
  panel.append(tableWrap);
  (payroll.assumptions || []).forEach((v) => panel.append(element("p", "quiet", v)));
}
function renderCalculations(calculations) {
  const list = $("calculation-list");
  clear(list);
  const values = Array.isArray(calculations) ? calculations : [];
  $("calculation-panel").hidden = values.length === 0;
  values.forEach((calc) => {
    const card = element("article", "item-card");
    card.append(element("h4", "", calc.badge || calc.calc_type || "계산 결과"));
    if (calc.expected_amount != null) card.append(element("p", "", "계산 금액: " + formatNumber(calc.expected_amount)));
    if (calc.formula) card.append(element("p", "", "산식: " + calc.formula));
    (calc.assumptions || []).forEach((assumption) => card.append(element("small", "", "가정: " + assumption)));
    list.append(card);
  });
}
function renderSources(items) {
  const evidence = $("evidence-list");
  const laws = $("law-ref-list");
  clear(evidence); clear(laws);
  const seenEvidence = new Set(), seenLaws = new Set();
  items.forEach((item) => {
    (item.source_highlights || []).forEach((source) => {
      const key = [source.file_id, source.page, source.raw_text].join("|");
      if (seenEvidence.has(key)) return;
      seenEvidence.add(key);
      const card = element("article", "item-card");
      card.append(element("h4", "", source.badge || "문서·질문 근거"));
      card.append(element("p", "", source.raw_text || ""));
      if (source.page != null) card.append(element("small", "", source.page + "쪽 · " + (source.location_basis || "문서")));
      if (source.file_id) card.append(previewButton(source.file_id, source.page, source.raw_text));
      evidence.append(card);
    });
    (item.law_refs || []).forEach((ref) => {
      if (ref.verified !== "verified") return;
      const key = [ref.law, ref.article, ref.url].join("|");
      if (seenLaws.has(key)) return;
      seenLaws.add(key);
      const card = element("article", "item-card");
      card.append(element("h4", "", (ref.law || "법령") + " " + (ref.article || "")));
      card.append(externalLink("원문보기 ↗", ref.url));
      laws.append(card);
    });
  });
  if (!seenEvidence.size) appendMessage(evidence, "표시할 문서·질문 근거가 없습니다.");
  if (!seenLaws.size) appendMessage(laws, "확인된 법령 출처가 없습니다.");
}
function issueCard(issueId, className = "") {
  const card = element("article", "item-card sync-card " + className);
  card.dataset.issue = String(issueId);
  card.tabIndex = 0;
  card.addEventListener("click", () => activateIssue(issueId));
  card.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault(); activateIssue(issueId);
    }
  });
  return card;
}
function activateIssue(issueId) {
  document.querySelectorAll("#results [data-issue]").forEach((node) => {
    node.classList.toggle("is-active", node.dataset.issue === String(issueId));
  });
}
function renderQuestionMarks(sourceText, issues) {
  const container = $("result-question");
  clear(container);
  const candidates = issues.flatMap((issue) => (issue.question_spans || []).map((span) => ({ ...span, issueId: issue.issue_id })));
  candidates.sort((a, b) => a.start - b.start || b.end - a.end);
  let cursor = 0;
  for (const span of candidates) {
    if (!Number.isInteger(span.start) || !Number.isInteger(span.end) || span.start < cursor ||
        span.end > sourceText.length || sourceText.slice(span.start, span.end) !== span.text) continue;
    container.append(document.createTextNode(sourceText.slice(cursor, span.start)));
    const mark = element("mark", "question-mark", span.text);
    mark.dataset.issue = String(span.issueId);
    mark.tabIndex = 0;
    mark.addEventListener("click", () => activateIssue(span.issueId));
    mark.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); activateIssue(span.issueId); }
    });
    container.append(mark);
    cursor = span.end;
  }
  container.append(document.createTextNode(sourceText.slice(cursor)));
}
function renderMatched(result) {
  const issues = Array.isArray(result.matched_issues) ? result.matched_issues : [];
  if (!issues.length) return;
  const laws = $("law-ref-list"), summaries = $("summary-list"), evidence = $("evidence-list");
  clear(laws); clear(summaries); clear(evidence);
  $("calculation-panel").hidden = true;
  renderQuestionMarks(result.highlight_text || state.request?.question || "", issues);
  issues.forEach((issue, index) => {
    const badge = String(index + 1) + ". ";
    const lawCard = issueCard(issue.issue_id);
    lawCard.append(element("h4", "", badge + (issue.title || "확인 사항")));
    const refs = Array.isArray(issue.law_refs) ? issue.law_refs : [];
    refs.forEach((ref) => {
      if (ref.verified && ref.verified !== "verified") return;
      const row = element("div", "law-line");
      row.append(element("strong", "", (ref.law || "법령") + " " + (ref.article || "")));
      row.append(document.createTextNode(" "));
      row.append(externalLink("원문보기 ↗", ref.url));
      lawCard.append(row);
    });
    if (!refs.length) lawCard.append(element("small", "match-note", "확인된 조문이 없습니다."));
    laws.append(lawCard);

    const severity = ["danger", "warning", "ok"].includes(issue.severity) ? issue.severity : "warning";
    const summary = issueCard(issue.issue_id, "severity-" + severity);
    const assessment = issue.assessment || {};
    const status = ["issue_suspected", "no_issue_found", "needs_review"].includes(assessment.status)
      ? assessment.status : "needs_review";
    summary.classList.add("assessment-" + status);
    summary.append(element("h4", "", badge + (assessment.label || "확인 필요")));
    summary.append(element("small", "match-note", issue.title || "확인 사항"));
    summary.append(element("p", "", assessment.reason || "근거와 조건을 확인해 주세요."));
    const calculations = Array.isArray(issue.calculations) ? issue.calculations : [];
    calculations.forEach((calc) => {
      const summaryLine = calc.actual_amount == null
        ? "조건부 계산액 " + formatNumber(calc.expected_amount)
        : "계산액 " + formatNumber(calc.expected_amount) + " · 지급액 " + formatNumber(calc.actual_amount);
      summary.append(element("p", "calc-summary", summaryLine));
      const detail = element("details", "calc-detail");
      detail.addEventListener("click", (event) => event.stopPropagation());
      detail.append(element("summary", "", "산식·가정 보기"));
      if (calc.formula) detail.append(element("p", "", "산식: " + calc.formula));
      (calc.assumptions || []).forEach((value) => detail.append(element("small", "match-note", "가정: " + value)));
      summary.append(detail);
    });
    if (issue.description && issue.description !== assessment.reason) {
      const detail = element("details", "calc-detail");
      detail.addEventListener("click", (event) => event.stopPropagation());
      detail.append(element("summary", "", "법령 설명 보기"));
      detail.append(element("p", "", issue.description));
      summary.append(detail);
    }
    summaries.append(summary);

    const facts = Array.isArray(issue.document_evidence) ? issue.document_evidence : [];
    facts.forEach((fact) => {
      const card = issueCard(issue.issue_id);
      const filename = state.uploaded.find((file) => file.file_id === fact.file_id)?.filename || "첨부 문서";
      card.append(element("h4", "", badge + filename + " · " + (fieldNames[fact.field] || fact.field || "항목")));
      card.append(element("p", "", fact.raw_text || ""));
      card.append(element("small", "match-note", (fact.page || "?") + "쪽 · " +
        (fact.needs_review ? "원본 대조 필요" : "자동 추출 · 원본 확인 필요")));
      card.append(previewButton(fact.file_id, fact.page, fact.raw_text));
      evidence.append(card);
    });
    (issue.narrative_evidence || []).forEach((fact) => {
      const card = issueCard(issue.issue_id);
      card.append(element("h4", "", badge + "사용자 설명 · " + (fieldNames[fact.field] || fact.field || "항목")));
      card.append(element("p", "", fact.raw_text || ""));
      card.append(element("small", "match-note", "사용자 진술 · 문서와 적용 조건 확인 필요"));
      evidence.append(card);
    });
    (issue.document_checks || []).forEach((check) => {
      const card = issueCard(issue.issue_id);
      card.append(element("h4", "", badge + (check.label || check.field || "명세서 기재 점검")));
      const entries = Array.isArray(check.evidence) ? check.evidence : [];
      if (entries.length) {
        entries.forEach((entry) => {
          card.append(element("p", "", (entry.page || "?") + "쪽 · " + entry.raw_text));
          if (check.file_id) card.append(previewButton(check.file_id, entry.page, entry.raw_text));
        });
      } else {
        card.append(element("p", "", "문서에서 해당 기재 위치를 찾지 못했습니다."));
      }
      card.append(element("small", "match-note", (check.message || check.status || "") + " · 원본 대조 필요"));
      evidence.append(card);
    });
  });
  if (!evidence.childElementCount) appendMessage(evidence, "연결할 문서 추출 사실이 없습니다. 질문의 밑줄 표시를 확인해 주세요.");
  activateIssue(issues[0].issue_id);
}
function renderDocuments(docs) {
  const list = $("document-list");
  clear(list);
  $("document-details").hidden = docs.length === 0;
  docs.forEach((doc) => {
    const section = element("section", "document-row");
    const uploaded = state.uploaded.find((item) => item.file_id === doc.file_id);
    section.append(element("h4", "", uploaded?.filename || "첨부 문서"));
    const facts = element("div", "fact-list");
    (Array.isArray(doc.facts) ? doc.facts : []).forEach((fact) => {
      const card = element("div", "fact");
      card.append(element("b", "", fieldNames[fact.field] || fact.field || "항목"));
      card.append(element("span", "", String(fact.value ?? "") + (fact.unit ? " " + fact.unit : "")));
      card.append(element("small", "", (fact.page || "?") + "쪽 · " + (fact.needs_review ? "원본 대조 필요" : "텍스트 추출")));
      card.append(previewButton(doc.file_id, fact.page, fact.raw_text));
      facts.append(card);
    });
    if (!facts.childElementCount) appendMessage(facts, "추출한 사실이 없습니다.");
    section.append(facts);
    [doc.contract_review, doc.payslip_review].forEach((review) => {
      if (!review || !review.applied) return;
      const details = element("details", "");
      details.append(element("summary", "", review === doc.contract_review ? "근로계약서 기재 점검" : "급여명세서 기재 점검"));
      (review.items || []).forEach((item) => {
        details.append(element("p", "quiet", (item.label || item.field) + " · " + item.status + " · " + (item.message || "")));
      });
      section.append(details);
    });
    list.append(section);
  });
}
function sourceCard(item, kind) {
  const card = element("article", "item-card");
  const title = kind === "law"
    ? (item.law || item.law_name || "법령") + " " + (item.article || item.article_no || "")
    : item.case_no || item.title || "판례·해석례";
  card.append(element("h4", "", title));
  if (kind !== "law") card.append(element("p", "", item.summary || item.content || item.excerpt || ""));
  if (item.url) card.append(externalLink("원문보기 ↗", item.url));
  return card;
}
function renderLookupResponse(response, target, kind) {
  clear(target);
  if (response.status === "error") {
    appendMessage(target, response.error || "조회에 실패했습니다.");
    return;
  }
  const values = kind === "law"
    ? response.data?.articles || []
    : [...(response.data?.precedents || []), ...(response.data?.administrative_cases || [])];
  values.forEach((item) => target.append(sourceCard(item, kind)));
  if (!values.length) appendMessage(target, response.status === "empty" ? "조회 결과가 없습니다." : "표시할 결과가 없습니다.");
}
async function lookup(event) {
  event.preventDefault();
  const form = $("lookup-form");
  const button = form.querySelector("button");
  const query = $("lookup-query").value.trim();
  const date = $("lookup-date").value;
  if (!query || !date) return;
  button.disabled = true;
  text("lookup-status", "공식 법령·판례 응답을 기다리는 중입니다.");
  const lawsUrl = "/v1/laws/search?q=" + encodeURIComponent(query) + "&reference_date=" + encodeURIComponent(date);
  const casesUrl = "/v1/precedents?q=" + encodeURIComponent(query) + "&limit=5";
  const [laws, cases] = await Promise.allSettled([api(lawsUrl), api(casesUrl)]);
  if (laws.status === "fulfilled") renderLookupResponse(laws.value, $("lookup-laws"), "law");
  else { clear($("lookup-laws")); appendMessage($("lookup-laws"), errorMessage(laws.reason)); }
  if (cases.status === "fulfilled") renderLookupResponse(cases.value, $("lookup-cases"), "case");
  else { clear($("lookup-cases")); appendMessage($("lookup-cases"), errorMessage(cases.reason)); }
  text("lookup-status", "조회가 끝났습니다. 결과가 없거나 오류가 있으면 각 영역에 표시됩니다.");
  button.disabled = false;
}
async function newQuestion() {
  clearPreview();
  await cleanupUploads();
  state.request = null;
  state.sessionId = null;
  $("followup-form").hidden = true;
  clear($("followup-history"));
  state.selectedFiles = [];
  renderSelectedFiles();
  clear($("file-errors"));
  $("analysis-form").reset();
  clear($("roster-result"));
  $("roster-result").hidden = true;
  $("reference-date").value = defaultDate();
  $("results").hidden = true;
  $("progress").hidden = true;
  $("start").scrollIntoView({ behavior: "smooth" });
  $("question").focus();
}

async function continueAnalysis(event) {
  event.preventDefault();
  if (state.busy || !state.sessionId) return;
  const answer = $("followup-answer").value.trim();
  if (!answer) return;
  setBusy(true);
  text("followup-error", "");
  try {
    const result = await api("/v1/analyze/" + encodeURIComponent(state.sessionId) + "/continue", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ answer })
    });
    const history = $("followup-history");
    history.append(element("p", "followup-user", "추가 답변: " + answer));
    history.append(element("p", "followup-agent", result.answer || "추가 답변을 반영해 다시 확인했습니다."));
    $("followup-answer").value = "";
    renderResult(result);
  } catch (error) {
    text("followup-error", errorMessage(error));
  } finally {
    setBusy(false);
  }
}

$("reference-date").value = defaultDate();
$("lookup-date").value = defaultDate();
$("files").addEventListener("change", (event) => addFiles(event.target.files));
$("analysis-form").addEventListener("submit", analyze);
$("followup-form").addEventListener("submit", continueAnalysis);
for (const id of ["question-link", "results-link"]) {
  $(id).addEventListener("click", (event) => {
    event.preventDefault();
    if (id === "results-link" && !$("results").hidden) {
      $("results").scrollIntoView({ block: "start" });
      return;
    }
    if (id === "results-link" && $("progress").hidden) {
      text("results-link-message", "아직 분석 결과가 없습니다. 질문을 입력하고 ‘분석 시작’을 눌러 주세요.");
      $("question").focus({ preventScroll: true });
    }
    window.scrollTo({ top: 0 });
  });
}
$("lookup-form").addEventListener("submit", lookup);
$("progress-confirm").addEventListener("click", () => {
  $("result-title").focus({ preventScroll: true });
  $("results").scrollIntoView({ block: "start" });
});
$("new-question").addEventListener("click", newQuestion);
$("preview-prev").addEventListener("click", () => {
  if (state.preview && state.preview.page > 1) openPreview(state.preview.fileId, state.preview.page - 1);
});
$("preview-next").addEventListener("click", () => {
  if (state.preview && state.preview.page < state.preview.pages) openPreview(state.preview.fileId, state.preview.page + 1);
});
$("preview-close").addEventListener("click", clearPreview);
$("preview-panel").addEventListener("close", () => {
  // Esc 키로 닫아도 이미지 URL과 진행 중인 위치 조회를 정리한다.
  if (state.preview) clearPreview();
});
$("preview-panel").addEventListener("click", (event) => {
  if (event.target === $("preview-panel")) clearPreview();
});
document.querySelectorAll("[data-prompt]").forEach((button) => {
  button.addEventListener("click", () => {
    $("question").value = button.dataset.prompt;
    $("question").focus();
  });
});




