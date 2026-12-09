const form = document.getElementById("p4-search-form");
const searchField = document.getElementById("p4-search");
const dateField = document.getElementById("p4-reference-date");
const workplaceSection = document.getElementById("p4-workplace-context");
const workplaceResults = document.getElementById("p4-workplace-results");
const sourceHosts = new Set(["www.law.go.kr", "law.go.kr", "www.moel.go.kr", "labor.moel.go.kr",
  "1350.moel.go.kr", "www.scourt.go.kr", "sc.scourt.go.kr", "www.mpm.go.kr", "www.gov.kr"]);
const panels = {
  law: {
    result: document.getElementById("p4-law-result"),
    status: document.getElementById("p4-law-status"),
    title: "조문",
  },
  case: {
    result: document.getElementById("p4-case-result"),
    status: document.getElementById("p4-case-status"),
    title: "판례·사례",
  },
};

const pageParams = new URLSearchParams(window.location.search);
dateField.value = pageParams.get("reference_date") || new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
}).format(new Date());
searchField.value = pageParams.get("q") || "";
let activeSearch;

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function card({ title, summary, url, meta, type }) {
  const item = node("article", "", "result-card");
  item.dataset.type = type;
  const heading = node("div", "", "card-heading");
  heading.append(node("h3", title));
  if (url) {
    const parsed = URL.parse(url);
    if (parsed?.protocol === "https:" && sourceHosts.has(parsed.hostname)
        && !parsed.username && !parsed.password
        && !Array.from(parsed.searchParams.keys()).some((key) => key.toLowerCase() === "oc")) {
      const link = node("a", "원문 ↗");
      link.href = parsed.href;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.setAttribute("aria-label", `${title} 원문 (새 창)`);
      heading.append(link);
    }
  }
  item.append(heading);
  if (summary) item.append(node("p", summary));
  if (meta) item.append(node("p", meta, "meta"));
  return item;
}

function lawCards(data) {
  return (data.articles || []).map((item) => card({
    type: "statute",
    title: [item.law, item.article, item.title && `(${item.title})`].filter(Boolean).join(" "),
    summary: item.snippet || item.summary,
    meta: item.effective_date && `조문 시행일 ${item.effective_date}`,
    url: item.url,
  }));
}

function caseCards(data) {
  const makeCard = (item, type, label) => card({
    type,
    title: [item.court, item.case_no, item.title].filter(Boolean).join(" "),
    summary: item.summary === item.title ? "" : item.summary,
    meta: [label, item.date, item.summary_source === "official_title" && "공식 제목"].filter(Boolean).join(" · "),
    url: item.url,
  });
  return [
    ...(data.precedents || []).map((item) => makeCard(item, "precedent", "판례")),
    ...(data.administrative_cases || []).map((item) => makeCard(item, "interpretation", "고용노동부 해석례")),
  ];
}

function showWorkplaceContext(context) {
  const cards = (context?.evidence || []).map((item) => card({
    type: item.source_type,
    title: item.title,
    summary: item.summary,
    url: item.url,
    meta: item.source_type === "public_sector_example" ? "공공부문 참고자료" : [
      item.attachment?.number,
      item.attachment?.edition_effective_date && `조회 판본 ${item.attachment.edition_effective_date}`,
      item.attachment?.filing_guide,
      item.date,
    ].filter(Boolean).join(" · "),
  }));
  const questions = [...new Set((context?.matches || []).flatMap((item) => item.clarifications || []))];
  if (questions.length) {
    const list = node("ul");
    for (const question of questions) list.append(node("li", question));
    cards.push(list);
  }
  workplaceResults.replaceChildren(...cards);
  workplaceSection.hidden = cards.length === 0;
}

function setStatus(panel, state, text) {
  panel.status.dataset.state = state;
  panel.status.textContent = text;
}

async function loadPanel(panel, endpoint, params, render, search) {
  panel.result.replaceChildren();
  panel.result.setAttribute("aria-busy", "true");
  setStatus(panel, "loading", `${panel.title} 조회 중…`);
  try {
    const res = await fetch(`${endpoint}?${params}`, { signal: search.signal });
    const result = await res.json();
    if (search !== activeSearch) return;
    if (panel === panels.law) showWorkplaceContext(result.data?.retrieval_context);
    if (!res.ok || result.status === "error") {
      setStatus(panel, "error", result.error || `${panel.title} 조회에 실패했습니다.`);
      return;
    }
    if (result.status === "missing_input") {
      setStatus(panel, "error", "검색어와 법령 기준일을 확인하세요.");
      return;
    }
    const cards = render(result.data || {});
    panel.result.replaceChildren(...cards);
    const unsupported = (result.data?.unsupported_references || []).map(({ law, article }) => `${law} ${article}`);
    const scope = unsupported.length ? `검색 범위 밖 조문: ${unsupported.join(", ")}` : "";
    if (!cards.length) {
      setStatus(panel, "empty", scope || `관련 ${panel.title} 결과가 없습니다.`);
    } else {
      const warning = result.data.warnings?.length ? " · 일부 항목을 조회하지 못했습니다." : "";
      setStatus(panel, "success", [`${cards.length}건${warning}`, scope].filter(Boolean).join(" · "));
    }
  } catch (error) {
    if (search === activeSearch && error.name !== "AbortError") {
      setStatus(panel, "error", `${panel.title} 조회에 실패했습니다. 서버 연결을 확인하세요.`);
    }
  } finally {
    if (search === activeSearch) panel.result.removeAttribute("aria-busy");
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const q = searchField.value.trim();
  if (!q) {
    searchField.value = "";
    searchField.reportValidity();
    return;
  }
  activeSearch?.abort();
  const search = new AbortController();
  activeSearch = search;
  showWorkplaceContext();
  loadPanel(panels.law, "/v1/laws/search",
    new URLSearchParams({ q, reference_date: dateField.value }), lawCards, search);
  loadPanel(panels.case, "/v1/precedents",
    new URLSearchParams({ q, limit: "5", reference_date: dateField.value }), caseCards, search);
});
