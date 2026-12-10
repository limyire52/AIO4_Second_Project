"use strict";
// I-layout adapter. API contracts and the single Agent are unchanged.
const conversation = {turns: [], activeFiles: [], pending: null, context: "", composing: false, latest: null, reading: false};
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
function openTurnPanel(turn, kind, button) {
  panelHeading(kind === "law" ? "관련 법령" : "문서·질문 근거", turn.fullQuestion, button);
  const target = $("side-content");
  if (kind === "law") {
    const refs = [...(turn.result.matched_issues || []).flatMap(i=>i.law_refs || []), ...(turn.result.summary_items || []).flatMap(i=>i.law_refs || [])];
    const seen = new Set();
    refs.filter(r=>r.verified === "verified").forEach(ref => {
      const key=JSON.stringify([ref.law,ref.article,ref.url]);if(seen.has(key))return;seen.add(key);
      const row=element("section","");row.append(element("h3","",[ref.law,ref.article].filter(Boolean).join(" ")));
      if(ref.summary)row.append(element("p","",ref.summary));
      if(ref.effective_date)row.append(element("p","chat-note","시행일 "+ref.effective_date));
      row.append(externalLink("공식 원문 보기 ↗",ref.url));target.append(row);
    });
    if(!seen.size)appendMessage(target,"이 답변에서 확인된 법령 근거가 없습니다.");
    (turn.result.precedents || []).forEach(item=>target.append(sourceCard(item,"case")));
    return;
  }
  const facts=turnFacts(turn.result);
  facts.forEach(fact=>{
    const row=element("section","");const file=turn.files.find(f=>f.file_id===fact.file_id);
    row.append(element("h3","",file?.filename || "문서 근거"));
    const block=/\.(docx|xlsx|hwpx|hwp)$/i.test(file?.filename || "");
    row.append(element("p","chat-note",fact.page ? String(fact.page)+(block?"블록":"쪽") : "위치 정보 미제공"));
    const value=element("p","","읽은 값: ");value.append(element("mark","",fact.value != null ? String(fact.value)+(fact.unit?" "+fact.unit:"") : fact.raw_text || "값 미제공"));row.append(value);
    if(fact.raw_text)row.append(element("p","",fact.raw_text));
    if(fact.file_id && fact.page)row.append(previewButton(fact.file_id,fact.page,fact.raw_text || ""));target.append(row);
  });
  (turn.result.matched_issues || []).flatMap(i=>[...(i.document_checks || []),...(i.narrative_evidence || [])]).forEach(item=>{
    const row=element("section","");row.append(element("p","",item.message || item.raw_text || item.label || ""));target.append(row);
  });
  if(!facts.length)appendMessage(target,"이 답변에 연결된 문서 추출값이 없습니다.");
  turn.files.forEach(file=>{const b=element("button","",file.filename+" · 원본 보기");b.type="button";b.onclick=()=>openPreview(file.file_id,1,"");target.append(b);});
  // Preserve the existing full extraction/check view without adding new features.
  if((turn.result.documents || []).length){
    const details=element("details","");details.append(element("summary","","문서 추출값·기재 점검 전체 보기"));
    const container=element("div","");details.append(container);target.append(details);
    renderDocuments(turn.result.documents);
    container.append(...Array.from($("document-list").children));
  }
}
function safeFailure(error) {
  const value=errorMessage(error);
  if(/LAW_API_OC|API_KEY|Traceback|[A-Za-z_]+\.py|M[1234]_|confirmed_|review_id/.test(value))return "서버의 분석 설정이나 확인 조건을 점검해야 합니다. 잠시 후 다시 시도하고, 반복되면 관리자에게 알려주세요.";
  return value;
}
function renderTurn(result, pending) {
  const turn={result:structuredClone(result),question:pending.question,fullQuestion:pending.fullQuestion,files:conversation.activeFiles.map(f=>({...f}))};
  conversation.turns.push(turn);
  const node=pending.node;
  const answer=result.answer || (result.matched_issues || []).map(i=>i.assessment?.reason || i.description).filter(Boolean).join(" ") || "분석 응답에서 답변을 확인하지 못했습니다. 추가 확인 항목을 살펴봐 주세요.";
  const first=answer.match(/^[\s\S]*?[.!?](?=\s|$)|^[^\n]+/u)?.[0] || answer;
  node.append(element("h2","chat-answer",first));
  const rest=answer.slice(first.length).trim();
  if(rest){const detail=element("details","chat-more");detail.append(element("summary","","답변 더 보기"),element("p","",rest));node.append(detail);}
  const calcs=[...(result.calculations || []),...(result.matched_issues || []).flatMap(i=>i.calculations || [])];
  const seen=new Set();
  calcs.forEach(calc=>{
    const key=JSON.stringify(calc);if(seen.has(key))return;seen.add(key);
    if(calc.expected_amount!=null){const row=element("div","chat-calc-row");row.append(element("span","","조건부 계산액"),element("strong","",formatNumber(calc.expected_amount)));node.append(row);}
    const labels={base:"순근무 기본분",overtime:"연장 가산분",night:"야간 가산분",holiday:"휴일 가산분",weekly_paid:"주휴분",other_paid:"유급휴일분"};
    (calc.rows || []).forEach(values=>{const row=element("div","chat-calc-row");const amount=calc.calc_type==="roster" && values.length===2 && Number.isFinite(Number(values[1])) ? formatNumber(Number(values[1])) : values.slice(1).join(" · ");row.append(element("span","",labels[values[0]] || String(values[0] || "")),element("strong","",amount));node.append(row);});
    if(calc.formula || calc.assumptions?.length){const details=element("details","");details.append(element("summary","","계산식·가정 보기"));if(calc.formula)details.append(element("p","",calc.formula));(calc.assumptions || []).forEach(v=>details.append(element("p","chat-note",v)));node.append(details);}
  });
  const missing=displayMissingInputs(result.missing_inputs || [],state.request?.review_id);
  if(missing.length){node.append(element("p","chat-followup",missing[0]));if(missing.length>1){const d=element("details","");d.append(element("summary","","나머지 확인 항목"));missing.slice(1).forEach(q=>d.append(element("p","",q)));node.append(d);}}
  const actions=element("div","chat-actions");
  for(const [kind,label] of [["evidence","근거 보기"],["law","법령 보기"]]){const b=element("button","",label);b.type="button";b.setAttribute("aria-controls","side-panel");b.setAttribute("aria-expanded","false");b.onclick=()=>openTurnPanel(turn,kind,b);actions.append(b);}node.append(actions);
  if(result.disclaimer)node.append(element("p","chat-note",result.disclaimer));
  state.sessionId=result.session_id || null;
  conversation.awaiting=!!(state.sessionId && missing.length);
  conversation.context=pending.fullQuestion;conversation.latest=node;
  if(!conversation.reading)node.scrollIntoView({block:"start",behavior:"smooth"});else $("new-answer").hidden=false;
}
// Replace only presentation; original upload, stream, preview and search helpers stay intact.
renderResult=function(result){renderTurn(result,conversation.pending);$("progress").hidden=true;$("results").hidden=false;};
async function sendChat(event){
  event.preventDefault();event.stopImmediatePropagation();
  if(state.busy || conversation.composing)return;
  const question=$("question").value.trim();if(!question)return;
  const composer=$("analysis-form");
  const composerTop=composer.getBoundingClientRect?.().top;
  const previous=conversation.context;
  const fullQuestion=previous && question.length<25 ? question+" (직전 질문: "+previous.slice(0,160)+")" : question;
  const node=element("section","chat-turn");node.append(element("div","chat-question",question));$("chat-turns").append(node);
  conversation.pending={question,fullQuestion,node};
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
    if(added){conversation.activeFiles=[];for(const file of state.selectedFiles){const uploaded=await uploadFile(file);state.uploaded.push(uploaded);conversation.activeFiles.push(uploaded);}}
    if(conversation.awaiting && !added){
      $("question").value="";
      renderResult(await api("/v1/analyze/"+encodeURIComponent(state.sessionId)+"/continue",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({answer:question})}));
    }else{
      const all=state.uploaded;let request;
      try{state.uploaded=conversation.activeFiles;request=makeRequest();}finally{state.uploaded=all;}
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
$("header-new").onclick=async()=>{if(state.busy)return;closeSide();await newQuestion();conversation.turns=[];conversation.activeFiles=[];conversation.context="";conversation.awaiting=false;clear($("chat-turns"));scrollArea.hidden=true;document.body.classList.remove("chat-started");$("new-answer").hidden=true;$("analyze-button").textContent="분석 시작";};
$("results-link").addEventListener("click",e=>{e.preventDefault();e.stopImmediatePropagation();if(conversation.latest)conversation.latest.scrollIntoView({block:"start"});else text("results-link-message","아직 분석 결과가 없습니다.");},true);
document.querySelector('a[href="#lookup"]').addEventListener("click",e=>{e.preventDefault();panelHeading("법령·판례 검색","직접 검색");document.body.classList.add("lookup-open");$("side-content").append($("lookup"));});
