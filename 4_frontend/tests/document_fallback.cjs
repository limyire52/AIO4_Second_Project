const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
class Element {
  constructor(tag = 'div') { this.tag = tag; this.children = []; this.dataset = {}; this.textContent = ''; this.value = ''; this.classList = {toggle(){}, remove(){}}; this.handlers = {}; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  setAttribute() {}
  removeAttribute() {}
  addEventListener(event, fn) { this.handlers[event] = fn; }
  get childElementCount() { return this.children.length; }
}
const fields = new Map();
function get(id) { if (!fields.has(id)) fields.set(id, new Element()); return fields.get(id); }
const document = {getElementById: get, createElement: (tag) => new Element(tag), querySelectorAll: () => [], body: new Element()};
const text = node => String(node.textContent || '') + node.children.map(text).join(' ');
const context = vm.createContext({document, console, Intl, URL});
const code = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
vm.runInContext(code.slice(0, code.indexOf('// Initialize shared controls.')), context);
context.result = {answer: '법령 연결을 확인하지 못했습니다.', documents: [{file_id: 'test-file',
  read_summary: {text_locations: 2, total_locations: 2, fact_count: 1}, facts: [{field: 'monthly_salary', value: '2500000', unit: '원/월'}]}]};
const target = get('document-test');
vm.runInContext('renderDocuments(result.documents, document.getElementById("document-test"))', context);
assert.match(text(target), /2500000/);
context.result.documents[0].facts = [];
context.result.documents[0].read_summary.fact_count = 0;
vm.runInContext('renderDocuments(result.documents, document.getElementById("document-test"))', context);
assert.match(text(target), /문서 텍스트는 읽었지만/);
assert.doesNotMatch(text(target), /추출한 사실이 없습니다/);
context.files = [{file_id: 'test-file', filename: '이전 답변 문서.xlsx'}];
vm.runInContext('renderDocuments(result.documents, document.getElementById("document-test"), files)', context);
assert.match(text(target), /이전 답변 문서.xlsx/);
console.log('direct evidence-panel document rendering: passed');
