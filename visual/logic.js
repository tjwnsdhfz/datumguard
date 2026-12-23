// Shared by file:// and node:vm. Coordinates are millimetres in the DXF XY plane.
(() => {
  'use strict';
  const tolerance = 1;
  const openingEpsilon = 0.001;
  const defaults = { gap: 300, offset: 1200 };
  // Subset of architecture_studio.json. Only wall-north.end.x and door-entry.offset vary.
  const walls = [
    ['wall-south', [0, 0], [12000, 0], 200],
    ['wall-east', [12000, 0], [12000, 8000], 200],
    ['wall-north', [12000, 8000], [0, 8000], 200],
    ['wall-west', [0, 8000], [0, 0], 200],
    ['wall-core', [4000, 0], [4000, 8000], 100],
    ['wall-studio', [4000, 4000], [12000, 4000], 100]
  ];
  const openings = [
    ['door-entry', 'wall-south', 1200, 1000],
    ['door-core', 'wall-core', 1400, 900],
    ['door-meeting', 'wall-studio', 2300, 900],
    ['window-north', 'wall-north', 2800, 1800],
    ['window-east', 'wall-east', 4700, 1800]
  ];
  const column = { center: [4000, 4000], width: 400, depth: 400 };
  const length = ([x, y], [u, v]) => Math.hypot(x - u, y - v);

  function makeDxf(gap, offset) {
    if (!Number.isFinite(gap) || gap < 0 || gap > 1000 ||
        !Number.isFinite(offset) || offset < 0 || offset > 12000) {
      throw new RangeError('간격 0~1,000 mm, 문 시작점 0~12,000 mm 범위로 입력하세요.');
    }
    // R12 has no insertion units. The comment is a check for this reader only.
    const data = [0, 'SECTION', 2, 'HEADER', 9, '$ACADVER', 1, 'AC1009',
      999, 'Units: mm', 0, 'ENDSEC', 0, 'SECTION', 2, 'ENTITIES'];
    function line(id, [x, y], [u, v]) {
      data.push(0, 'LINE', 8, id,
        10, x, 20, y, 30, 0, 11, u, 21, v, 31, 0);
    }
    for (const [id, a, b] of walls) {
      line(id, a, id === 'wall-north' ? [gap, b[1]] : b);
    }
    for (const [id, host, start, width] of openings) {
      const [, a, b] = walls.find(([key]) => key === host);
      const at = d => a.map((value, i) => value + (b[i] - value) / length(a, b) * d);
      const origin = id === 'door-entry' ? offset : start;
      line(id, at(origin), at(origin + width));
    }
    const [x, y] = column.center;
    const w = column.width / 2, h = column.depth / 2;
    const corners = [[x-w, y-h], [x+w, y-h], [x+w, y+h], [x-w, y+h]];
    corners.forEach((a, i) => line('column-a-' + i, a, corners[(i + 1) % 4]));
    return [...data, 0, 'ENDSEC', 0, 'EOF', ''].join('\r\n');
  }

  // Deliberately restricted to the minimal LINE format written above.
  function readDxf(text) {
    const fields = text.trim().split(/\r?\n/).map(s => s.trim());
    const lines = Object.create(null);
    const invalid = () => { throw new Error('실험용 DXF의 단위, 구역 또는 LINE 좌표를 확인하세요.'); };
    let cursor = 0;
    function take(code, expected) {
      if (fields[cursor++] !== String(code)) invalid();
      const value = fields[cursor++];
      if (!value || (expected !== undefined && value !== expected)) invalid();
      return value;
    }
    function number(code) {
      const n = Number(take(code));
      if (!Number.isFinite(n)) invalid();
      return n;
    }
    take(0, 'SECTION'); take(2, 'HEADER'); take(9, '$ACADVER'); take(1, 'AC1009');
    take(999, 'Units: mm'); take(0, 'ENDSEC');
    take(0, 'SECTION'); take(2, 'ENTITIES');
    while (take(0) === 'LINE') {
      const id = take(8);
      if (lines[id]) invalid();
      const a = [number(10), number(20)];
      take(30, '0');
      const b = [number(11), number(21)];
      take(31, '0');
      lines[id] = { a, b, length: length(a, b) };
    }
    if (fields[cursor - 1] !== 'ENDSEC') invalid();
    take(0, 'EOF');
    const ids = [...walls, ...openings].map(([id]) => id)
      .concat(['column-a-0', 'column-a-1', 'column-a-2', 'column-a-3']);
    if (cursor !== fields.length || ids.length !== Object.keys(lines).length ||
        ids.some(id => !lines[id] || !lines[id].length)) invalid();
    return lines;
  }

  function withinTolerance(distance, limit) {
    return distance <= limit || (limit > 0 && distance - limit <= Math.min(1e-9, limit * 1e-9));
  }

  function inspectDxf(text) {
    const lines = readDxf(text);
    const south = lines['wall-south'], west = lines['wall-west'];
    const east = lines['wall-east'], north = lines['wall-north'];
    const core = lines['wall-core'], partition = lines['wall-studio'];
    // Only the NW pair can be loose. In this range a bridge cannot cross another wall.
    const left = west.a[0], right = east.a[0], top = north.a[1], bottom = south.a[1];
    const splitX = core.a[0], splitY = partition.a[1];
    if (length(south.b, east.a) || length(east.b, north.a) || length(west.b, south.a) ||
        west.a[1] !== top || west.b[0] !== left || north.b[1] !== top ||
        south.b[1] !== bottom || east.b[0] !== right || core.a[1] !== bottom ||
        core.b[1] !== top || core.b[0] !== splitX || partition.a[0] !== splitX ||
        partition.b[0] !== right || partition.b[1] !== splitY ||
        !(left <= north.b[0] && north.b[0] < splitX && splitX < right && bottom < splitY && splitY < top)) {
      throw new Error('이 실험에서 지원하는 직사각형 평면을 벗어났습니다.');
    }
    const gap = length(north.b, west.a);
    const closed = withinTolerance(gap, tolerance);
    const entry = lines['door-entry'];
    const offset = Math.min(entry.a[0], entry.b[0]) - south.a[0];
    const end = offset + entry.length;
    const outside = offset < -openingEpsilon || end > south.length + openingEpsilon;
    const codes = [];
    if (outside) codes.push('DG_ARCH_OPENING_OUTSIDE_HOST');
    if (!closed) codes.push('DG_ARCH_EXTERIOR_OPEN', 'DG_ARCH_ROOM_UNRESOLVED');
    // Interior T junctions leave the two eastern rooms intact when the NW corner opens.
    const area = (w, h) => w * h / 1e6;
    return {
      lines, gap, closed, bridge: closed && gap > 0, offset, end, outside, codes,
      pass: codes.length === 0,
      gross: closed ? area(right - left, top - bottom) : null,
      rooms: [
        { id: 'room-service', name: '출입·서비스실', area: closed ? area(splitX - left, top - bottom) : null },
        { id: 'room-studio', name: '스튜디오', area: area(right - splitX, splitY - bottom) },
        { id: 'room-meeting', name: '회의실', area: area(right - splitX, top - splitY) }
      ]
    };
  }
  globalThis.DatumGuard = { defaults, tolerance, openingEpsilon, walls, openings,
    makeDxf, readDxf, inspectDxf, withinTolerance };
})();
