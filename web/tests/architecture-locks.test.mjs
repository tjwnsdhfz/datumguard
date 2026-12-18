import assert from "node:assert/strict";
import test from "node:test";
import {
  parseArchitecture, projectIdAllocator, proposeProjectLocks, serializeArchitecture,
} from "../lib/architecture-file.ts";

function drawing() {
  return {
    presetId: "architecture-studio", projectName: "검토용 도면", revision: "A", snap: 100,
    grids: [], roomSeeds: [],
    walls: [{ id: "constraint-exterior", start: [0, 0], end: [6000, 0], thickness: 180, wall_type: "exterior" }],
    openings: [{ id: "entry", type: "door", wall_id: "constraint-exterior", width: 850, offset: 250 }],
    columns: [{ id: "dim-project-1", type: "rectangular_column", center: [1100, 1250], width: 600, depth: 300, rotation_deg: 35 }],
  };
}

test("proposed locks use real IDs, avoid collisions and remain independent of edits", () => {
  const draft = drawing();
  const locks = proposeProjectLocks(draft);
  assert.equal(draft.dimensions, undefined);
  assert.equal(locks.length, 8);
  assert.ok(locks.every(item => item.locked && item.id !== "dim-project-1"));
  draft.dimensions = locks;
  draft.columns[0].center[0] += 1;
  draft.openings[0].width += 20;
  const restored = parseArchitecture(serializeArchitecture(draft));
  assert.equal(restored.dimensions.find(item => item.path === "columns.dim-project-1.center.0").target, 1100);
  assert.equal(restored.dimensions.find(item => item.path === "openings.entry.width").target, 850);
  assert.throws(() => proposeProjectLocks(restored), /덮어쓸/);
  assert.notEqual(projectIdAllocator(restored)("constraint-exterior"), "constraint-exterior");
});

test("reject unsupported, stale, duplicate or invalid references instead of discarding locks", () => {
  const draft = drawing();
  const lock = proposeProjectLocks(draft)[0];
  const parse = dimensions => parseArchitecture(serializeArchitecture({ ...draft, dimensions }));
  for (const invalid of [
    { path: "walls.deleted.length" }, { path: "columns.dim-project-1.rotation_deg" },
    { target: null }, { tolerance_lower: 0.1 }, { tolerance_upper: -1 },
    { locked: false }, { id: "entry" },
  ]) assert.throws(() => parse([{ ...lock, ...invalid }]));
  assert.throws(() => parse([lock, { ...lock, id: "another" }]));
  assert.throws(() => parseArchitecture(serializeArchitecture({ ...draft, units: "inch" })));
  for (const key of ["intent_text", "intentText", "contract_hash", "contractHash"]) {
    assert.throws(() => parseArchitecture(serializeArchitecture({ ...draft, [key]: "unreviewed" })));
  }
});
