const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
class Element{
  constructor(tag='div'){this.tag=tag;this.children=[];this.textContent='';this.value='';this.hidden=false;this.attrs={};this.style={};this.classList={add(){},remove(){},toggle(){}};}
  append(...nodes){for(const node of nodes){node.parentNode=this;this.children.push(node);}}
  replaceChildren(...nodes){this.children=[];this.append(...nodes);}
  addEventListener(){}setAttribute(k,v){this.attrs[k]=v;}removeAttribute(k){delete this.attrs[k];}
  scrollIntoView(){}focus(){}get childElementCount(){return this.children.length;}
}
const root=path.join(__dirname,'../web');
const html=fs.readFileSync(path.join(root,'index.html'),'utf8');
assert.match(html,/payslip_review_v2\.js/);
const ids=new Set([...html.matchAll(/id="([^"]+)"/g)].map(match=>match[1]));
const fields=new Map();const get=id=>{assert.ok(ids.has(id)||id==='.brand'||id==='a[href="#lookup"]');if(!fields.has(id))fields.set(id,new Element());return fields.get(id);};
const document={getElementById:get,querySelector:get,querySelectorAll:()=>[],createElement:tag=>new Element(tag),createTextNode:value=>Object.assign(new Element('text'),{textContent:value}),body:new Element(),addEventListener(){}};
const ctx=vm.createContext({document,Intl,URL,console,structuredClone});
for(const filename of ['app.js','chat.js','payslip_review_v2.js'])vm.runInContext(fs.readFileSync(path.join(root,filename),'utf8'),ctx);
const content=node=>String(node.textContent||'')+' '+node.children.map(content).join(' ');
const result={answer:'법 위반 소지 1건, 확인 필요 1건이 있습니다.',payslip_review_v2:{headline:'법 위반 소지 1건, 확인 필요 1건이 있습니다.',items:{'지급':[{'항목':'기본급','금액':2750000,'비과세':false}],'공제':[{'항목':'건강보험','금액':90390}],'지급액계':2750000,'공제액계':90390,'실지급액':2659610},rows:[{'구분':'위반','항목':'통상시급','명세서값':'10,030원','기준값':'13,158원','판단':'기준보다 낮음','근거법령':'근로기준법 제56조','차액':3128},{'구분':'적정','항목':'합계 계산','명세서값':'일치','기준값':'일치','판단':'문제 없음','근거법령':''}],warning:null,follow_up:'식대가 동일하게 지급되나요?',details:{estimated_shortage:60994,evidence:[{file_id:'f',page:1,raw_text:'기본급 2,750,000원'}],laws:[],formulas:[]},final_note:'이 결과는 참고용입니다.'}};
const node=new Element('section');
vm.runInContext('renderTurn',ctx)(result,{question:'명세서 검토',fullQuestion:'명세서 검토',node});
assert.match(content(node),/법 위반 소지 1건/);
assert.match(content(node),/통상시급.*10,030원.*13,158원/);
assert.match(content(node),/기본급.*2,750,000원.*건강보험.*90,390원/);
assert.match(content(node),/60,994원/);
assert.match(content(node),/🔴 위반/);
assert.equal(vm.runInContext('conversation.turns.length',ctx),1);
const partial=new Element('section');
const partialResult=structuredClone(result);
partialResult.payslip_review_v2.headline='급여명세서에서 지급 1개·공제 0개 항목을 읽었고, 합계 확인이 필요합니다.';
partialResult.payslip_review_v2.items['공제']=[];
partialResult.payslip_review_v2.warning='명세서 일부를 정확히 읽지 못했습니다(공제 항목 합계).';
vm.runInContext('renderTurn',ctx)(partialResult,{question:'이거 보고 항목 확인해줘',fullQuestion:'이거 보고 항목 확인해줘',node:partial});
assert.match(content(partial),/기본급.*2,750,000원/);
assert.match(content(partial),/공제 항목은 확인되지 않았습니다/);
const summary=new Element('section');
const summaryResult=structuredClone(result);
summaryResult.payslip_review_v2.summary_only=true;
summaryResult.payslip_review_v2.headline='급여명세서의 지급·공제 항목을 정리했습니다.';
vm.runInContext('renderTurn',ctx)(summaryResult,{question:'항목별로 표로 정리해줘',fullQuestion:'항목별로 표로 정리해줘',node:summary});
const tables=summary.children.flatMap(child=>child.children).filter(child=>child.tag==='table');
assert.equal(tables.length,2);
assert.deepEqual(tables.map(table=>table.attrs['aria-label']),['지급 항목별 금액','공제 항목별 금액']);
assert.match(content(summary),/기본급.*2,750,000원.*건강보험.*90,390원/);
assert.doesNotMatch(content(summary),/통상시급|명세서 정정을 회사에 요청/);
assert.match(fs.readFileSync(path.join(root,'chat.css'),'utf8'),/\.payslip-review-table\s*\{/);
const old=new Element('section');
vm.runInContext('renderTurn',ctx)({answer:'기존 답변입니다.'},{question:'기존',fullQuestion:'기존',node:old});
assert.match(content(old),/기존 답변/);
console.log('payslip renderer and unchanged fallback: passed');
