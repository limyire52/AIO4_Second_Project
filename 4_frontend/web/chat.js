"use strict";
// Chat presentation, conversation state and side-panel interactions.
const conversation = {turns: [], activeFiles: [], pending: null, context: "", composing: false, latest: null, reading: false, comparisonPending: false, rosterSessionId: null, rosterComparisonPending: false};
document.querySelector(".brand").append(document.createTextNode("근로기준법.zip"));
const scrollArea = $("chat-scroll");
const side = $("side-panel");
const preview = $("preview-panel");
const lookupPanel = $("lookup");
side.append(preview);
// Reuse the token-protected original viewer inline in the one side panel.
preview.showModal = function () { this.setAttribute("open", ""); };
preview.close = function () { this.removeAttribute("open"); };
function closeSide() {
  clearPreview(); side.hidden = true; document.body.classList.remove("side-open", "lookup-open");
  document.querySelectorAll(".chat-actions button.on").forEach(b => { b.classList.remove("on"); b.setAttribute("aria-expanded", "false"); });
  $("question").focus({preventScroll:true});
}
function panelHeading(title, question, button) {
  clearPreview(); document.body.classList.remove("lookup-open");
  if (lookupPanel.parentNode === $("side-content")) $("main").append(lookupPanel);
  document.querySelectorAll(".chat-actions button.on").forEach(b => { b.classList.remove("on"); b.setAttribute("aria-expanded", "false"); });
  side.hidden = false; document.body.classList.add("side-open");
  text("side-title", title); text("side-question", question); clear($("side-content"));
  if (button) { button.classList.add("on"); button.setAttribute("aria-expanded", "true"); }
}
function turnFacts(result) {
  const facts = (result.matched_issues || []).flatMap(i => i.document_evidence || []);
  if (!facts.length) (result.documents || []).forEach(d => (d.facts || []).forEach(f => facts.push({...f,file_id:f.file_id || d.file_id})));
  const seen = new Set();
  return facts.filter(f => { const k=JSON.stringify([f.file_id,f.page,f.field,f.value,f.raw_text]); if(seen.has(k))return false;seen.add(k);return true; });
}
function formatDuration(minutes){const value=Number(minutes)||0;return `${Math.floor(value/60)}시간${value%60?` ${value%60}분`:""}`;}
function renderRosterSummary(lines){
  const table=element("table","chat-summary-table");
  table.setAttribute("aria-label","근무수당 요약");
  const head=element("thead","");const headings=element("tr","");
  ["항목","시간","금액"].forEach(label=>headings.append(element("th","",label)));
  head.append(headings);table.append(head);
  const body=element("tbody","");
  lines.forEach((line,index)=>{
    const entries=index===0?line.split("·"): [line];
    entries.forEach(entry=>{
      const value=entry.trim();
      const match=index===0?value.match(/^(.+?)\s+(\d+시간(?:\s*\d+분)?)$/):value.match(/^(.+?):\s*(.+)$/);
      if(!match){const row=element("tr","");const cell=element("td","",value);cell.colSpan=3;row.append(cell);body.append(row);return;}
      const row=element("tr","");
      row.append(element("th","",match[1].trim()),element("td","",index===0?match[2]:"—"),element("td","",index===0?"—":match[2]));
      body.append(row);
    });
  });
  table.append(body);return table;
}
function renderConclusionTable(rows){
  const table=element("table","chat-summary-table chat-conclusion-table");
  table.setAttribute("aria-label","검토 결과 요약");
  const head=element("thead",""),header=element("tr","");
  ["상태","항목","검토 결과"].forEach(label=>header.append(element("th","",label)));
  head.append(header);table.append(head);
  const body=element("tbody","");
  rows.forEach(({status,item,detail})=>{const row=element("tr","");row.append(element("td","",status||"요약"),element("th","",item||"검토 내용"),element("td","",detail||"—"));body.append(row);});
  table.append(body);return table;
}
function renderRosterEvidence(target, evidence, turn, focusKey){
  const days=evidence.weeks.flatMap(week=>week.days);
  const first=days[0]?.date,last=days[days.length-1]?.date;
  const period=first&&last?`${first.slice(0,4)}년 ${Number(first.slice(5,7))}월 ${Number(first.slice(8))}일~${Number(last.slice(8))}일`:"근무표";
  target.append(element("h3","",`선택한 근무자 · ${period} 근무 근거`));
  const item=(evidence.pay_items||[]).find(value=>value.key===focusKey);
  if(item)target.append(element("p","roster-formula",item.zero_reason||item.formula_text));
  const conditions=element("section","roster-conditions");conditions.append(element("h3","","적용한 근무 조건"));
  (evidence.conditions||[]).forEach(c=>conditions.append(element("p","",`${c.label}: ${c.value}${c.effect?` · ${c.effect}`:""}`)));
  const conditionSource=evidence.conditions?.[0]?.source;
  if(conditionSource?.file){const link=element("button","evidence-open","원문에서 보기");link.type="button";link.onclick=()=>openPreview(conditionSource.file,conditionSource.page||1,conditionSource.raw_text||"",conditionSource.source_part,conditionSource.source_cell);conditions.append(link);}target.append(conditions);
  const bucketLabels={regular:"일반",overtime:"연장",holiday_within8:"휴일",holiday_over8:"휴일(8시간 초과)",night:"야간"};
  for(const week of evidence.weeks){
    const section=element("section","roster-week");section.append(element("h3","",week.label));
    const wrap=element("div","roster-table-wrap"),table=element("table","roster-table"),head=element("thead","");
    const header=element("tr","");["날짜","근무","휴게","실근로","분류","원문"].forEach(label=>header.append(element("th","",label)));head.append(header);table.append(head);
    const body=element("tbody","");
    for(const day of week.days){
      const row=element("tr",item?.contributing_dates?.includes(day.date)?"roster-contributor":"");
      const dateCell=element("td","",`${day.date.slice(5)}(${day.weekday})${day.confidence==="확인 필요"?" ⚠":""}`);
      if(day.day_type!=="소정근로일")dateCell.append(element("span","roster-day-type",day.holiday_name||day.day_type));row.append(dateCell);
      dateCell.append(element("span","roster-mobile-summary",` · ${day.status==="휴무"?"휴무":formatDuration(day.actual_minutes)}`));
      row.setAttribute("tabindex","0");row.setAttribute("aria-expanded","false");
      const toggle=()=>row.setAttribute("aria-expanded",row.getAttribute("aria-expanded")==="true"?"false":"true");
      row.addEventListener("click",toggle);row.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();toggle();}});
      const time=day.status==="휴무"?"휴무":`${day.start}–${day.crosses_midnight?"익일 ":""}${day.end}`;
      const timeCell=element("td","",time);if(day.crosses_midnight)timeCell.title="시작일 근무로 계산";row.append(timeCell);
      row.append(element("td","",day.status==="휴무"?"–":formatDuration(day.break_minutes)));
      row.append(element("td","",day.status==="휴무"?"–":formatDuration(day.actual_minutes)));
      const categories=element("td","");for(const [key,value] of Object.entries(day.buckets||{}))if(value)categories.append(element("span",`roster-badge roster-${key}`,`${bucketLabels[key]} ${formatDuration(value)}`));
      if(day.status==="휴무"&&day.day_type==="공휴일")categories.append(element("span","roster-badge roster-paid","유급휴일"));row.append(categories);
      const sourceCell=element("td","");const source=day.source||{};
      if(source.file&&source.page){const link=element("button","evidence-open","🔗");link.type="button";link.title=`${turn.files.find(f=>f.file_id===source.file)?.filename||"근무표"} ${source.page}쪽 · 원문에서 보기`;link.setAttribute("aria-label",`${day.date} 원문에서 보기`);link.onclick=event=>{event.stopPropagation();openPreview(source.file,source.page,source.raw_text||"",source.source_part,source.source_cell);};sourceCell.append(link);}row.append(sourceCell);body.append(row);
    }table.append(body);wrap.append(table);section.append(wrap);
    const total=week.subtotal;section.append(element("p","roster-subtotal",`실근로 ${formatDuration(total.actual)} · 연장 ${formatDuration(total.overtime)} · 휴일 ${formatDuration(total.holiday_within8+total.holiday_over8)}`));
    if(week.weekly_rule_note)section.append(element("p","chat-note",week.weekly_rule_note));target.append(section);
  }
  if(evidence.warnings?.length){const warnings=element("section","roster-warnings");warnings.append(element("h3","","확인할 점"));evidence.warnings.forEach(message=>warnings.append(element("p","",message)));target.append(warnings);}
}
function openTurnPanel(turn, kind, button, focusKey=null) {
  panelHeading(kind === "law" ? "관련 법령" : turn.result.roster_evidence ? "근무표 계산 근거" : "문서·질문 근거",turn.question.replace(/worker_[a-f0-9]+/g,"선택한 근로자"), button);
  const target = $("side-content");
  if (kind === "law") {
    const refs = [...(turn.result.matched_issues || []).flatMap(i=>i.law_refs || []), ...(turn.result.summary_items || []).flatMap(i=>i.law_refs || [])];
    const seen = new Set();
    refs.filter(r=>r.verified === "verified").forEach(ref => {
      const key=JSON.stringify([ref.law,ref.article,ref.url]);if(seen.has(key))return;seen.add(key);
      const article=String(ref.article || "").match(/제\d+조(?:의\d+)?(?:\s*제\d+항)?/);
      const row=element("section","");row.append(element("h3","",[ref.law,article?.[0]].filter(Boolean).join(" ") || "법령 조항"));
      if(article && !/제\d+항/.test(article[0]))row.append(element("p","chat-note","조문은 확인됐지만 적용 항은 아직 특정되지 않았습니다."));
      row.append(externalLink("공식 원문 보기 ↗",ref.url));target.append(row);
    });
    if(!seen.size){appendMessage(target,turn.result.law_lookup_status === "unavailable"
      ? "공식 법령 자동 조회를 완료하지 못했습니다. 아래 원문에서 적용 조항을 직접 확인해 주세요."
      : "이 답변에서 확인된 법령 근거가 없습니다.");
      if(turn.result.payroll?.requested_scope==="weekly_holiday")target.append(externalLink("근로기준법 제55조 공식 원문 보기 ↗","https://www.law.go.kr/lsLinkProc.do?joNo=005500&lsNm=%EA%B7%BC%EB%A1%9C%EA%B8%B0%EC%A4%80%EB%B2%95&mode=11"));}
    if(!turn.result.contract_review && turn.result.precedents?.length){
      const cases=element("details","");cases.append(element("summary","",`관련 판례·해석례 ${turn.result.precedents.length}건`));
      turn.result.precedents.forEach(item=>cases.append(sourceCard(item,"case")));target.append(cases);
    }
    return;
  }
  if(turn.result.roster_evidence){renderRosterEvidence(target,turn.result.roster_evidence,turn,focusKey);return;}
  if(turn.result.contract_review){const review=turn.result.contract_review;for(const entry of review.details?.evidence||[]){const row=element("section","");row.append(element("h3","",entry.ref||"계약서 근거"),element("p","",entry.text||"원문 근거를 확인해 주세요."));const file=turn.files.find(item=>entry.ref?.startsWith(item.file_id+":"));const page=Number(entry.ref?.slice((file?.file_id||"").length+1).split(":")[0]);if(file&&page)row.append(previewButton(file.file_id,page,entry.text||""));target.append(row);}for(const line of review.details?.calculations||[])target.append(element("p","",line));if(!target.childElementCount)appendMessage(target,"이 답변에 연결된 원문 근거가 없습니다.");return;}
  const facts=turnFacts(turn.result);
  facts.forEach(fact=>{
    const row=element("section","");const file=turn.files.find(f=>f.file_id===fact.file_id);
    row.append(element("h3","",file?.filename || "문서 근거"));
    const block=/\.(docx|xlsx|hwpx|hwp)$/i.test(file?.filename || "");
    row.append(element("p","chat-note",fact.page ? String(fact.page)+(block?"블록":"쪽") : "위치 정보 미제공"));
    const value=element("p","","확인한 근거: ");value.append(element("mark","",fact.value != null ? String(fact.value)+(fact.unit?" "+fact.unit:"") : fact.raw_text || "값 미제공"));row.append(value);
    if(fact.raw_text)row.append(element("p","",fact.raw_text));
    if(fact.file_id && fact.page)row.append(previewButton(fact.file_id,fact.page,fact.raw_text || ""));target.append(row);
  });
  (turn.result.matched_issues || []).flatMap(i=>[...(i.document_checks || []),...(i.narrative_evidence || [])]).forEach(item=>{
    const row=element("section","");row.append(element("p","",item.message || item.raw_text || item.label || ""));target.append(row);
  });
  if(!facts.length)appendMessage(target,"이 답변에 연결된 문서 추출값이 없습니다.");
  turn.files.forEach(file=>{const b=element("button","",file.filename+" · 원본 보기");b.type="button";b.onclick=()=>openPreview(file.file_id,1,"");target.append(b);});
  // Render extraction details directly into this answer’s evidence panel.
  if((turn.result.documents || []).length){
    const details=element("details","");details.append(element("summary","","문서 추출값·기재 점검 전체 보기"));
    const container=element("div","");details.append(container);target.append(details);
    renderDocuments(turn.result.documents, container, turn.files);
  }
}
function hasLawPanel(result) {
  const refs=[...(result.matched_issues || []).flatMap(i=>i.law_refs || []),
    ...(result.summary_items || []).flatMap(i=>i.law_refs || [])];
  return refs.some(ref=>ref.verified==="verified") || result.law_lookup_status==="unavailable" ||
    result.payroll?.requested_scope==="weekly_holiday" || !!result.precedents?.length;
}
function safeFailure(error) {
  const value=errorMessage(error);
  if(/LAW_API_OC|API_KEY|Traceback|[A-Za-z_]+\.py|M[1234]_|confirmed_|review_id/.test(value))return "서버의 분석 설정이나 확인 조건을 점검해야 합니다. 잠시 후 다시 시도하고, 반복되면 관리자에게 알려주세요.";
  return value;
}
function renderTurn(result, pending) {
  conversation.comparisonPending=result.followup?.kind==="contract_comparison_upload" ||
    result.contract_review?.follow_up==="임금 지급 내역이나 서명된 원본을 대조해 볼까요?";
  if(result.payroll && result.session_id)conversation.rosterSessionId=result.session_id;
  conversation.rosterComparisonPending=!!(result.payroll && pending.fullQuestion==="명세서 비교");
  const turn={result:structuredClone(result),question:pending.question,fullQuestion:pending.fullQuestion,files:conversation.activeFiles.map(f=>({...f}))};
  conversation.turns.push(turn);
  const node=pending.node;
  if(result.contract_review){const review=result.contract_review;node.append(element("h2","chat-answer",review.verdict));const rows=(review.issues||[]).map(item=>({status:item.level,item:item.item,detail:item.reason}));(review.ok_items||[]).forEach(item=>rows.push({status:"정상",item,detail:"기재 확인"}));if(rows.length)node.append(renderConclusionTable(rows));if(review.follow_up)node.append(element("p","chat-followup",review.follow_up));if(review.details?.calculations?.length){const more=element("details","chat-more");more.append(element("summary","","계산 내용 보기"));review.details.calculations.forEach(line=>more.append(element("p","",line)));node.append(more);}const actions=element("div","chat-actions");for(const [kind,label] of [["evidence","근거 보기"],["law","법령 보기"]]){const b=element("button","",label);b.type="button";b.onclick=()=>openTurnPanel(turn,kind,b);actions.append(b);}node.append(actions);state.sessionId=result.session_id||null;conversation.awaiting=!!state.sessionId;conversation.context=pending.fullQuestion;conversation.latest=node;return;}
  const answer=result.headline || result.answer || (result.matched_issues || []).map(i=>i.assessment?.reason || i.description).filter(Boolean).join(" ") || "분석 응답에서 답변을 확인하지 못했습니다. 추가 확인 항목을 살펴봐 주세요.";
  const weeklyPay=result.payroll?.requested_scope==="weekly_holiday";
  const first=answer.match(/^[\s\S]*?[.!?](?=\s|$)|^[^\n]+/u)?.[0] || answer;
  node.append(element("h2","chat-answer",first));
  const rest=answer.slice(first.length).trim();
  if(rest){if(pending.fullQuestion==="계산식 보기")rest.split("\n").filter(Boolean).forEach(line=>node.append(element("p","chat-note",line)));else {const detail=element("details","chat-more");detail.append(element("summary","","답변 더 보기"),element("p","",rest));node.append(detail);}}
  if(result.headline&&!weeklyPay){if(result.roster_evidence&&result.summary?.length)node.append(renderRosterSummary(result.summary));else {const rows=(result.summary||[]).map(line=>{const match=String(line).match(/^\[([^\]]+)\]\s*([^:：]+)[:：]\s*(.+)$/u)||String(line).match(/^([^:：]+)[:：]\s*(.+)$/u);return match?.length===4?{status:match[1],item:match[2],detail:match[3]}:match?{status:"요약",item:match[1],detail:match[2]}:{status:"요약",item:"검토 내용",detail:String(line)};});if(!rows.length)(result.summary_items||[]).forEach(item=>rows.push({status:item.severity||"요약",item:item.title,detail:item.description}));if(rows.length)node.append(renderConclusionTable(rows));}if(result.cautions?.length||result.assumptions?.length){const more=element("details","chat-more");more.append(element("summary","","나머지 확인 항목"));[...(result.cautions||[]),...(result.assumptions||[])].forEach(line=>more.append(element("p","",line)));node.append(more);}}
  if(!result.headline&&!weeklyPay&&result.summary_items?.length)node.append(renderConclusionTable(result.summary_items.map(item=>({status:item.severity||"요약",item:item.title,detail:item.description}))));
  if(result.headline&&result.roster_evidence?.pay_items){const table=element("div","chat-calc-table");result.roster_evidence.pay_items.forEach(item=>{const row=element("div","chat-calc-row");row.append(element("span","",item.label),element("strong","",formatNumber(item.amount)+"원"));const link=element("button","evidence-open","어디서 나왔나요?");link.type="button";link.onclick=()=>openTurnPanel(turn,"evidence",null,item.key);row.append(link);table.append(row);});node.append(table);}
  const calcs=[...(result.calculations || []),...(result.matched_issues || []).flatMap(i=>i.calculations || [])];
  const seen=new Set();
  calcs.forEach(calc=>{
    const key=JSON.stringify(calc);if(seen.has(key))return;seen.add(key);
    if(calc.expected_amount!=null){const row=element("div","chat-calc-row");row.append(element("span","","조건부 계산액"),element("strong","",formatNumber(calc.expected_amount)));node.append(row);}
    const labels={base:"순근무 기본분",overtime:"연장 가산분",overtime_base:"연장근무 기본 임금",overtime_premium:"연장근무 가산분",night:"야간 가산분",holiday:"휴일 가산분",weekly_paid:"주휴분",other_paid:"유급휴일분"};
    (calc.rows || []).forEach(values=>{const row=element("div","chat-calc-row");const amount=calc.calc_type==="roster" && values.length===2 && Number.isFinite(Number(values[1])) ? formatNumber(Number(values[1])) : values.slice(1).join(" · ");row.append(element("span","",labels[values[0]] || String(values[0] || "")),element("strong","",amount));if(result.roster_evidence&&values[0]){const link=element("button","evidence-open","어디서 나왔나요?");link.type="button";link.onclick=()=>openTurnPanel(turn,"evidence",null,values[0]);row.append(link);}node.append(row);});
    if(calc.formula || calc.assumptions?.length){const details=element("details","");details.append(element("summary","","계산식·가정 보기"));if(calc.formula)details.append(element("p","",calc.formula));(calc.assumptions || []).forEach(v=>details.append(element("p","chat-note",v)));node.append(details);}
  });
  const missing=result.headline&&!weeklyPay?[]:displayMissingInputs(result.missing_inputs || [],state.request?.review_id).filter(item=>item!==answer);
  if(missing.length){node.append(element("p","chat-followup",missing[0]));if(missing.length>1){const d=element("details","");d.append(element("summary","","나머지 확인 항목"));missing.slice(1).forEach(q=>d.append(element("p","",q)));node.append(d);}}
  if(result.followup?.question)node.append(element("p","chat-followup",result.followup.question));
  if(result.payroll_summary?.length){
    const table=element("div","chat-calc-table");
    result.payroll_summary.forEach(item=>{
      const row=element("div","chat-calc-row");
      const choice=(result.choices || []).find(option=>option.value===item.worker_id);
      const detail=item.amount!=null?`세전 잠정 ${formatNumber(item.amount)}원`:"금액 산정 조건 확인 필요";
      row.append(element("span","",choice?.label || "근무기록"),element("strong","",detail));table.append(row);
    });node.append(table);
  }
  if(result.choices?.length){const choices=element("div","chat-actions");result.choices.forEach(choice=>{const b=element("button","",choice.label);b.type="button";b.onclick=()=>{$("question").value=choice.action==="select_worker"?choice.label:choice.value;$("analysis-form").requestSubmit();};choices.append(b);});node.append(choices);}
  const actions=element("div","chat-actions");
  for(const [kind,label] of [["evidence","근거 보기"],["law","법령 보기"]]){if(kind==="law"&&!hasLawPanel(result))continue;const b=element("button","",label);b.type="button";b.setAttribute("aria-controls","side-panel");b.setAttribute("aria-expanded","false");b.onclick=()=>openTurnPanel(turn,kind,b);actions.append(b);}node.append(actions);
  state.sessionId=result.session_id || null;
  conversation.awaiting=!!(state.sessionId && (result.payroll || result.missing_inputs?.length || result.choices?.length));
  conversation.context=pending.fullQuestion;conversation.latest=node;
  if(!conversation.reading)node.scrollIntoView({block:"start",behavior:"smooth"});else $("new-answer").hidden=false;
}
function renderResult(result){renderTurn(result,conversation.pending);$("progress").hidden=true;}
async function sendChat(event){
  event.preventDefault();event.stopImmediatePropagation();
  if(state.busy || conversation.composing)return;
  const question=$("question").value.trim();if(!question)return;
  const displayQuestion=/^worker_[a-f0-9]+$/i.test(question)?"대상 선택":question;
  const composer=$("analysis-form");
  const composerTop=composer.getBoundingClientRect?.().top;
  const previous=conversation.context;
  const fullQuestion=question;
  const node=element("section","chat-turn");node.append(element("div","chat-question",displayQuestion));$("chat-turns").append(node);
  conversation.pending={question:displayQuestion,fullQuestion:displayQuestion,node};
  if (!conversation.turns.length) conversation.reading=false;
  document.body.classList.add("chat-started", "analysis-running");scrollArea.hidden=false;closeSide();
  setBusy(true);$("analyze-button").textContent="보내기";$("progress").hidden=false;
  scrollArea.scrollTop=scrollArea.scrollHeight;
  if(composerTop!=null && composer.animate && !window.matchMedia("(prefers-reduced-motion: reduce)").matches){
    const offset=composerTop-composer.getBoundingClientRect().top;
    composer.animate([{transform:`translateY(${offset}px)`},{transform:"translateY(0)"}],{duration:1100,easing:"cubic-bezier(0.45, 0, 0.2, 1)"});
  }
  clear($("progress-steps"));
  text("progress-message","분석 응답을 기다리고 있습니다.");$("progress-message").hidden=false;
  try{
    const added=state.selectedFiles.length>0;
    const comparing=added && conversation.comparisonPending;
    const rosterComparing=added && !comparing && !!conversation.rosterSessionId &&
      (conversation.rosterComparisonPending || /대조|비교/.test(question));
    const newUploads=[];
    if(added){if(!comparing && !rosterComparing){conversation.activeFiles=[];conversation.rosterSessionId=null;}for(const file of state.selectedFiles){const uploaded=await uploadFile(file);state.uploaded.push(uploaded);conversation.activeFiles.push(uploaded);newUploads.push(uploaded);}}
    if(!added && question==="계약서 비교" && conversation.rosterSessionId){
      $("question").value="";
      renderResult({status:"needs_input",answer:"대조할 계약서를 첨부해 주세요.",session_id:conversation.rosterSessionId,followup:{kind:"roster_comparison_upload"}});
      conversation.rosterComparisonPending=true;
    }else if(rosterComparing && newUploads.length===1 && ["contract","payslip"].includes(newUploads[0].kind)){
      $("question").value="";
      renderResult(await api("/v1/analyze/"+encodeURIComponent(conversation.rosterSessionId)+"/compare-document",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({file_id:newUploads[0].file_id,file_access_token:newUploads[0].access_token})}));
    }else if(conversation.awaiting && !added){
      $("question").value="";
      renderResult(await api("/v1/analyze/"+encodeURIComponent(state.sessionId)+"/continue",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({answer:question})}));
    }else{
      const all=state.uploaded;let request;
      try{state.uploaded=conversation.activeFiles;request=makeRequest();}finally{state.uploaded=all;}
      if(comparing)request.question=`계약서와 급여명세서 대조: ${question}`;
      $("question").value="";
      state.request=request;renderResult(await streamAnalysis(request,null));
    }
    $("question").value="";state.selectedFiles=[];renderSelectedFiles();
  }catch(error){$("question").value=question;node.append(element("p","chat-answer","분석을 완료하지 못했습니다."),element("p","",safeFailure(error)),element("p","chat-note","입력과 첨부를 확인하고 다시 보내주세요. 이전 답변은 유지됩니다."));}
  finally{setBusy(false);$("progress").hidden=true;document.body.classList.remove("analysis-running");if(!conversation.reading)node.scrollIntoView({block:"start",behavior:"smooth"});$("question").focus({preventScroll:true});}
}
$("analysis-form").addEventListener("submit",sendChat,true);
$("question").addEventListener("compositionstart",()=>conversation.composing=true);
$("question").addEventListener("compositionend",()=>conversation.composing=false);
$("question").addEventListener("keydown",event=>{if(event.key==="Enter" && !event.shiftKey && !event.isComposing && !conversation.composing && event.keyCode!==229){event.preventDefault();$("analysis-form").requestSubmit();}});
scrollArea.addEventListener("scroll",()=>{conversation.reading=scrollArea.scrollHeight-scrollArea.scrollTop-scrollArea.clientHeight>100;});
$("new-answer").onclick=()=>{conversation.latest?.scrollIntoView({block:"start",behavior:"smooth"});$("new-answer").hidden=true;};
$("side-close").onclick=closeSide;
document.addEventListener("keydown",e=>{if(e.key==="Escape" && !side.hidden)closeSide();});
$("header-new").onclick=async()=>{if(state.busy)return;closeSide();await newQuestion();conversation.turns=[];conversation.activeFiles=[];conversation.context="";conversation.awaiting=false;conversation.comparisonPending=false;conversation.rosterSessionId=null;conversation.rosterComparisonPending=false;clear($("chat-turns"));scrollArea.hidden=true;document.body.classList.remove("chat-started");$("new-answer").hidden=true;$("analyze-button").textContent="분석 시작";};
document.querySelector('a[href="#lookup"]').addEventListener("click",e=>{e.preventDefault();panelHeading("법령·판례 검색","직접 검색");document.body.classList.add("lookup-open");$("side-content").append($("lookup"));});
