const fs = require('node:fs');
const assert = require('node:assert/strict');
const app = fs.readFileSync('frontend/app.js', 'utf8');
const start = app.indexOf('function fillPatterns(rid,a){');
const end = app.indexOf('\nasync function renderExplore()', start);
assert.notEqual(start, -1, 'Traffic pattern loader must exist');
assert.notEqual(end, -1, 'Traffic page renderer must follow pattern loader');
const loader = app.slice(start, end);
assert.match(loader, /Promise\.allSettled\(\[renderStats\(\),renderCalendar\(\)\]\)/,
  'Activity calendar and all-time pattern summaries should load independently');
assert.doesNotMatch(loader, /await renderStats\(\);await renderCalendar\(\)/,
  'A slow all-time summary must not prevent the calendar request from starting');
assert.match(loader, /results\[0\]\.status==='rejected'/,
  'Pattern errors should be isolated to weekday/hour panels');
assert.match(loader, /results\[1\]\.status==='rejected'/,
  'Calendar errors should be isolated to the calendar panel');
console.log('PASS: Traffic secondary panels load independently and isolate errors.');
