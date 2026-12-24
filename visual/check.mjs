import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const read = name => readFileSync(new URL(name, import.meta.url), 'utf8');
const context = {};
for (const name of ['logic.js', 'drawing.js']) {
  runInNewContext(read(name), context, { filename: name });
}
const { defaults, tolerance, openingEpsilon, walls, openings, makeDxf, readDxf,
  inspectDxf, withinTolerance } = context.DatumGuard;
const fixture = name => JSON.parse(read('../fixtures/examples/architecture_' + name + '.json'));
const studio = fixture('studio'), open = fixture('open_300mm');
const byId = (items, id) => items.find(item => item.id === id);
const sample = (gap, offset = defaults.offset) => inspectDxf(makeDxf(gap, offset));
const base = sample(0), initial = sample(defaults.gap);
const same = (actual, expected) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected);

assert.equal(studio.units, 'mm');
assert.equal(tolerance, byId(studio.constraints, 'constraint-exterior').parameters.tolerance);
assert.equal(tolerance, 1);
assert.equal(openingEpsilon, 0.001);
assert.equal(walls.length, studio.walls.length);
assert.equal(openings.length, studio.openings.length);
assert.equal(defaults.gap, 300);
assert.equal(defaults.offset, byId(studio.openings, 'door-entry').offset);
assert.equal(Object.keys(initial.lines).length, 15);
for (const wall of studio.walls) {
  const line = base.lines[wall.id];
  same([line.a, line.b], [wall.start, wall.end]);
  assert.equal(walls.find(([id]) => id === wall.id)[3], wall.thickness);
  const changed = wall.id === 'wall-north' ? byId(open.walls, wall.id) : wall;
  same(initial.lines[wall.id].b, changed.end);
}
for (const opening of studio.openings) {
  const line = base.lines[opening.id], host = byId(studio.walls, opening.wall_id);
  const at = d => host.start.map((v, i) => v + Math.sign(host.end[i] - v) * d);
  same([line.a, line.b], [at(opening.offset), at(opening.offset + opening.width)]);
}
const [{ center: [x, y], width, depth }] = studio.columns;
const corners = [[-1,-1], [1,-1], [1,1], [-1,1]].map(([a,b]) => [x+a*width/2, y+b*depth/2]);
corners.forEach((point, i) => {
  const line = base.lines['column-a-' + i];
  same([line.a, line.b], [point, corners[(i+1)%4]]);
});
for (const room of studio.room_seeds) {
  assert.equal(byId(base.rooms, room.id).area, room.expected_area / 1e6);
}

const outside = 'DG_ARCH_OPENING_OUTSIDE_HOST';
const openCodes = ['DG_ARCH_EXTERIOR_OPEN', 'DG_ARCH_ROOM_UNRESOLVED'];
for (const [gap, closed] of [[0,true], [.0001,true], [1,true], [1.0000000005,true],
  [1.000000002,false], [1.0001,false], [300,false], [1000,false]]) {
  for (const [offset, inside] of [[0,true], [1200,true], [11000,true], [11000.001,true],
    [11000.0011,false], [11001,false], [12000,false]]) {
    const result = sample(gap, offset);
    assert.equal(result.gap, gap);
    assert.equal(result.offset, offset);
    assert.equal(result.closed, closed);
    assert.equal(result.bridge, closed && gap > 0);
    assert.equal(result.gross, closed ? 96 : null);
    assert.equal(result.pass, closed && inside);
    assert.equal(result.outside, !inside);
    assert.deepEqual(Array.from(result.codes), [...(inside ? [] : [outside]), ...(closed ? [] : openCodes)]);
    assert.equal(byId(result.rooms, 'room-service').area, closed ? 32 : null);
    assert.equal(byId(result.rooms, 'room-studio').area, 32);
    assert.equal(byId(result.rooms, 'room-meeting').area, 32);
  }
}
assert.equal(withinTolerance(1e-12, 0), false);
assert.equal(withinTolerance(0, 0), true);
same(initial.lines['wall-north'].b, [300, 8000]);
same(initial.lines['wall-west'].a, [0, 8000]);

// Change only serialized coordinates. The reader has no access to the form inputs.
const raw = makeDxf(300, 1200).replaceAll('\r\n', '\n');
assert.match(raw, /\$ACADVER\n1\nAC1009\n999\nUnits: mm\n/);
assert.doesNotMatch(raw, /\$INSUNITS|AcDb/);
assert.equal(raw.split('\n').some((field, i) => i % 2 === 0 && field === '100'), false);
const fixed = raw.replace('11\n300\n21\n8000', '11\n1\n21\n8000');
assert.equal(inspectDxf(fixed).pass, true);
assert.equal(inspectDxf(fixed).gap, 1);
const moved = fixed.replace('10\n1200\n20\n0', '10\n11001\n20\n0')
  .replace('11\n2200\n21\n0', '11\n12001\n21\n0');
assert.deepEqual(Array.from(inspectDxf(moved).codes), [outside]);
const wider = fixed.replace('11\n2200\n21\n0', '11\n12001\n21\n0');
assert.equal(inspectDxf(wider).outside, true);
for (const bad of [raw.replace('Units: mm', 'Units: cm'), raw.replace('999\nUnits: mm\n', ''),
  raw.replace('AC1009', 'AC1015'), raw.replace('wall-north', 'wall-east'),
  raw.replace('11\n300\n', '11\nNaN\n'), raw.replace('EOF', '')]) {
  assert.throws(() => readDxf(bad));
}
for (const args of [[NaN,0], [-1,0], [1001,0], [1,Infinity], [0,-1], [0,12001]]) {
  assert.throws(() => makeDxf(...args));
}

const html = read('index.html');
for (const file of ['logic.js', 'drawing.js']) assert.ok(html.includes('<script src="' + file + '">'));
assert.doesNotMatch(html, /type=["']module|\bfetch\s*\(|(?:src|href)=["']https?:/i);
assert.doesNotMatch(html, /\b(?:script-src|default-src)\b/i);
assert.match(html, /connect-src 'none'/i);
for (const gap of [0, 1, 1.0001, 300]) assert.ok(html.includes('data-gap="' + gap + '"'));

// Exercise the page's handlers with a minimal DOM. This does not test browser layout.
const elements = {};
for (const [, id] of html.matchAll(/\bid="([^"]+)"/g)) {
  elements[id] = {
    classList: { toggle() {} },
    addEventListener(type, handler) { this[type] = handler; },
    get validity() { return { valid: this.value !== '' }; },
    get valueAsNumber() { return Number(this.value); },
    set textContent(value) { this.innerHTML = value; },
    get textContent() { return this.innerHTML; }
  };
}
const { gap, offset, save, sheet, errors, reset, verdict } = elements;
gap.value = defaults.gap;
offset.value = defaults.offset;
const classes = new Set();
const body = { classList: {
  remove: name => classes.delete(name),
  toggle: (name, on) => on ? classes.add(name) : classes.delete(name)
} };
const page = { ...context, document: { body, getElementById: id => elements[id], querySelectorAll: () => [] },
  matchMedia: () => ({ matches: true, addEventListener() {} }) };
// Extract only the single inline controller in our checked-in HTML fixture.
const controllers = [...html.matchAll(/<script\s*>([\s\S]*?)<\/script\s*>/gi)];
assert.equal(controllers.length, 1, 'Expected exactly one inline demo controller');
runInNewContext(controllers[0][1], page);
assert.equal(sheet.innerHTML, context.DatumDrawing.drawing(initial, base, true));
for (const input of [gap, offset]) {
  gap.value = 1;
  gap.input();
  assert.equal(save.disabled, false);
  const previous = [sheet.innerHTML, errors.innerHTML];
  input.value = '';
  input.input();
  assert.ok(classes.has('stale'));
  assert.match(verdict.textContent, /이전 유효값 기준/);
  assert.deepEqual([sheet.innerHTML, errors.innerHTML], previous);
  assert.equal(save.disabled, true);
  save.click(); // A stale download would try to create a link and fail this test.
  reset.click();
  assert.ok(!classes.has('stale'));
  assert.equal(save.disabled, true);
  assert.equal(sheet.innerHTML, context.DatumDrawing.drawing(initial, base, true));
}

const svg = read('preview.svg').replaceAll('\r\n', '\n').trim();
assert.doesNotMatch(svg, /(?:href=|<script|<image|url\((?!#))/i);
assert.equal(svg, context.DatumDrawing.drawing(initial, base, false, true));
const labels = Array.from(svg.matchAll(/<text [^>]+>([^<]*)<\/text>/g), match => match[1]);
for (const value of [initial.gap + ' mm', '총면적 ' + base.gross + ' ㎡', '총면적 미산정',
  '(300, 8000)', '(0, 8000)', '허용 간격 ' + tolerance + ' mm', '내보내기 차단',
  '출입문 시작점 ' + defaults.offset.toLocaleString('en-US') + ' mm', openCodes[0]]) {
  assert.ok(labels.some(label => label.includes(value)), value);
}
console.log('datumguard · R12 LINE 15개, JS 56개 조합, 단위·좌표 변조, CSP, 모의 입력·초기화, 미리보기 검사 통과');
console.log('간격 0 / 1 mm → 96 ㎡ 통과, 1.0001 / 300 mm → 외벽 열림·총면적 미산정');
console.log('간격 0 mm에서 출입문 시작점 11000 mm 통과, 11001 mm 차단');
