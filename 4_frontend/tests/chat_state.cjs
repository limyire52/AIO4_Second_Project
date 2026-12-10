// Test answer ownership, safe text, panel replacement and follow-up state offline.
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),path=require('node:path');
class Element{
  constructor(tag='div'){this.tag=tag;this.children=[];this.dataset={};this.textContent='';this.value='';this.hidden=false;this.attrs={};this.classList={add(){},remove(){},toggle(){}};}
  append(...nodes){for(const node of nodes){if(node.parentNode)node.parentNode.children=node.parentNode.children.filter(n=>n!==node);node.parentNode=this;this.children.push(node);}}
  replaceChildren(...nodes){this.children=[];this.append(...nodes);}
  addEventListener(){} setAttribute(k,v){this.attrs[k]=v;} removeAttribute(k){delete this.attrs[k];}
  scrollIntoView(){} focus(){} get childElementCount(){return this.children.length;}
}
const fields=new Map();const get=id=>{if(!fields.has(id))fields.set(id,new Element());return fields.get(id);};
const document={getElementById:get,querySelector:s=>get(s),querySelectorAll:()=>[],createElement:t=>new Element(t),createTextNode:t=>Object.assign(new Element('text'),{textContent:t}),body:new Element(),addEventListener(){}};
const ctx=vm.createContext({document,Intl,URL,console,structuredClone});
const app=fs.readFileSync(path.join(__dirname,'../web/app.js'),'utf8');
vm.runInContext(app.slice(0,app.indexOf('\n$("analysis-form").addEventListener')),ctx);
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
