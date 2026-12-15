const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Element {
  constructor(tag) {
    this.tag = tag; this.children = []; this.dataset = {}; this.attributes = {}; this.events = {}; this.style = {};
    this.classList = {add: (...names) => this.className = [this.className, ...names].filter(Boolean).join(' '), toggle() {}};
  }
  setAttribute(key, value) { this.attributes[key] = value; if (key === 'class') this.className = value; }
  get textContent() { return (this.text || '') + this.children.map(c => c.textContent).join(''); }
  set textContent(value) { this.text = String(value); this.children = []; }
  set innerHTML(value) {
    this.children = []; this.text = value.replace(/<[^>]*>/g, '');
    if (value.includes('class="ptag')) {
      this.text = ''; this.children = ['ptag', 'pname', 'meta', 'what', 'levels', 'stats'].map(name => {
        const child = new Element('div'); child.className = name; return child;
      });
    }
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.text = ''; this.children = children; }
  addEventListener(name, callback) { this.events[name] = callback; }
  querySelector(selector) {
    const classes = selector.split('.').filter(Boolean);
    return this.children.find(c => classes.every(name => (c.className || '').split(' ').includes(name)))
      || this.children.map(c => c.querySelector(selector)).find(Boolean) || null;
  }
}
function page(hash = '', phone = false, full = false) {
  const nodes = Object.fromEntries(['map', 'content', 'floor-overview', 'audience'].map(id => [id, new Element('div')]));
  const camera = [];
  const context = vm.createContext({requestAnimationFrame: f => f(), URLSearchParams, location: {hash, href: 'https://example.test/' + hash},
    window: {matchMedia: () => ({matches: phone, addEventListener() {}}), addEventListener() {}},
    document: {getElementById: id => nodes[id] || (nodes[id] = new Element("div")), createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), querySelectorAll: () => [], querySelector: () => new Element("div")},
    Pulse: {shell: async () => {}, masonry() {}, poll: fn => { context.polled = fn; }, ago: () => '4 hours ago', viewport: () => ({k: 1, setHome: r => camera.push({home:r}), touch() {}, frameRect: (r,animate) => camera.push({frame:r,animate})}), copyLink: () => new Element('button'), linkURL: values => {
      const params = new URLSearchParams(Object.entries(values).filter(([,v]) => v != null && v !== ''));
      return 'https://example.test/#' + params;
    }},
  });
  const source = readFileSync(path.join(__dirname, '../../../web/printers.js'), 'utf8');
  vm.runInContext(full ? source : source.split('document.getElementById("floors").addEventListener')[0], context);
  const run = source => vm.runInContext(source, context);
  run(`state.status = {access:{audiences:["public","staff"]},floors: [1,2,3,4].map(i => ({id:String(i),name:'Floor '+i,width:2000,height:1000,plan:'plan.svg'})),
    printers: [{id:'printer-a',name:'Library printer',model:'Example printer',audience:'students',floor:'2',room:'R201',location:'R201',x:500,y:400,state:'ready',queues:['private-release-route']},
      {id:'printer-b',name:'Second printer',model:'Example printer',audience:'public',floor:'2',room:'R201',location:'R201',x:500,y:400,state:'attention',detail:'Paper jam'},
      {id:'other',name:'Remote printer',model:'Example printer',audience:'public',floor:null,room:'Remote',location:'Remote',state:'unknown'}]};`);
  return {run,nodes,camera};
}
test('empty and legacy audience links become the public overview on desktop and phone', () => {
  for (const phone of [false,true]) for (const hash of ['', '#view=map&audience=students']) {
    const {run} = page(hash, phone); run('readView()');
    assert.equal(run('state.audience'), 'public'); assert.equal(run('state.floor'), null); assert.equal(run('state.mode'), 'map');
    assert.equal(run('printerURL()'), 'https://example.test/#view=map&audience=public');
  }
});
test('explicit floor and staff/all links retain their scope', () => {
  for (const audience of ['staff','all']) {
    const {run} = page('#view=list&floor=2&audience='+audience); run('readView()');
    assert.equal(run('state.mode'), 'list'); assert.equal(run('state.floor'), '2'); assert.equal(run('state.audience'), audience);
  }
});
test('all plans remain in one world as floor selection zooms, pans and toggles off', () => {
  const {run,nodes,camera} = page();
  run('renderCampus()');
  assert.equal(nodes.content.children.length, 4);
  assert.match(nodes.content.children[1].textContent, /1 of 2 ready/);
  assert.match(nodes['floor-overview'].textContent, /Remote/);
  run('render = () => renderCampus(); recordView = () => {}; setFloor("1")');
  assert.equal(run('state.floor'), '1'); assert.equal(nodes.content.children.length, 4);
  const first = camera.at(-1); assert.equal(first.animate, true);
  run('setFloor("3")');
  const third = camera.at(-1);
  assert.equal(first.frame.w, third.frame.w); assert.equal(first.frame.x, third.frame.x);
  assert.ok(third.frame.y > first.frame.y); assert.equal(third.animate, true);
  run('setFloor("3")');
  assert.equal(run('state.floor'), null);
  assert.ok(camera.at(-1).frame.w > third.frame.w); assert.equal(camera.at(-1).animate, true);
  assert.equal(nodes.content.children.length, 4);
});
test('printer details hide queue identifiers and explicitly identify missing measurements', () => {
  const {run} = page();
  const row = run('printerRow(state.status.printers[0])');
  assert.doesNotMatch(row.textContent, /private-release-route|Students|\bINK\b|\bCLR\b|\bBW\b/);
  assert.match(row.textContent, /Public/); assert.match(row.textContent, /Toner: not reported/); assert.match(row.textContent, /Paper: not reported/);
  assert.equal(run('printerName({name:"Photo Student Media"})'), 'Photo Public Media');
});
test('missing or invalid measurements never become a percentage or a healthy full bar', () => {
  const {run} = page();
  for (const level of ['null', '-1', '101', '"75"', 'NaN']) {
    const row = run(`level({name:'Black',level:${level}})`);
    assert.equal(row.textContent, 'Black: Not reported'); assert.equal(row.children.length, 1);
  }
  const empty = run("level({name:'Tray 1',level:0,paper:true})");
  assert.equal(empty.textContent, 'Tray 1: 0%'); assert.equal(empty.children[1].children[0].className, 'out');
});
test('room details show all fault messages and independently aged supply readings', () => {
  const {run} = page();
  const row = run(`printerRow({...state.status.printers[0],state:'error',detail:'Door open',
    warnings:['Door open','Low paper'],supplies:[{name:'Black',level:0}],
    suppliesLastSeen:'2026-01-05T11:00:00Z',suppliesStale:false,
    traysLastSeen:'2026-01-03T11:00:00Z',traysStale:true})`);
  assert.match(row.textContent, /Door open/); assert.match(row.textContent, /Low paper/);
  assert.equal(row.textContent.split('Door open').length, 2);
  assert.match(row.textContent, /Black: 0%/); assert.match(row.textContent, /Checked 4 hours ago/);
  assert.match(row.textContent, /Paper: not reported/); assert.match(row.textContent, /reading expired/);
});
test('paper states and waste capacity remain distinct from cartridge percentages', () => {
  const {run} = page();
  assert.equal(run("level({name:'Tray 1',level:null,paper:true,state:'empty'}).textContent"), 'Tray 1: Empty');
  assert.equal(run("level({name:'Tray 1',level:null,paper:true,state:'some_remaining'}).textContent"), 'Tray 1: Paper present · level unavailable');
  assert.equal(run("level({name:'Waste toner',level:3,capacity:'remaining'}).textContent"), 'Waste toner: 3% capacity remaining');
  assert.equal(run("level({name:'Ink',level:0.01}).textContent"), 'Ink: <1%');
  const row = run(`printerRow({...state.status.printers[0],alerts:[{code:1104,severity:4,scope:'printer_mib_entry'}]})`);
  assert.match(row.textContent, /Device alert entries: 1104/); assert.match(row.textContent, /past events/);
});

test('public-only users have no audience control and privileged hashes are clamped', () => {
  const {run,nodes} = page('#view=map&audience=staff');
  run('recordView = () => {}; state.status.access = {audiences:["public"]}; readView(); applyAccess()');
  assert.equal(nodes.audience.hidden, true);
  assert.equal(run('state.audience'), 'public');
  run('state.status.access.audiences.push("staff"); applyAccess()');
  assert.equal(nodes.audience.hidden, false);
});
test('measurement sections have concise labels and one conservative observation time', () => {
  const {run} = page();
  const row = run(`printerRow({...state.status.printers[0],supplies:[{name:'Cyan toner',level:20}],
    trays:[{name:'Tray 1',level:70}],receptacles:[{name:'Waste toner',level:90,capacity:'remaining'}],
    suppliesLastSeen:'2026-01-05T11:00:00Z',traysLastSeen:'2026-01-03T11:00:00Z'})`);
  assert.match(row.textContent,/Cyan: 20%/);
  assert.doesNotMatch(row.textContent,/Cyan toner:/);
  assert.equal((row.textContent.match(/Checked /g)||[]).length,1);
  assert.match(row.textContent,/Other/);
  assert.ok(row.textContent.indexOf('Paper') > row.textContent.indexOf('Cyan:'));
  assert.ok(row.textContent.indexOf('Waste toner') > row.textContent.indexOf('Paper'));
});

test('full page startup registers the polling callback after shell initialization', async () => {
  const {run} = page('', false, true);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(run('typeof polled'), 'function');
});
