import type { Role, Vec3 } from './types';

export const ROLES: Role[] = ['mesh', 'rigid', 'mass', 'fastener', 'carriage', 'ground', 'ignore'];
export const ROLE_LABEL: Record<Role, string> = {
  mesh: 'Structural (meshed)', rigid: 'Rigid component', mass: 'Mass only', fastener: 'Screws',
  carriage: 'Rail block', ground: 'Rail / frame', ignore: 'Ignored',
};

export const fmt = (x: number, d = 1) => Number(x).toFixed(d);

export const axisName = (v: number[]) =>
  ['X', 'Y', 'Z'][v.findIndex((x) => Math.abs(x) > 0.9)] || `(${v.map((x) => fmt(x, 2)).join(', ')})`;

export function b64<T extends Float32Array | Uint32Array | Int32Array>(s: string, T: { new (b: ArrayBuffer): T }): T {
  const bin = atob(s), u8 = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i);
  return new T(u8.buffer);
}

/** Linear interpolation of (x, y) at xs; NaN outside the range of x. */
export function resample(x: number[], y: number[], xs: number[]): number[] {
  let j = 0;
  return xs.map((v) => {
    if (!(v >= x[0] && v <= x[x.length - 1])) return NaN;
    while (j < x.length - 2 && x[j + 1] < v) j++;
    if (x[j + 1] === x[j]) return y[j];
    return y[j] + (y[j + 1] - y[j]) * (v - x[j]) / (x[j + 1] - x[j]);
  });
}

export const point = (p: Vec3) => p.map((x) => fmt(x)).join(', ');

export const shaperName = (n: string) => n.toUpperCase().replace('_', ' ');

/** y on the grid xs, resampled only when its own grid x differs. */
export function onGrid(x: number[], y: number[], xs: number[]): number[] {
  if (x.length === xs.length && x.every((v, i) => v === xs[i])) return y;
  return resample(x, y, xs);
}
