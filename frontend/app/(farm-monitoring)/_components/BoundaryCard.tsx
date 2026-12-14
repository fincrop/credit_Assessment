'use client';

/**
 * Boundary check card on the farm page (S18): the latest check of the drawn line, the review
 * actions, and the boundary history. Uses the shared BoundaryReview panel.
 */

import { useCallback, useEffect, useState } from 'react';
import { BoundaryReview, type BoundaryCheckView } from '../../components/boundary/BoundaryReview';
import { fmApi, postJson } from '../_lib/api';
import { Card, fmtDate } from './ui';

type Geom = { type?: string; coordinates?: unknown } | null | undefined;

interface CheckResponse {
  boundary_version: number;
  latest: BoundaryCheckView | null;
  history: BoundaryCheckView[];
}

interface Version { version: number; source: string; confirmed_by?: string | null; created_at: string; area_ha?: number | null }

export function BoundaryCard({ parcelId, drawn, onChanged }: { parcelId: string; drawn?: Geom; onChanged?: () => void }) {
  const [data, setData] = useState<CheckResponse | null>(null);
  const [versions, setVersions] = useState<Version[]>([]);
  const [err, setErr] = useState<string | null>(null);

  const fetchBoth = useCallback(() => Promise.all([
    fmApi<CheckResponse>(`parcels/${parcelId}/boundary-check`),
    fmApi<{ versions: Version[] }>(`parcels/${parcelId}/boundary-versions`),
  ]), [parcelId]);

  /** Reload after a decision. */
  const load = useCallback(async () => {
    try {
      const [c, v] = await fetchBoth();
      setData(c);
      setVersions(v.versions);
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not load the boundary check');
    }
  }, [fetchBoth]);

  useEffect(() => {
    let off = false;
    fetchBoth()
      .then(([c, v]) => { if (!off) { setData(c); setVersions(v.versions); } })
      .catch((e) => { if (!off) setErr(e instanceof Error ? e.message : 'Could not load the boundary check'); });
    return () => { off = true; };
  }, [fetchBoth]);

  if (err) return null;
  if (!data) return null;
  const latest = data.latest;

  const decide = async (action: 'accept' | 'reject' | 'ask-farmer', note: string) => {
    await postJson(`parcels/${parcelId}/boundary-check/${latest!.check_id}/${action}`, { note: note || null });
    await load();
    if (action === 'accept') onChanged?.();
  };

  return (
    <Card title="Boundary check" eyebrow={`Boundary version ${data.boundary_version}`}
          subtitle={latest ? `From the satellite run of ${fmtDate(latest.as_of)}: do the field’s pixels fit the drawn line?`
            : 'Checked on each full monitoring run once the crop canopy is visible.'}>
      {!latest ? (
        <p className="text-[13px] text-ink-muted">No boundary check yet. It comes with the next full monitoring run.</p>
      ) : (
        <BoundaryReview check={latest} drawn={drawn} onDecide={decide} />
      )}
      {(data.history.length > 0 || versions.length > 1) && (
        <details className="mt-3 text-[12.5px] text-ink-2">
          <summary className="cursor-pointer select-none font-medium text-ink">History</summary>
          {versions.length > 1 && (
            <ul className="mt-1.5 space-y-0.5">
              {versions.map((v) => (
                <li key={v.version}>Version {v.version}: {v.source.replace('_', ' ')}{v.confirmed_by ? ` by ${v.confirmed_by}` : ''} · {fmtDate(v.created_at)}
                  {v.area_ha != null ? ` · ${v.area_ha.toFixed(2)} ha` : ''}</li>
              ))}
            </ul>
          )}
          {data.history.length > 0 && (
            <ul className="mt-1.5 space-y-0.5">
              {data.history.map((h) => (
                <li key={h.check_id}>{fmtDate(h.as_of)}: {h.status.replace('_', ' ')}{h.decision ? ` · ${h.decision.replace('_', ' ')}` : ''}</li>
              ))}
            </ul>
          )}
        </details>
      )}
    </Card>
  );
}
