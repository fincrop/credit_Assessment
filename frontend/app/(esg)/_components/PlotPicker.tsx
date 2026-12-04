'use client';

/**
 * Pick registered farms (Field Registry parcels) for an ESG project: search, location
 * scope, select all. Only farms this login can see are listed (the gateway scopes them).
 */

import { useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useScope } from '../../components/shell/ScopeProvider';

interface ParcelLite {
  parcel_id: string;
  external_ref?: string | null;
  farm_code?: string | null;
  farmer_name?: string | null;
  area_ha?: number | null;
  declared_crop?: string | null;
  status: string;
  geometry?: { type?: string } | null;
  lgd?: { state?: string; district?: string; village?: string };
}

export function PlotPicker({ value, onChange }: { value: string[]; onChange: (ids: string[]) => void }) {
  const scope = useScope();
  const [parcels, setParcels] = useState<ParcelLite[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');

  useEffect(() => {
    fetch('/api/farm-monitoring/parcels?limit=1000', { credentials: 'include' })
      .then(async (r) => {
        const b = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error((b as { detail?: string }).detail || 'Could not load farms');
        setParcels(((b as { parcels?: ParcelLite[] }).parcels ?? []).filter((p) => p.status !== 'retired'));
      })
      .catch((e) => { setError(e instanceof Error ? e.message : 'Could not load farms'); setParcels([]); });
  }, []);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (parcels ?? [])
      .filter((p) => scope.inScope(p.lgd?.state, p.lgd?.district))
      .filter((p) => !q || [p.farm_code, p.farmer_name, p.external_ref, p.declared_crop, p.lgd?.village, p.lgd?.district].some((v) => v && v.toLowerCase().includes(q)));
  }, [parcels, query, scope]);
  const chosen = new Set(value);
  const allShown = shown.length > 0 && shown.every((p) => chosen.has(p.parcel_id));

  const toggle = (id: string) => onChange(chosen.has(id) ? value.filter((v) => v !== id) : [...value, id]);
  const toggleAll = () => {
    if (allShown) onChange(value.filter((v) => !shown.some((p) => p.parcel_id === v)));
    else onChange([...new Set([...value, ...shown.map((p) => p.parcel_id)])]);
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search farm, crop or village"
               className="h-9 flex-1 rounded-lg border border-rule-strong bg-card px-3 text-[13px] text-ink outline-none focus:border-accent" />
        <button type="button" onClick={toggleAll} disabled={!shown.length}
                className="h-9 rounded-lg border border-rule-strong px-3 text-[13px] text-ink hover:border-ink-muted disabled:opacity-50">
          {allShown ? 'Clear these' : `Select all ${shown.length}`}
        </button>
        <span className="text-[13px] text-ink-2"><b className="text-ink">{value.length}</b> selected</span>
      </div>
      {error && <p className="text-[13px] text-bad">{error}</p>}
      <div className="max-h-[300px] overflow-y-auto rounded-[10px] border border-rule">
        {parcels === null ? <p className="px-3 py-4 text-[13px] text-ink-muted">Loading farms…</p>
          : shown.length === 0 ? (
            <p className="px-3 py-4 text-[13px] text-ink-2">
              No registered farms in {scope.label}. <Link href="/farm-monitoring?register=1" className="text-accent hover:underline">Register farms</Link> first;
              their boundaries are the plots ESG checks run on.
            </p>
          ) : shown.map((p) => (
            <label key={p.parcel_id} className="flex cursor-pointer items-center gap-3 border-b border-rule-soft px-3 py-2 last:border-b-0 hover:bg-paper-raised">
              <input type="checkbox" checked={chosen.has(p.parcel_id)} onChange={() => toggle(p.parcel_id)} className="h-4 w-4 accent-[#1D6B45]" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[14px] font-medium text-ink">{p.farm_code || p.external_ref || p.parcel_id}</span>
                <span className="block truncate text-[12px] text-ink-muted">
                  {[p.declared_crop, [p.lgd?.village, p.lgd?.district].filter(Boolean).join(', '),
                    p.area_ha != null ? `${p.area_ha.toFixed(2)} ha` : null].filter(Boolean).join(' · ')}
                </span>
              </span>
              {p.geometry?.type === 'Point' && <span className="text-[11px] text-warn">pin only</span>}
            </label>
          ))}
      </div>
    </div>
  );
}
