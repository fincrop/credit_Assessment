/**
 * Read a pasted location as { lat, lng }. Accepts:
 *  - "21.0531, 71.4183", "21.0531 71.4183", "21.0531;71.4183" (decimal degrees, lat first)
 *  - Google Maps links ("…/@21.0531,71.4183,17z", "…?q=21.0531,71.4183")
 *  - degrees / minutes / seconds: 21°03'11.5"N 71°25'06.2"E (N/S/E/W in either order)
 * A pair whose first value cannot be a latitude (|v| > 90) is read as lng, lat.
 * Returns null when the text is not a location.
 */
export interface LatLng {
  lat: number;
  lng: number;
}

function valid(lat: number, lng: number): LatLng | null {
  if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
  if (Math.abs(lat) <= 90 && Math.abs(lng) <= 180) return { lat, lng };
  if (Math.abs(lng) <= 90 && Math.abs(lat) <= 180) return { lat: lng, lng: lat };
  return null;
}

function fromDms(raw: string): LatLng | null {
  const re = /(-?\d+(?:\.\d+)?)\s*°\s*(?:(\d+(?:\.\d+)?)\s*['′]\s*)?(?:(\d+(?:\.\d+)?)\s*(?:"|″|''|′′)\s*)?([NSEW])/gi;
  let lat: number | null = null;
  let lng: number | null = null;
  for (const m of raw.matchAll(re)) {
    const v = Math.abs(parseFloat(m[1])) + (m[2] ? parseFloat(m[2]) / 60 : 0) + (m[3] ? parseFloat(m[3]) / 3600 : 0);
    const hemi = m[4].toUpperCase();
    const signed = hemi === 'S' || hemi === 'W' ? -v : v;
    if (hemi === 'N' || hemi === 'S') lat = signed;
    else lng = signed;
  }
  return lat != null && lng != null ? valid(lat, lng) : null;
}

export function parseLatLng(raw: string): LatLng | null {
  const text = raw.trim();
  if (!text) return null;
  const at = text.match(/@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)/) || text.match(/[?&](?:q|query|ll)=(-?\d+(?:\.\d+)?)(?:,|%2C)(-?\d+(?:\.\d+)?)/i);
  if (at) return valid(parseFloat(at[1]), parseFloat(at[2]));
  if (text.includes('°')) {
    const dms = fromDms(text);
    if (dms) return dms;
  }
  const parts = text.replace(/[°NSEWnsew()[\]]/g, ' ').split(/[,;\s]+/).filter(Boolean);
  if (parts.length !== 2) return null;
  const a = Number(parts[0]);
  const b = Number(parts[1]);
  return valid(a, b);
}
