"use strict";

const $ = (id) => document.getElementById(id);
const state = { selectedFiles: [], uploaded: [], request: null, sessionId: null, busy: false, preview: null, previewUrl: null, previewSeq: 0 };
const supported = new Set(["pdf", "png", "jpg", "jpeg", "docx", "xlsx", "hwpx", "hwp"]);
const maxFileCount = 5;
const maxFileBytes = 20 * 1024 * 1024;
const progressStepIntervalMs = 2000;
const fieldNames = {
  break_time: "휴게시간", break_minutes: "휴게시간(분)", workplace: "근무장소",
  job_description: "업무내용", working_days: "근무일", holidays: "휴일", wage_basis: "임금 산정 기준",
  base_hourly_wage: "기본시급", weekly_holiday_allowance: "주휴수당", stated_hourly_total: "기재 시급 합계",
  monthly_salary: "월급", hourly_wage: "시급", base_pay: "기본급", base_salary: "기본급",
  overtime_pay: "연장수당", night_pay: "야간수당", holiday_pay: "휴일수당",
  payment_period: "귀속기간", work_hours: "근무시간", contract_period: "계약기간",
  employee_name: "성명", employee_count: "사업장 인원", overtime_hours: "연장근로시간",
  weekly_scheduled_hours: "주 소정근로시간"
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
  return {
    question, categories: selectedCategories(),
    additional_note: $("additional-note").value.trim() || null,
    file_ids: state.uploaded.map((item) => item.file_id),
    file_access_tokens: Object.fromEntries(state.uploaded.map((item) => [item.file_id, item.access_token])),
    confirmed_inputs: {}, reference_date: referenceDate, review_id: null, payroll: null
  };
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
async function openPreview(fileId, page, rawText = "", sourcePart = null, sourceCell = null) {
  const file = state.uploaded.find((item) => item.file_id === fileId);
  if (!file) return;
  const sequence = ++state.previewSeq;
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = null;
  state.preview = { fileId, page, pages: file.pages || 1 };
  // Show token-protected images in the chat side panel.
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
      body: JSON.stringify({ text: rawText, source_part: sourcePart, source_cell: sourceCell }), cache: "no-store"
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
function renderDocuments(docs, list, files = state.uploaded) {
  clear(list);
  docs.forEach((doc) => {
    const section = element("section", "document-row");
    const uploaded = files.find((item) => item.file_id === doc.file_id);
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
    if (!facts.childElementCount) appendMessage(facts, doc.read_summary?.text_locations > 0
      ? "문서 텍스트는 읽었지만 자동으로 구조화할 숫자·근무조건을 찾지 못했습니다. 문서가 비어 있다는 뜻은 아니며 원문을 확인해 주세요."
      : "자동으로 구조화한 항목이 없습니다. 판독 상태와 원문을 확인해 주세요.");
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
  state.selectedFiles = [];
  renderSelectedFiles();
  clear($("file-errors"));
  $("analysis-form").reset();
  $("reference-date").value = defaultDate();
  $("progress").hidden = true;
  $("start").scrollIntoView({ behavior: "smooth" });
  $("question").focus();
}

// Initialize shared controls.
$("reference-date").value = defaultDate();
$("lookup-date").value = defaultDate();
$("files").addEventListener("change", (event) => addFiles(event.target.files));
$("lookup-form").addEventListener("submit", lookup);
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
