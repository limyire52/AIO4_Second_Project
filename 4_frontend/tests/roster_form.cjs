// Exercise the actual form serializer without a browser or external services.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
const code = fs.readFileSync(path.join(__dirname, '../web/app.js'), 'utf8');
const fields = new Map();
function field(id) {
  if (!fields.has(id)) fields.set(id, { value: '', checked: false, addEventListener() {},
    querySelectorAll() { return []; }, setAttribute() {}, classList: { toggle() {}, add() {}, remove() {} } });
  return fields.get(id);
}
// Load declarations only; the application's existing startup code follows newQuestion.
const end = code.indexOf('\n$("analysis-form").addEventListener');
assert.ok(end > 0);
const context = vm.createContext({ console, Intl, URL, document: {
  getElementById: field, querySelectorAll() { return []; }
}});
vm.runInContext(code.slice(0, end), context);

field('question').value = '가상가의 임금을 계산해줘';
field('reference-date').value = '2026-12-10';
vm.runInContext('state.selectedFiles = [{name: "roster.xlsx"}]', context);
assert.equal(vm.runInContext('makeRequest().payroll', context), null);
assert.equal(vm.runInContext('makeRequest().question', context), '가상가의 임금을 계산해줘');
const html = fs.readFileSync(path.join(__dirname, '../web/index.html'), 'utf8');
assert.doesNotMatch(html, /id="roster-options"|id="roster-result"|id="worker-name"/);
assert.doesNotMatch(code, /rosterSettings|is-roster|roster-result/);
console.log('question-only roster form: passed');
