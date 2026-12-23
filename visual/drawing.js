(() => {
  'use strict';
  const { walls, openings, tolerance } = globalThis.DatumGuard;
  const ink = '#203240', muted = '#506573', green = '#086550', red = '#b5361d';
  const paper = '#fbfcfa', sky = '#1679a2';
  const num = n => n.toLocaleString('en-US', { maximumFractionDigits: 10 });
  const coords = p => '(' + p.join(', ') + ')';
  const area = value => value === null ? '미산정' : num(value) + ' ㎡';
  const label = (x, y, str, size = 18, color = ink, weight = 500, anchor = 'start') =>
    `<text x="${x}" y="${y}" font-size="${size}" fill="${color}" font-weight="${weight}" text-anchor="${anchor}">${str}</text>`;
  const path = (d, stroke = ink, width = 1, dash = '') =>
    `<path d="${d}" fill="none" stroke="${stroke}" stroke-width="${width}" stroke-dasharray="${dash || 'none'}"/>`;
  const dot = (x, y, r, fill, stroke = 'none', width = 1) =>
    `<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" stroke="${stroke}" stroke-width="${width}"/>`;

  // Draw the re-read LINE coordinates with Y pointing north. Door arcs are symbols only.
  function plan(result, small, mobile) {
    const { lines, rooms, closed, outside } = result;
    const point = ([x, y]) => [x * .04, (8000 - y) * .04];
    const segment = line => 'M' + point(line.a) + 'L' + point(line.b);
    const tint = closed ? '#e8f4ef' : '#ffede4';
    let svg = `<rect width="480" height="320" fill="#f1f5f5"/>
      <rect width="160" height="320" fill="${tint}"/>`;
    if (!closed) svg += '<rect width="160" height="320" fill="url(#unresolved)"/>';
    for (const [id, , , thickness] of walls) {
      svg += path(segment(lines[id]), ink, thickness * .04);
    }
    for (const [id, host] of openings) {
      const line = lines[id], [x, y] = point(line.a), [u, v] = point(line.b);
      const door = id.startsWith('door');
      const color = id === 'door-entry' && outside ? red : door ? ink : sky;
      const width = walls.find(([key]) => key === host)[3] * .04;
      const angle = Math.atan2(v - y, u - x) * 180 / Math.PI;
      const span = line.length * .04;
      svg += `<g transform="translate(${x} ${y}) rotate(${angle})">
        <rect x="0" y="${-width/2-0.2}" width="${span}" height="${width+.4}" fill="white"/>`;
      if (door) {
        svg += path(`M0 0V${-span}`, color, 2.5)
          + path(`M0 ${-span}A${span} ${span} 0 0 1 ${span} 0`, color, 1.4)
          + path(`M0 0H${span}`, color, 1, '4 3');
      } else {
        svg += path(`M0 -3H${span}V3H0ZM0 0H${span}`, color, 1.7);
      }
      svg += '</g>';
    }
    const corners = [0, 1, 2, 3].map(i => point(lines['column-a-' + i].a));
    svg += `<polygon points="${corners.join(' ')}" fill="${ink}" stroke="white" stroke-width="1"/>`;
    if (small) return svg;
    for (const [i, room] of rooms.entries()) {
      const [x, y] = point([[2000, 4000], [8000, 2000], [8000, 6000]][i]);
      const unresolved = room.area === null;
      const name = mobile && !i ? '출입실' : room.name;
      svg += label(x, y - 5, name, mobile ? 24 : 19, unresolved ? red : ink, 700, 'middle')
        + label(x, y + (mobile ? 27 : 21), unresolved ? '미해결' : area(room.area),
          mobile ? 23 : 17, unresolved ? red : muted, 500, 'middle');
    }
    const entry = lines['door-entry'];
    const [endX] = point(entry.b);
    const middle = (endX + point(entry.a)[0]) / 2;
    const textX = Math.min(417, Math.max(62, middle));
    svg += path(`M${middle} 323L${textX} 337`, outside ? red : muted, 1.5)
      + label(textX, 358, '출입문 ' + num(entry.length), mobile ? 21 : 16, outside ? red : muted, 700, 'middle');
    if (outside) svg += dot(endX, 320, 10, 'none', red, 3);
    return svg;
  }

  function detail(r, mobile) {
    const color = r.closed ? green : red;
    const x = 41, u = r.gap ? 219 : x;
    const west = r.lines['wall-west'].a, north = r.lines['wall-north'].b;
    return `<rect width="260" height="247" fill="${paper}" stroke="#c5d0d3"/>
      ${label(16, 31, '북서 모서리 확대', mobile ? 20 : 18, ink, 700)}
      ${label(243, 31, '중심선', mobile ? 18 : 15, muted, 500, 'end')}
      ${path('M0 47H260', '#d8dfe1')}
      ${label(130, 83, num(r.gap) + ' mm', 27, color, 750, 'middle')}
      ${path(`M${x} 149V109M${u} 109H247`, ink, 5)}
      ${path(`M${x} 109H${u}`, color, 2.5, '5 4')}
      ${dot(x, 109, 6, 'white', color, 3)}${dot(u, 109, 6, 'white', color, 3)}
      ${label(143, 146, !r.closed ? '허용값 초과' : r.bridge ? '허용 범위 내 연결' : '끝점 일치', mobile ? 21 : 17, color, 700, 'middle')}
      ${path('M16 164H244', '#d8dfe1')}
      ${label(16, 195, '북벽', 19, muted)}${label(244, 195, coords(north), 20, ink, 600, 'end')}
      ${label(16, 226, '서벽', 19, muted)}${label(244, 226, coords(west), 20, ink, 600, 'end')}`;
  }

  function drawing(r, base, mobile = false, preview = false) {
    const color = r.closed ? green : red;
    const verdict = r.pass ? green : red;
    const width = mobile ? 600 : 880;
    const height = mobile ? 816 : 550;
    const extra = preview ? 128 : 0;
    const [nx] = r.lines['wall-north'].b;
    const cx = 76 + nx * .02, radius = 21 + nx * .02;
    const marker = mobile ? `M${cx} 112H17V643H40` : `M${cx} 112V73H608`;
    const description = `현재안 북벽 ${coords(r.lines['wall-north'].b)}, 서벽 ${coords(r.lines['wall-west'].a)}, 간격 ${num(r.gap)} mm. 총면적 ${area(r.gross)}. 기준안 ${area(base.gross)}.`;
    const size = preview ? `width="${width}" height="${height + extra}" ` : '';
    return `<svg xmlns="http://www.w3.org/2000/svg" ${size}viewBox="0 0 ${width} ${height + extra}" role="img" aria-label="${description}" font-family="system-ui, 'Malgun Gothic', sans-serif">
    <title>${description}</title>
    <defs>
      <pattern id="unresolved" width="12" height="12" patternUnits="userSpaceOnUse">
        ${path('M0 12L12 0', '#f3c7b6', 1)}
      </pattern>
      <pattern id="grid" width="20" height="20" patternUnits="userSpaceOnUse">
        ${path('M0 20V0H20', '#e2e8e9', 1)}
      </pattern>
    </defs>
    <rect width="100%" height="100%" fill="${paper}"/>
    ${preview ? label(26, 43, 'DatumGuard   /   12 × 8 m 외벽 폐합 실험', 26, ink, 750)
      + label(854, 43, r.pass ? '내보내기 통과' : '내보내기 차단', 24, verdict, 750, 'end') : ''}
    <g transform="translate(0 ${preview ? 64 : 0})">
      <rect width="${width}" height="${height}" fill="url(#grid)"/>
      ${label(26, 42, '현재안  ·  ' + num(r.gap) + ' mm', mobile ? 25 : 22, ink, 750)}
      ${label(559, 42, '총면적 ' + area(r.gross), mobile ? 25 : 22, color, 750, 'end')}
      <g transform="translate(-10 0)">
      <g transform="translate(76 112)">${plan(r, false, mobile)}</g>
      ${path(marker, color, 2, '5 4')}
      ${dot(cx, 112, radius, 'none', color, 3)}
      ${dot(76, 112, 4, color)}${dot(76 + nx*.04, 112, 4, color)}
      ${path('M76 446V506M556 446V506M76 496H556M70 502L82 490M550 502L562 490', muted, 1.3)}
      <rect x="257" y="478" width="118" height="35" fill="${paper}"/>
      ${label(316, 503, num(r.lines['wall-south'].length), mobile ? 23 : 19, ink, 600, 'middle')}
      ${path('M30 112H52M30 432H61M40 112V432M34 118L46 106M34 438L46 426', muted, 1.3)}
      <g transform="translate(40 272) rotate(-90)">
        <rect x="-48" y="-16" width="96" height="32" fill="${paper}"/>
        ${label(0, 7, num(r.lines['wall-west'].length), mobile ? 22 : 19, ink, 600, 'middle')}
      </g>
      </g>
      <g transform="translate(${mobile ? '30 536' : '598 22'})">${detail(r, mobile)}</g>
      <g transform="translate(${mobile ? '310 536' : '598 282'})">
        <rect width="260" height="247" fill="${paper}" stroke="#c5d0d3"/>
        ${label(16, 32, '기준안  ·  ' + num(base.gap) + ' mm', mobile ? 22 : 18, ink, 700)}
        ${label(244, 32, '통과', mobile ? 21 : 17, green, 700, 'end')}
        <g transform="translate(26 56) scale(.433333)">${plan(base, true, false)}</g>
        ${label(130, 228, '총면적 ' + area(base.gross), mobile ? 23 : 19, green, 700, 'middle')}
      </g>
    </g>
    ${preview ? label(26, 654, '합성 예시   /   허용 간격 ' + tolerance + ' mm   ·   출입문 시작점 ' + num(r.offset) + ' mm', 19, muted)
      + label(854, 654, r.closed ? '외벽 폐합' : 'DG_ARCH_EXTERIOR_OPEN', 18, color, 700, 'end') : ''}
    </svg>`;
  }
  globalThis.DatumDrawing = { drawing, num, area };
})();
