const fs = require('node:fs');
const assert = require('node:assert/strict');
const app = fs.readFileSync('frontend/app.js', 'utf8');
const start = app.indexOf('async function fillPatterns(rid,a,calendarPromise){');
const end = app.indexOf('\nfunction renderTrafficAnalytics', start);
assert.notEqual(start, -1, 'Traffic pattern loader must exist');
assert.notEqual(end, -1, 'Traffic chart renderer must follow the pattern loader');
const loader = app.slice(start, end);
assert.match(loader, /const calendarResult=await Promise\.allSettled\(\[renderCalendar\(\)\]\)/,
  'Calendar refresh should run in its own protected request');
assert.match(loader, /const statsResult=await Promise\.allSettled\(\[renderStats\(\)\]\)/,
  'Weekday/hour refresh should still run if the calendar request fails');
assert.match(loader, /statsResult\[0\]\.status==='rejected'/,
  'Pattern errors should be isolated to weekday/hour panels');
assert.match(loader, /calendarResult\[0\]\.status==='rejected'/,
  'Calendar errors should be isolated to the calendar panel');
assert.match(app, /airspace-analytics-patterns-cache-v1:/,
  'All-time weekday/hour aggregates should retain their browser snapshot');
assert.match(app, /restorePatternSnapshot\(trafficFilters\)/,
  'Saved weekday/hour graphs should render before network refresh');
assert.match(loader, /all\._cache_stale===true/,
  'A stale backend pattern snapshot should remain visible while refreshing');
assert.match(app, /patternRefreshInterval=300000/,
  'Visible weekday/hour patterns should refresh every five minutes');
assert.match(app, /calendarRefreshInterval=300000/,
  'Visible activity calendars should refresh every five minutes');
assert.match(app, /trafficSnapshotPrefix='airspace-analytics-traffic-cache-v1:'/,
  'The main chart should have a browser-local last-known-good snapshot');
assert.match(app, /restoreTrafficAnalyticsSnapshot\(queryArgs\(\)\)/,
  'The main chart snapshot should render before requesting fresh analytics');
assert.match(app, /analyticsRefreshInterval=300000/,
  'The main chart should refresh every five minutes');
assert.match(app, /scheduleAnalyticsRefresh\(rid,a\._cache_stale===true\?30000:analyticsRefreshInterval\)/,
  'Stale chart results should be retried promptly until fresh data is available');
assert.match(app, /if\(!stale\)try\{localStorage\.setItem\(cacheKey/,
  'An older stale calendar response must not overwrite a newer browser snapshot');
const pageStart = app.indexOf('async function renderExplore(){');
const pageEnd = app.indexOf('\nfunction renderWeekBars', pageStart);
assert.ok(pageStart >= 0 && pageEnd > pageStart, 'Traffic page renderer must exist');
const page = app.slice(pageStart, pageEnd);
assert.match(page, /loadTrafficAnalytics\(rid,savedTraffic\)\.finally/,
  'Calendar and pattern refreshes must run even when the main chart request fails');
assert.ok(page.indexOf('loadTrafficAnalytics(rid,savedTraffic)') < page.indexOf('loadActivityCalendar(rid,trafficFilters)'),
  'The initial main chart read should be allowed to complete before uncached secondary reads');
assert.match(page, /fillPatterns\(rid,null,calendarPromise\)/,
  'Weekday/hour panels must be started independently of main chart success');
assert.match(app, /airspace-analytics-calendar-cache-v1:/,
  'Activity calendar should retain its browser-local snapshot');
assert.match(app, /renderActivityCalendar\(saved\.series,selection,filters,'· cached · updating'\)/,
  'A saved monthly calendar should render immediately');
assert.match(app, /AirspaceCalendar\.render\(series,\{level:selection\.mode,year:selection\.year,month:selection\.month,metric:filters\.metric\}\)/,
  'Calendar rendering should use the selected Traffic metric');
assert.match(app, /table\.innerHTML=renderMonthRanking\(series,filters\.metric\)/,
  'Calendar ranking should reuse the selected Traffic metric');
assert.match(app, /database is busy\|analysis is already running/,
  'Calendar should continue retrying transient database contention');
console.log('PASS: Traffic snapshots render immediately and all panels revalidate independently.');
