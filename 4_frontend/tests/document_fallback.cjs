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
vm.runInContext(code.slice(0, code.indexOf('\n$("analysis-form").addEventListener')), context);
context.result = {answer: '법령 연결을 확인하지 못했습니다.', documents: [{file_id: 'test-file',
  read_summary: {text_locations: 2, total_locations: 2, fact_count: 1}, facts: [{field: 'monthly_salary', value: '2500000', unit: '원/월'}]}]};
vm.runInContext('renderIssueWorkspace(result)', context);
assert.match(text(get('evidence-list')), /문서 판독 결과/);
assert.match(text(get('evidence-list')), /2500000/);
context.result.documents[0].facts = [];
context.result.documents[0].read_summary.fact_count = 0;
vm.runInContext('renderDocuments(result.documents)', context);
assert.match(text(get('document-list')), /문서 텍스트는 읽었지만/);
assert.doesNotMatch(text(get('document-list')), /추출한 사실이 없습니다/);
context.linked = {documents: [], matched_issues: [{issue_id: 1, title: '근로시간',
  assessment: {status: 'needs_review', label: '원본 확인 필요', reason: '근로시간을 대조하세요.'},
  law_refs: [{law: '근로기준법', article: '제50조', verified: 'verified', url: 'https://www.law.go.kr/법령/근로기준법/제50조'}],
  document_evidence: [{file_id: 'test-file', page: 1, field: 'work_hours', raw_text: '근무시간 09:00~18:00'}]}]};
vm.runInContext('renderIssueWorkspace(linked)', context);
function find(node, predicate) { if (predicate(node)) return node; for (const c of node.children) { const found = find(c, predicate); if (found) return found; } }
find(get('summary-list'), n => n.tag === 'button' && n.textContent === '관련법령 보기').handlers.click();
assert.match(text(get('law-ref-list')), /근로기준법 제50조/);
find(get('summary-list'), n => n.tag === 'button' && n.textContent === '근거 보기').handlers.click();
assert.match(text(get('evidence-list')), /09:00~18:00/);

context.calc = {calc_type:'roster', rows:[['base','96000'], ['overtime','18000'], ['night','12000'], ['holiday','60000']]};
vm.runInContext('appendCalculationRows(document.getElementById("calc-test"), calc)', context);
assert.match(text(get('calc-test')), /연장 가산분.*18,000/);
assert.match(text(get('calc-test')), /야간 가산분.*12,000/);
assert.match(text(get('calc-test')), /휴일 가산분.*60,000/);
console.log('document and integrated payroll rendering: passed');
