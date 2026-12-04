/** Farm Monitoring gateway calls through the console proxy (/api/farm-monitoring/<path>). */
export async function fmApi<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/farm-monitoring/${path}`, { credentials: 'include', ...init });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (body as { detail?: unknown; error?: unknown }).detail ?? (body as { error?: unknown }).error;
    const err = new Error(typeof detail === 'string' ? detail : `HTTP ${res.status}`) as Error & { status?: number };
    err.status = res.status;
    throw err;
  }
  return body as T;
}

export function patchJson<T>(path: string, body: unknown): Promise<T> {
  return fmApi<T>(path, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}

export function postJson<T>(path: string, body: unknown): Promise<T> {
  return fmApi<T>(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
}

/** Bump with the backend's PREVIEW_VERSION so browsers drop previews cached from an older rendering. */
const PREVIEW_VERSION = 2;

export function rasterPreviewUrl(parcelId: string, rasterId: string): string {
  return `/api/farm-monitoring/parcels/${parcelId}/rasters/${rasterId}/preview.png?v=${PREVIEW_VERSION}`;
}

export function rasterValuesUrl(parcelId: string, rasterId: string): string {
  return `/api/farm-monitoring/parcels/${parcelId}/rasters/${rasterId}/values.json?v=${PREVIEW_VERSION}`;
}
