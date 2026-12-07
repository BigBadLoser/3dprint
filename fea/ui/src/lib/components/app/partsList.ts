import type { Part, Role, RoleEntry } from '$lib/types';

/** what a structural part is made of: printed plastic unless you say otherwise */
export const MATERIALS: [string, string][] = [['printed', 'printed'], ['aluminum', 'aluminium'], ['steel', 'steel'], ['abs_solid', 'solid ABS'], ['brass', 'brass']];

export type Sort = 'order' | 'name' | 'mass';

/** the text a filter looks in: name, assembly path, role, kind, material and the reason for the role */
export function haystack(p: Part): string {
  return [p.name, p.path.join(' / '), p.role, p.kind, p.material ?? '', p.reason].join('\n').toLowerCase();
}

/** every word must be found (case-insensitive) */
export function matches(hay: string, words: string[]): boolean {
  return words.every((w) => hay.includes(w));
}

export function sortParts(rows: Part[], sort: Sort): Part[] {
  if (sort === 'order') return rows;
  const out = rows.slice();
  if (sort === 'name') out.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }));
  else out.sort((a, b) => b.mass_g - a.mass_g);
  return out;
}

/** a group with more parts than this is split by sub-assembly */
export const SUBGROUP_MIN = 40;

export interface Sub { key: string; label: string; title: string; parts: Part[] }

/**
 * The sub-assembly a part sits in: the path below the root assembly, cut at `depth`.
 * Cut as shallow as splits the group usefully (no sub-assembly holding most of it), since
 * many STEP files have one big "Toolhead Assembly" right under the root.
 */
export function subKey(p: Part, depth: number): string[] {
  return p.path.slice(1, 1 + depth);
}

export function subDepth(parts: Part[]): number {
  let best = 1, bestN = 0;
  for (let d = 1; d <= 4; d++) {
    const c = new Map<string, number>();
    for (const p of parts) { const k = subKey(p, d).join('\u0000'); c.set(k, (c.get(k) ?? 0) + 1); }
    const biggest = Math.max(...c.values());
    if (c.size >= 2 && biggest <= Math.max(SUBGROUP_MIN, parts.length / 2)) return d;
    if (c.size > bestN) { bestN = c.size; best = d; }
  }
  return best;
}

/** split rows into sub-groups (first-seen order), keyed on the group's whole membership so the split does not change while filtering */
export function split(rows: Part[], depth: number): Sub[] {
  const m = new Map<string, Sub>();
  for (const p of rows) {
    const path = subKey(p, depth);
    const key = path.join('\u0000');
    let s = m.get(key);
    if (!s) { s = { key, label: path.at(-1) ?? '(top level)', title: path.join(' / ') || '(top level)', parts: [] }; m.set(key, s); }
    s.parts.push(p);
  }
  return [...m.values()];
}

/** change a part's role in the setup, the way the server expects it */
export function applyRole(r: RoleEntry, role: Role) {
  r.role = role; r.reason = 'set by you'; r.group = null; r.group_mass_g = null;
  if (role === 'mesh') { r.material = r.material || 'printed'; r.kind = 'printed part'; }
  else if (!r.density) r.density = role === 'mass' ? 1.05 : 7.85;
  if (role === 'carriage') r.kind = 'rail block';
  if (role === 'ground') r.kind = 'linear rail';
}

export function applyMaterial(r: RoleEntry, material: string) {
  r.material = material; r.reason = 'set by you';
  r.kind = material === 'printed' ? 'printed part' : 'machined part';
}
