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
field('worker-name').value = '가상가';
field('roster-wage').value = '12000';
field('roster-type').value = 'planned';
field('roster-premium').value = 'yes';
field('roster-weekly').value = '2026-12-14=8\n2026-12-21=4';
field('roster-holidays').value = '2026-12-20, 2026-12-25';
field('roster-paid').value = '8';
for (const id of ['roster-confirm', 'roster-holiday-confirm', 'roster-paid-confirm']) field(id).checked = true;
const settings = JSON.parse(vm.runInContext('JSON.stringify(rosterSettings())', context));
assert.equal(settings.worker_name, '가상가');
assert.equal(settings.hourly_wage, '12000');
assert.deepEqual(settings.weekly_paid_hours, { '2026-12-14': '8', '2026-12-21': '4' });
assert.deepEqual(settings.holiday_dates, ['2026-12-20', '2026-12-25']);
assert.equal(settings.premium_applies, true);
field('roster-weekly').value = '2026-12-14=8\n2026-12-14=8';
assert.throws(() => vm.runInContext('rosterSettings()', context));
field('roster-weekly').value = '';
field('roster-premium').value = '';
assert.equal(vm.runInContext('rosterSettings().premium_applies', context), null);
console.log('roster form serialization: passed');
