"use strict";

function hash(value) {
  let h = 2166136261;
  for (const char of String(value)) h = Math.imul(h ^ char.charCodeAt(0), 16777619);
  return h >>> 0;
}

self.onmessage = ({data}) => {
  const {version, points, stages, labels} = data;
  const count = points.length / 3;
  const pointPositions = new Float32Array(count * 2);
  const parent = new Uint32Array(count);
  const regions = stages.map(() => new Map());
  for (let i = 0; i < count; i++) {
    const clusters = regions[points[3*i+1]];
    const label = points[3*i+2];
    if (!clusters.has(label)) clusters.set(label, []);
    clusters.get(label).push(i);
  }
  const clusters = [];
  for (const [stage, groups] of regions.entries()) {
    const items = [...groups].sort(([a], [b]) => labels[a].localeCompare(labels[b]));
    if (!items.length) continue;
    const columns = Math.ceil(Math.sqrt(items.length));
    const lines = Math.ceil(items.length / columns);
    const cellW = 218 / Math.max(1, columns), cellH = 164 / Math.max(1, lines);
    for (const [offset, [labelIndex, indices]] of items.entries()) {
      const x = stages[stage].x - 109 + (offset % columns + .5) * cellW;
      const y = stages[stage].y - 67 + (Math.floor(offset / columns) + .5) * cellH;
      const radius = .37 * Math.min(cellW, cellH);
      for (const index of indices) {
        const id = points[index * 3];
        const angle = hash("angle:" + id) / 4294967296 * 2 * Math.PI;
        const r = indices.length === 1 ? 0 : Math.sqrt(hash("radius:" + id) / 4294967296) * radius;
        pointPositions[index * 2] = x + r * Math.cos(angle);
        pointPositions[index * 2 + 1] = y + r * Math.sin(angle);
        parent[index] = clusters.length;
      }
      clusters.push({x, y, stage, label: labels[labelIndex], count: indices.length});
    }
  }
  self.postMessage({version, pointPositions, parent, clusters}, [pointPositions.buffer, parent.buffer]);
};
