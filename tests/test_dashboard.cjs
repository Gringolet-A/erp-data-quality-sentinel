/* Minimal DOM harness. Exercises the shipped JavaScript without npm or a server.
   This is a functional smoke test, not a substitute for real-browser visual QA. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const html = fs.readFileSync(process.argv[2] || path.join(__dirname, '../docs/index.html'), 'utf8');
const payload = html.match(/<script id="sentinel-data" type="application\/json">([\s\S]*?)<\/script>/)[1];
const script = html.match(/<script>\s*([\s\S]*?)<\/script>/)[1];
class Element {
  constructor(tag = 'div') { this.tag = tag; this.children = []; this.textContent=''; this.value=''; this.style={}; this.events={}; this.disabled=false; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  addEventListener(event, fn) { this.events[event] = fn; }
  setAttribute(name, value) { this[name] = value; }
  trigger(event) { this.events[event]?.({key:'Enter',preventDefault(){}}); }
  click() { this.trigger('click'); }
  remove() { }
}
const elements = {};
const get = id => (elements[id] ??= new Element());
get('sentinel-data').textContent = payload;
const document = {getElementById:get, createElement:tag=>new Element(tag), createTextNode:text=>String(text), body:new Element('body')};
let download = null;
class CaptureBlob { constructor(parts,meta){ this.parts=parts; this.meta=meta; download=this; } }
const context = vm.createContext({document,Intl,URL:{createObjectURL:()=> 'blob:test',revokeObjectURL(){}},Blob:CaptureBlob,setTimeout:fn=>fn()});
vm.runInContext(script,context,{filename:'dashboard.js'});
const model=JSON.parse(payload);
assert.equal(get('metrics').children.length,4);
assert.equal(get('queue').children.length,Math.min(12,model.issues.length));
assert.equal(get('rulesTable').children.length,model.rules.length);
assert.match(get('resultCount').textContent, new RegExp(String(model.issues.length)));
get('severity').value='Critical';get('severity').trigger('change');
assert.equal(get('resultCount').textContent, model.issues.filter(x=>x.severity==='Critical').length+' of '+model.issues.length+' findings');
get('query').value='never-matches-49b1';get('query').trigger('input');
assert.equal(get('queue').children.length,0);assert.equal(get('export').disabled,true);
get('reset').click();assert.equal(get('queue').children.length,12);
get('next').click();assert.match(get('pageLabel').textContent,/Page 2/);
get('prev').click();assert.match(get('pageLabel').textContent,/Page 1/);
get('queue').children[1].click();assert.equal(get('queue').children[1]['aria-selected'],'true');
get('export').click();assert.ok(download.parts.join('').includes('rule_id,entity_id,line_id'));
assert.ok(download.parts.join('').includes(model.issues[0].entity_id));
console.log('PASS: embedded payload, controls, severity filter, search, clear, pagination, detail selection, CSV export');
