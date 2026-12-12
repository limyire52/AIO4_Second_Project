// Additive renderer: delegate every existing response to the unchanged chat renderer.
const renderTurnBeforePayslipV2 = renderTurn;
renderTurn = function(result, pending) {
  const review = result.payslip_review_v2;
  if (!review) return renderTurnBeforePayslipV2(result, pending);
  const turn = {result: structuredClone(result), question: pending.question,
    fullQuestion: pending.fullQuestion, files: conversation.activeFiles.map(file => ({...file}))};
  conversation.turns.push(turn);
  const node = pending.node;
  node.append(element("h2", "chat-answer", review.headline));
  if (review.warning) node.append(element("p", "chat-note", review.warning));
  for (const side of ["지급", "공제"]) {
    const entries = review.items?.[side] || [];
    if (!entries.length) {node.append(element("p", "chat-note", `${side} 항목은 확인되지 않았습니다.`));continue;}
    const items = element("table", "payslip-review-table payslip-items-table");
    items.setAttribute("aria-label", `${side} 항목별 금액`);
    const heading = element("tr", "");[side+" 항목", "금액"].forEach(label => heading.append(element("th", "", label)));items.append(heading);
    entries.forEach(entry => {const line = element("tr", "");
      line.append(element("td", "", entry["항목"]+(entry["비과세"]?" (비과세)":"")),
        element("td", "", Number(entry["금액"]).toLocaleString("ko-KR")+"원"));items.append(line);});
    const total = review.items?.[side+"액계"];
    if (total != null) {const line = element("tr", "");line.append(element("th", "", side+"액계"),
      element("th", "", Number(total).toLocaleString("ko-KR")+"원"));items.append(line);}
    const area = element("div", "chat-calc-table");area.style.overflowX = "auto";area.append(items);node.append(area);
  }
  if (review.items?.["실지급액"] != null) node.append(element("p", "chat-summary",
    `실지급액 ${Number(review.items["실지급액"]).toLocaleString("ko-KR")}원`));
  if (!review.summary_only) {
  const table = element("table", "payslip-review-table payslip-check-table");
  table.setAttribute("aria-label", "급여명세서 검토 결과");
  const header = element("tr", "");
  ["구분", "항목", "명세서", "올바른 값", "판단", "근거 법령"].forEach(label => header.append(element("th", "", label)));
  table.append(header);
  const proper = (review.rows || []).filter(row => row["구분"] === "적정");
  const rows = (review.rows || []).filter(row => row["구분"] !== "적정");
  if (proper.length >= 3) rows.push({"구분": "적정", "항목": proper.map(row => row["항목"]).join("·"),
    "명세서값": "", "기준값": "", "판단": "문제 없음", "근거법령": ""});
  else rows.push(...proper);
  const icons = {"위반": "🔴", "확인필요": "🟡", "적정": "🟢"};
  rows.forEach(item => {const tr = element("tr", "");
    [icons[item["구분"]]+" "+item["구분"], item["항목"], item["명세서값"], item["기준값"], item["판단"], item["근거법령"]]
      .forEach(value => tr.append(element("td", "", value || "")));
    table.append(tr);});
  const scroller = element("div", "chat-calc-table"); scroller.style.overflowX = "auto";
  scroller.append(table); node.append(scroller);
  const shortage = review.details?.estimated_shortage || 0;
  if (shortage) node.append(element("p", "chat-summary", `가산수당 과소지급 추정액은 약 ${shortage.toLocaleString("ko-KR")}원입니다.`));
  node.append(element("p", "chat-summary", "명세서 정정을 회사에 요청하고, 해결되지 않으면 고용노동부에 상담할 수 있습니다."));
  if (review.follow_up) node.append(element("p", "chat-followup", review.follow_up));
  node.append(element("p", "chat-note", review.final_note));
  }
  const actions = element("div", "chat-actions");
  for (const [kind, label] of [["evidence", "근거 보기"], ["law", "법령 보기"]]) {
    const button = element("button", "", label); button.type = "button";
    button.onclick = () => {panelHeading(label, turn.question, button);
      const target = $("side-content");
      if (kind === "evidence") {
        (review.details?.evidence || []).forEach(entry => {
          const section = element("section", "");
          section.append(element("h3", "", entry.raw_text));
          const file = turn.files.find(item => item.file_id === entry.file_id);
          if (file && entry.page) section.append(previewButton(entry.file_id, entry.page, entry.raw_text));
          target.append(section);
        });
        (review.details?.formulas || []).forEach(item => target.append(element("p", "", item["식"])));
      } else {
        (review.details?.laws || []).forEach(ref => {
          const section = element("section", "");
          section.append(element("h3", "", `${ref.law} ${ref.article}`));
          if (ref.url) section.append(externalLink("공식 원문 보기 ↗", ref.url));
          target.append(section);
        });
      }
      if (!target.childElementCount) target.append(element("p", "", "확인된 근거가 없습니다."));
    };
    actions.append(button);
  }
  node.append(actions);
  state.sessionId = result.session_id || null;
  conversation.awaiting = !!state.sessionId;
  conversation.context = pending.fullQuestion;
  conversation.latest = node;
};
