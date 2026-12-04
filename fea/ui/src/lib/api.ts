export async function api<T = any>(path: string, opts?: RequestInit): Promise<T> {
  const r = await fetch('api/' + path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.error || r.statusText);
  return body as T;
}

export async function apiBuffer(path: string): Promise<ArrayBuffer> {
  const r = await fetch('api/' + path);
  if (!r.ok) throw new Error(r.statusText);
  return r.arrayBuffer();
}
