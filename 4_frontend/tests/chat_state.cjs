// Test answer ownership, safe text, panel replacement and follow-up state offline.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
class Element{
  constructor(tag='div'){this.tag=tag;this.children=[];this.dataset={};this.textContent='';this.value='';this.hidden=false;this.attrs={};this.classList={add(){},remove(){},toggle(){}};}
  append(...nodes){for(const node of nodes){if(node.parentNode)node.parentNode.children=node.parentNode.children.filter(n=>n!==node);node.parentNode=this;this.children.push(node);}}
  replaceChildren(...nodes){this.children=[];this.append(...nodes);}
  addEventListener(){} setAttribute(k,v){this.attrs[k]=v;} removeAttribute(k){delete this.attrs[k];}
  scrollIntoView(){} focus(){} get childElementCount(){return this.children.length;}
}
const html=fs.readFileSync(path.join(__dirname,'../web/index.html'),'utf8');
const ids=new Set([...html.matchAll(/id="([^"]+)"/g)].map(m=>m[1]));
const fields=new Map();const get=id=>{assert.ok(ids.has(id) || ['.brand','a[href="#lookup"]'].includes(id), 'Missing HTML element: '+id);if(!fields.has(id))fields.set(id,new Element());return fields.get(id);};
const document={getElementById:get,querySelector:s=>get(s),querySelectorAll:()=>[],createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('text'),{textContent:t}),body:new Element(),addEventListener(){}};
const ctx=vm.createContext({document,Intl,URL,console,structuredClone});
const app=fs.readFileSync(path.join(__dirname,'../web/app.js'),'utf8');
vm.runInContext(app,ctx);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/chat.js'),'utf8'),ctx);
const text=n=>String(n.textContent||'')+n.children.map(text).join(' ');
ctx.result={answer:'<img src=x onerror=alert(1)> 실제 응답입니다.',session_id:'test',missing_inputs:['첫 질문','둘째 질문'],matched_issues:[{law_refs:[{verified:'verified',law:'법령 A',article:'제1조',summary:'설명 A',url:'https://www.law.go.kr'}]}]};
vm.runInContext('conversation.pending={question:"질문 A",fullQuestion:"질문 A",node:document.createElement("section")};renderResult(result)',ctx);
assert.match(text(vm.runInContext('conversation.pending.node',ctx)), /<img src=x/); // text, not HTML
assert.equal(vm.runInContext('conversation.awaiting',ctx),true);
ctx.result={answer:'새 답변입니다.',missing_inputs:[],matched_issues:[{law_refs:[{verified:'verified',law:'법령 B',article:'제2조',summary:'설명 B',url:'https://www.law.go.kr'}]}]};
vm.runInContext('conversation.pending={question:"질문 B",fullQuestion:"질문 B",node:document.createElement("section")};renderResult(result)',ctx);
assert.equal(vm.runInContext('conversation.awaiting',ctx),false);
assert.equal(vm.runInContext('conversation.turns.length',ctx),2);
vm.runInContext('openTurnPanel(conversation.turns[0],"law",null)',ctx);
assert.match(text(get('side-content')),/법령 A/);assert.doesNotMatch(text(get('side-content')),/법령 B/);
assert.equal(get('side-question').textContent,'질문 A');
vm.runInContext('openTurnPanel(conversation.turns[1],"law",null)',ctx);
assert.match(text(get('side-content')),/법령 B/);assert.doesNotMatch(text(get('side-content')),/법령 A/);
console.log('I-layout turn ownership, safe text, panel replacement and follow-up: passed');

ctx.result={answer:'문서 계산 결과입니다.',documents:[{file_id:'f1',facts:[{field:'hourly_wage',value:12000}]}],calculations:[{calc_type:'roster',expected_amount:18000,rows:[['overtime','18000']]}]};
vm.runInContext('conversation.activeFiles=[{file_id:"f1",filename:"근무표.xlsx"}];conversation.pending={question:"계산",fullQuestion:"계산",node:document.createElement("section")};renderResult(result);openTurnPanel(conversation.turns[2],"evidence",null)',ctx);
assert.match(text(get('side-content')),/12000/);
assert.match(text(get('side-content')),/근무표.xlsx/);
assert.match(text(vm.runInContext('conversation.pending.node',ctx)),/연장 가산분.*18,000/);
assert.doesNotMatch(html,/id="(?:results|document-list|followup-form|progress-confirm|results-link)"/);
console.log('full startup with real HTML IDs, direct evidence and chat calculation: passed');
const calls=[];
ctx.FormData=class {append(){}};
ctx.TextDecoder=TextDecoder;
ctx.fetch=async (url,options={})=>{
  calls.push({url,options});
  if(url==='/v1/files')return {ok:true,json:async()=>({status:'success',file_id:'uploaded',access_token:'test-token',masked:true,filename:'근무표.xlsx'})};
  if(url==='/v1/analyze/stream'){
    const bytes=new TextEncoder().encode(JSON.stringify({type:'result',data:{answer:'첫 분석입니다.',session_id:'followup-session',missing_inputs:['시급을 알려주세요.']}})+'\n');
    let read=false;
    return {ok:true,body:{getReader:()=>({read:async()=>read?{done:true}:(read=true,{done:false,value:bytes}),releaseLock(){}})}};
  }
  if(url.endsWith('/continue'))return {ok:true,json:async()=>({answer:'추가 답변을 반영했습니다.',missing_inputs:[]})};
  if(url.startsWith('/v1/laws/'))return {ok:true,json:async()=>({status:'success',data:{articles:[{law:'검색 법령',article:'제1조'}]}})};
  if(url.startsWith('/v1/precedents'))return {ok:true,json:async()=>({status:'empty',data:{}})};
  if(options.method==='DELETE')return {ok:true,json:async()=>({status:'success'})};
  throw new Error('Unexpected request '+url);
};
const event={preventDefault(){},stopImmediatePropagation(){}};
ctx.event=event;
(async()=>{
  vm.runInContext('conversation.awaiting=false;conversation.context="";conversation.activeFiles=[];state.uploaded=[];state.selectedFiles=[{name:"근무표.xlsx",size:100}];',ctx);
  get('question').value='근무표를 분석해줘';
  await vm.runInContext('sendChat(event)',ctx);
  assert.equal(vm.runInContext('conversation.awaiting',ctx),true);
  assert.equal(vm.runInContext('state.busy',ctx),false);
  const request=JSON.parse(calls.find(c=>c.url==='/v1/analyze/stream').options.body);
  assert.deepEqual(request.file_ids,['uploaded']);
  assert.equal(request.file_access_tokens.uploaded,'test-token');
  get('question').value='시급 12,000원';
  await vm.runInContext('sendChat(event)',ctx);
  assert.equal(vm.runInContext('conversation.awaiting',ctx),false);
  assert.equal(calls.filter(c=>c.url==='/v1/files').length,1);
  assert.equal(JSON.parse(calls.find(c=>c.url.endsWith('/continue')).options.body).answer,'시급 12,000원');
  get('lookup-form').querySelector=()=>new Element('button');
  get('lookup-query').value='근로시간';
  await vm.runInContext('lookup(event)',ctx);
  assert.match(text(get('lookup-laws')),/검색 법령/);
  assert.match(text(get('lookup-cases')),/조회 결과가 없습니다/);
  const originalFetch=ctx.fetch;
  ctx.URL.createObjectURL=()=> 'blob:test-preview';
  ctx.URL.revokeObjectURL=()=>{};
  ctx.fetch=async(url,options)=>{
    if(url==='/v1/files/uploaded/pages/1'){
      assert.equal(options.headers['X-M1-File-Token'],'test-token');
      return {ok:true,blob:async()=>({})};
    }
    return originalFetch(url,options);
  };
  await vm.runInContext('openPreview("uploaded",1)',ctx);
  assert.equal(get('preview-image').src,'blob:test-preview');
  assert.equal(get('preview-stage').hidden,false);
  vm.runInContext('clearPreview()',ctx);
  assert.equal(get('preview-stage').hidden,true);
  const turnCount=vm.runInContext('conversation.turns.length',ctx);
  ctx.fetch=async()=>{throw new Error('Test connection failure');};
  get('question').value='실패 경로 확인';
  await vm.runInContext('sendChat(event)',ctx);
  assert.equal(vm.runInContext('state.busy',ctx),false);
  assert.equal(vm.runInContext('conversation.turns.length',ctx),turnCount);
  assert.equal(get('question').value,'실패 경로 확인');
  assert.match(text(get('chat-turns')),/분석을 완료하지 못했습니다/);
  ctx.fetch=originalFetch;
  get('analysis-form').reset=()=>{};
  await get('header-new').onclick();
  assert.equal(vm.runInContext('conversation.turns.length',ctx),0);
  assert.equal(vm.runInContext('state.uploaded.length',ctx),0);
  assert.equal(calls.find(c=>c.options.method==='DELETE').options.headers['X-M1-File-Token'],'test-token');
  assert.equal(get('chat-scroll').hidden,true);
  console.log('upload, stream, follow-up, lookup, protected preview, failure recovery and cleanup: passed');
})().catch(error=>{console.error(error);process.exitCode=1;});
