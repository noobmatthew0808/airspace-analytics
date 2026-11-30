'use strict';
const fs=require('node:fs');
const assert=require('node:assert/strict');
const path=require('node:path');
const js=fs.readFileSync(path.join(__dirname,'../frontend/app.js'),'utf8');
const begin=js.indexOf('// Suggestions use existing read-only daily analytics;');
const end=js.indexOf('let excludedEditorExpanded=false;',begin);
assert(begin>=0&&end>begin,'Suggestion logic must be isolated and testable');
const suggest=new Function(js.slice(begin,end)+';return suggestedAverageExclusions;')();
const dates=Array.from({length:44},(_,i)=>{
 const d=new Date(Date.UTC(2026,7,15+i));
 return d.toISOString().slice(0,10);
});
const low=dates[40],first=dates[0],today='2026-10-01';
const visits=dates.map(key=>({key,value:key===low?20:100,has_data:true}));
const observations=dates.map(key=>({key,value:key===low?200:1000,has_data:true}));
const run=(v=visits,o=observations,excluded=[])=>suggest(v,o,first,today,excluded);
const result=run();
assert.equal(result.length,1,'Only genuinely corroborated low days should appear');
assert.equal(result[0].date,low);
assert.equal(result[0].visitDrop,80);
assert.equal(result[0].observationDrop,80);
assert(result[0].comparisonDays>=3);
assert.equal(result[0].sameWeekday,true,'Prefer weekday-matched baseline when possible');
assert.equal(run(visits,observations,[low]).length,0,'Never recommend dates already excluded');
assert.equal(run(visits,observations.map(x=>x.key===low?{...x,value:800}:x)).length,0,
 'Low visits without unusually low observations are insufficient evidence');
assert.equal(run(visits,observations.map(x=>x.key===low?{...x,has_data:false}:x)).length,0,
 'Missing observation data must not be treated as zero');
assert.equal(run(visits.map(x=>x.key===low?{...x,has_data:false}:x)).length,0,
 'Missing visit data must not be treated as zero');
assert.equal(suggest(visits,observations,low,today).length,0,
 'Never flag the first potentially partial day');
assert.equal(suggest(visits,observations,first,low).length,0,
 'Never flag the current incomplete UK day');
assert.equal(suggest(visits.slice(0,7),observations.slice(0,7),first,today).length,0,
 'Do not guess from less than a week of earlier recorded days');
assert(js.includes('data-suggest-exclude='),'Add button must be rendered');
assert(js.includes("writeShared({action:'add_day',day})"),
 'Only the user-selected Add handler should mutate excluded days');
assert(js.includes("excludedFold.addEventListener('toggle'"),'Suggestions load only on opening exclusions');
assert(js.includes("metric_typical")&&js.includes("reviewMetrics"),
 'Stats must compare all three real metrics');
console.log('Suggested excluded days: 12 deterministic browser checks passed.');

assert(js.includes("const coverage=await exclusionCoverageRequest()"));

const {coverageSuggestions:coverage,exclusionAssessment,savedExclusionAssessment}=new Function(js.slice(begin,end)+';return {coverageSuggestions,exclusionAssessment,savedExclusionAssessment};')();
const row=(date,pct,gap,extra={})=>({date,coverage:pct,longest_gap:gap,...extra});
const rows=[row('2026-11-10',100,0),row('2026-11-11',83.33,240),row('2026-11-12',0,1440),row('2026-11-13',98,60),row('2026-11-14',null,null),row('2026-11-15',20,400,{first_day:true}),row('2026-11-16',20,400,{partial:true})];
assert.deepEqual(coverage(rows).map(x=>x.date),['2026-11-12','2026-11-15','2026-11-11','2026-11-13']);
assert.deepEqual(coverage(rows,['2026-11-12']).map(x=>x.date),['2026-11-15','2026-11-11','2026-11-13']);
assert.equal(coverage(rows,[],[{date:'2026-11-10'}]).at(-1).level,'Review low traffic');
assert.equal(coverage([row('2026-11-18',100,0,{typical:100,observations:50})])[0].level,'Review low traffic');
assert(js.includes('data-coverage-day')&&js.includes('Combined hourly activity')&&js.includes('exclusion-coverage'));

assert.equal(coverage([row('2026-11-19',92,30,{traffic_weighted_missing:18})])[0].level,'Recommend exclusion');
assert.equal(coverage([row('2026-11-20',96,15,{traffic_weighted_missing:6})])[0].level,'Review coverage');
assert.equal(coverage([row('2026-11-21',100,0,{traffic_weighted_missing:0})]).length,0);

const manuallySaved=[row('2026-11-09',21.9,1124,{first_day:true}),row('2026-11-17',84.1,181),row('2026-11-18',100,0,{typical:100,observations:100}),row('2026-11-19',null,null)];
const cache={coverage:{days:manuallySaved},trafficInputs:{visits:[],observations:[],first:'2026-11-09',today:'2026-11-30',bad:[]}};
const excluded=manuallySaved.map(x=>x.date);
assert.equal(coverage(manuallySaved,excluded).length,0);
for(const day of excluded.slice(0,2)){
 const assessment=savedExclusionAssessment(day,cache,excluded);
 assert.equal(assessment.level,'Recommend exclusion');
 assert.equal(assessment.level,coverage(manuallySaved,excluded.filter(d=>d!==day))[0].level);
 assert(assessment.reasons.some(r=>r.includes('below 85')));
}
assert.equal(savedExclusionAssessment(excluded[2],cache,excluded).level,'No flag');
assert.equal(savedExclusionAssessment(excluded[3],cache,excluded).level,'Assessment incomplete');
assert.equal(savedExclusionAssessment('2025-01-01',cache,excluded).level,'Not assessed');
assert.equal(savedExclusionAssessment(excluded[2],{...cache,trafficInputs:null},excluded).level,'Assessment incomplete');
assert.equal(exclusionAssessment(row('2026-11-13',98,60)).level,'Review coverage');
assert.equal(exclusionAssessment(row('2026-11-13',100,0,{partial:true})).level,'Not assessed');
const trafficCache={coverage:{days:[row(low,100,0)]},trafficInputs:{visits,observations,first,today,bad:[]}};
assert.equal(savedExclusionAssessment(low,trafficCache,[low]).level,'Review low traffic');
assert(js.includes('data-exclusion-assessment')&&js.includes('Would recommend exclusion')&&js.includes('Would not flag'));

const combined=new Function(js.slice(begin,end)+';return combinedActivity;')();
assert.equal(combined({flights:50,aircraft:50,observations:50000},{flights:100,aircraft:100,observations:100000}),50);
assert.equal(combined({flights:50,aircraft:50},{flights:100,aircraft:100,observations:100000}),null);
assert.equal(exclusionAssessment(row('2026-11-20',100,0,{flights:60,aircraft:60,observations:100,metric_typical:{flights:100,aircraft:100,observations:100}})).level,'Review low traffic');
assert.equal(exclusionAssessment(row('2026-11-20',100,0,{flights:100,aircraft:100,observations:20,metric_typical:{flights:100,aircraft:100,observations:100}})).level,'No flag');
assert(js.includes('data-keep-day')&&js.includes('data-review-day')&&js.includes('kept_days')&&js.includes('syncExclusionPanel'));

const ranked=coverage([row('2026-11-20',86,24),row('2026-11-17',84.1,181),row('2026-11-09',21.9,1124,{first_day:true}),row('2026-11-21',100,0,{flights:40,aircraft:40,observations:40,metric_typical:{flights:100,aircraft:100,observations:100}})]);
assert.deepEqual(ranked.map(x=>x.date),['2026-11-09','2026-11-17','2026-11-20','2026-11-21']);
assert(ranked[0].score>ranked[1].score&&ranked[1].score>ranked[2].score&&ranked[2].score>ranked[3].score);
assert(ranked.every(x=>x.score>=0&&x.score<=100));
assert.equal(savedExclusionAssessment(excluded[0],cache,excluded).score,exclusionAssessment(manuallySaved[0]).score);
assert.equal(exclusionAssessment(row('2026-11-20',100,0)).score,0);
assert(js.includes('Exclusion priority')&&js.includes('not a probability'));

// Graph view changes must not affect the combined assessment or request new data.
const graphCode=js.slice(begin,end)+';return {coverageMarkup,exclusionHourlyProfile,bindExclusionMetricControls};';
const graphTarget={innerHTML:''};
const buttons=['combined','flights','aircraft','observations'].map(metric=>({dataset:{exclusionMetric:metric},classList:{toggle(){}},setAttribute(k,v){this[k]=v}}));
const ui=new Function('esc','fmt','$','$$',graphCode)(String,String,()=>graphTarget,()=>buttons);
const graphRow={date:'2026-11-14',coverage:90,expected:1440,recorded:1296,longest_gap:24,flights:200,aircraft:100,observations:10000,metric_typical:{flights:200,aircraft:100,observations:10000},hours:[{label:'00:00 GMT',recorded:30,expected:60,flights:10,aircraft:5,observations:500,metric_typical:{flights:20,aircraft:10,observations:1000}},{label:'01:00 GMT',recorded:60,expected:60,flights:20,aircraft:10,observations:1000,metric_typical:{flights:20,aircraft:10,observations:1000}}]};
const html=ui.coverageMarkup(graphRow,true);
for(const metric of ['combined','flights','aircraft','observations'])assert(html.includes('data-exclusion-metric="'+metric+'"'));
assert(!ui.coverageMarkup(graphRow,true,true).includes('exclusion-metric-table'));
ui.bindExclusionMetricControls({},graphRow);
for(const [i,label] of ['Combined hourly activity','Hourly Visits','Hourly Aircraft','Hourly Samples'].entries()){buttons[i].onclick();assert(graphTarget.innerHTML.includes(label));assert(graphTarget.innerHTML.includes('exclusion-hour-typical'));assert.equal(buttons[i]['aria-pressed'],'true');assert.equal(buttons.filter(b=>b['aria-pressed']==='true').length,1)}
const missing=ui.exclusionHourlyProfile({...graphRow,hours:[{label:'00:00 GMT',flights:0}]},'flights');assert(missing.includes('No typical baseline'));assert(!missing.includes('class="exclusion-hour-typical"'));
