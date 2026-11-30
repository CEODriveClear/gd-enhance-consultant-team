"use strict";

function hash(value) {
  let h = 2166136261;
  for (const char of String(value)) h = Math.imul(h ^ char.charCodeAt(0), 16777619);
  return h >>> 0;
}

self.onmessage = ({data}) => {
  const {version, rows, stages, group, listNames} = data;
  const pointPositions = new Float32Array(rows.length * 2);
  const parent = new Uint32Array(rows.length);
  const regions = stages.map(() => new Map());
  const stageIndex = new Map(stages.map((stage, i) => [stage.id, i]));
  for (let i = 0; i < rows.length; i++) {
    const [id, stage, , , , niche, location, lists] = rows[i];
    const name = group === "niche" ? niche || "Unspecified niche" :
      group === "location" ? location || "Unspecified location" : listNames[lists[0]] || "No list";
    const clusters = regions[stageIndex.get(stage) ?? 0];
    if (!clusters.has(name)) clusters.set(name, []);
    clusters.get(name).push(i);
  }
  const clusters = [];
  for (const [stage, groups] of regions.entries()) {
    const items = [...groups].sort(([a], [b]) => a.localeCompare(b));
    if (!items.length) continue;
    const columns = Math.ceil(Math.sqrt(items.length));
    const lines = Math.ceil(items.length / columns);
    const cellW = 218 / Math.max(1, columns), cellH = 164 / Math.max(1, lines);
    for (const [offset, [label, indices]] of items.entries()) {
      const x = stages[stage].x - 109 + (offset % columns + .5) * cellW;
      const y = stages[stage].y - 67 + (Math.floor(offset / columns) + .5) * cellH;
      const radius = .37 * Math.min(cellW, cellH);
      for (const index of indices) {
        const id = rows[index][0];
        const angle = hash("angle:" + id) / 4294967296 * 2 * Math.PI;
        const r = indices.length === 1 ? 0 : Math.sqrt(hash("radius:" + id) / 4294967296) * radius;
        pointPositions[index * 2] = x + r * Math.cos(angle);
        pointPositions[index * 2 + 1] = y + r * Math.sin(angle);
        parent[index] = clusters.length;
      }
      clusters.push({x, y, stage, label, count: indices.length});
    }
  }
  self.postMessage({version, pointPositions, parent, clusters}, [pointPositions.buffer, parent.buffer]);
};
