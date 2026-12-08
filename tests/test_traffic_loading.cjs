const fs = require('node:fs');
const assert = require('node:assert/strict');
const app = fs.readFileSync('frontend/app.js', 'utf8');
const start = app.indexOf('function fillPatterns(rid,a,calendarPromise){');
const end = app.indexOf('\nasync function renderExplore()', start);
assert.notEqual(start, -1, 'Traffic pattern loader must exist');
assert.notEqual(end, -1, 'Traffic page renderer must follow pattern loader');
const loader = app.slice(start, end);
assert.match(loader, /Promise\.allSettled\(\[renderStats\(\),renderCalendar\(\)\]\)/,
  'Activity calendar and all-time pattern summaries should load independently');
assert.match(loader, /const renderCalendar=\(\)=>calendarPromise/,
  'The early calendar request should be observed independently from all-time patterns');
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
assert.match(app, /calendarRefreshInterval=300000/,
  'Visible activity calendars should refresh every five minutes');
assert.match(app, /airspace-analytics-calendar-cache-v1:/,
  'Daily calendar aggregates should have a browser-local snapshot');
assert.match(app, /renderActivityCalendar\(saved\.series,selection,filters,'· cached · updating'\)/,
  'A saved monthly calendar should render before its refresh request finishes');
assert.match(app, /const calendarPromise=loadActivityCalendar\(rid,patternFilters\(\)\)/,
  'Start the month request before waiting for the primary Traffic chart');
const calendarStart=app.indexOf('const calendarPromise=loadActivityCalendar(rid,patternFilters())');
const chartStart=app.indexOf("const a=await api('/api/analytics',queryArgs())",calendarStart);
assert.ok(calendarStart>=0&&chartStart>calendarStart,
  'The month view request must start before the main chart request is awaited');
assert.match(loader, /localStorage\.setItem\(cacheKey,JSON\.stringify/,
  'Fresh aggregate values should replace the browser-local snapshot');
assert.match(app, /AirspaceCalendar\.render\(series,\{level:selection\.mode,year:selection\.year,month:selection\.month,metric:filters\.metric\}\)/,
  'Calendar rendering should use the selected Traffic metric');
assert.match(app, /table\.innerHTML=renderMonthRanking\(series,filters\.metric\)/,
  'Calendar table should reuse the month query and selected Traffic metric');
assert.match(app, /database is busy\|analysis is already running/,
  'The calendar should retry transient foreground database contention');
console.log('PASS: Traffic secondary panels load independently and isolate errors.');

