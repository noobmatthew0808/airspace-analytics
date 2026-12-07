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
assert.match(app, /airspace-analytics-patterns-cache-v1:/,
  'All-time traffic pattern aggregates should have a browser-local snapshot');
assert.match(app, /restorePatternSnapshot\(patternFilters\(\)\)/,
  'Saved all-time graphs should render before analytics requests finish');
assert.match(loader, /all\._cache_stale===true/,
  'A stale backend snapshot should remain visible while a refresh runs');
assert.match(app, /patternRefreshInterval=300000/,
  'Visible Traffic patterns should refresh every five minutes');
assert.match(loader, /localStorage\.setItem\(cacheKey,JSON\.stringify/,
  'Fresh aggregate values should replace the browser-local snapshot');
assert.match(loader, /AirspaceCalendar\.render\(response\.series,\{level:mode,year,month,metric:filters\.metric\}\)/,
  'Calendar rendering should use the selected Traffic metric');
assert.match(loader, /renderMonthRanking\(response\.series,filters\.metric\)/,
  'Calendar day rankings should use the selected Traffic metric');
assert.match(loader, /database is busy\|analysis is already running/,
  'The calendar should retry transient foreground database contention');
console.log('PASS: Traffic secondary panels load independently and isolate errors.');
