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

/** Turbo colour map (a perceptual rainbow), t in 0..1 to [r, g, b] in 0..1: the polynomial fit by its authors. */
export function turbo(t: number): [number, number, number] {
  const x = Math.min(1, Math.max(0, t)), c = (a: number[]) => Math.min(1, Math.max(0,
    a[0] + x * (a[1] + x * (a[2] + x * (a[3] + x * (a[4] + x * a[5]))))));
  return [
    c([0.13572138, 4.6153926, -42.66032258, 132.13108234, -152.94239396, 59.28637943]),
    c([0.09140261, 2.19418839, 4.84296658, -14.18503333, 4.27729857, 2.82956604]),
    c([0.1066733, 12.64194608, -60.58204836, 110.36276771, -89.90310912, 27.34824973]),
  ];
}
export const TURBO_CSS = `linear-gradient(to right, ${Array.from({ length: 11 }, (_, i) => {
  const [r, g, b] = turbo(i / 10);
  return `rgb(${Math.round(255 * r)} ${Math.round(255 * g)} ${Math.round(255 * b)})`;
}).join(', ')})`;
