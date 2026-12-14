'use client';

/**
 * Boundary check review (S18). Shared by Farm Monitoring (parcel page, with Accept / Reject /
 * Ask farmer) and Classification & Monitoring (field cards, read-only).
 *
 * The check only suggests: the boundary changes when a person accepts. It says that an area of
 * the line behaves differently from the crop, never why.
 */

import dynamic from 'next/dynamic';
import { useState } from 'react';
import { GROUP_STYLE, LINE_SUGGESTED, type GroupFeature } from './boundaryStyle';

const BoundaryMap = dynamic(() => import('./BoundaryMapInner'), {
  ssr: false,
  loading: () => <div className="grid h-[300px] place-items-center rounded-[10px] border border-rule text-[13px] text-ink-muted">Loading map…</div>,
});

type Geom = { type?: string; coordinates?: unknown } | null | undefined;

export interface BoundaryCheckView {
  check_id?: string;
  status: string;
  reason?: string;
  review_stage?: 'none' | 'provisional' | 'suggested' | string;
  shares?: Record<string, number>;
  effective_pixels?: number;
  inside_pixels?: number;
  extension_pixels?: number;
  adjoining_pixels?: number;
  shift_m?: number[] | null;
  zones?: Array<{ kind: string; share: number; pixels?: number; greenup?: string | null }>;
  suggested_geometry?: Geom;
  groups?: { type: 'FeatureCollection'; features: GroupFeature[] } | null;
  as_of?: string;
  decision?: string | null;
  decided_by?: string | null;
  decision_note?: string | null;
  pixel_class?: string;
  boundary_version?: number;
  method_version?: string;
}

export const BOUNDARY_STATUS: Record<string, { label: string; tone: string; text: string }> = {
  consistent: { label: 'Boundary fits the crop', tone: 'bg-ok-bg text-ok', text: 'The crop fills the line.' },
  mixed_sowing: { label: 'Two sowing dates', tone: 'bg-info-bg text-info', text: 'Two parts of the field were sown weeks apart; each is followed as its own zone.' },
  foreign_area: { label: 'Other land inside', tone: 'bg-warn-bg text-warn', text: 'Part of the line is another crop or not crop (bund, trees, fallow, a neighbour’s field).' },
  extends_beyond: { label: 'Field runs past the line', tone: 'bg-warn-bg text-warn', text: 'The same crop continues outside the drawn line.' },
  displaced: { label: 'Line looks shifted', tone: 'bg-warn-bg text-warn', text: 'Moving the line a little fits the crop clearly better (GPS or drawing offset).' },
  mismatch: { label: 'Crop does not match', tone: 'bg-bad-bg text-bad', text: 'Most of the line does not show the declared crop: check the crop or the place.' },
  too_early: { label: 'Too early to check', tone: 'bg-rule-soft text-ink-2', text: 'The crop canopy is not visible yet.' },
  insufficient_data: { label: 'Not enough clear looks', tone: 'bg-rule-soft text-ink-2', text: 'Too few cloud-free satellite looks of this field.' },
  not_assessed: { label: 'Too small to check', tone: 'bg-rule-soft text-ink-2', text: 'Plot too small for a pixel-level check.' },
};

const STAGE: Record<string, string> = {
  suggested: 'Two runs in a row agree: ready for review.',
  provisional: 'Seen once: waits for the next run to confirm before it is queued.',
};

export function BoundaryStatusChip({ status, stage }: { status?: string | null; stage?: string | null }) {
  if (!status) return null;
  const s = BOUNDARY_STATUS[status] ?? { label: status, tone: 'bg-rule-soft text-ink-2', text: '' };
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] font-semibold ${s.tone}`} title={s.text}>
      {s.label}{stage === 'suggested' ? ' · review' : ''}
    </span>
  );
}

export function BoundaryReview({ check, drawn, onDecide, compact = false }: {
  check: BoundaryCheckView;
  drawn?: Geom;
  /** Present only where a person may decide (registered parcels). */
  onDecide?: (action: 'accept' | 'reject' | 'ask-farmer', note: string) => Promise<void>;
  compact?: boolean;
}) {
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const s = BOUNDARY_STATUS[check.status] ?? { label: check.status, tone: 'bg-rule-soft text-ink-2', text: '' };
  const finding = !['consistent', 'too_early', 'insufficient_data', 'not_assessed'].includes(check.status);
  const shares = Object.entries(check.shares ?? {}).filter(([k, v]) => v > 0 && k !== 'unobserved');
  const groups = check.groups?.features ?? [];
  const canDecide = !!onDecide && finding && !check.decision;

  const act = async (a: 'accept' | 'reject' | 'ask-farmer') => {
    if (!onDecide) return;
    setBusy(true); setErr(null);
    try { await onDecide(a, note.trim()); } catch (e) { setErr(e instanceof Error ? e.message : 'Could not save'); } finally { setBusy(false); }
  };

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <BoundaryStatusChip status={check.status} stage={check.review_stage} />
        <span className="text-[13px] text-ink-2">{check.reason || s.text}</span>
      </div>
      {finding && check.review_stage && STAGE[check.review_stage] && !check.decision && (
        <p className="text-[12.5px] text-ink-muted">{STAGE[check.review_stage]}</p>
      )}
      {check.decision && (
        <p className="rounded-md bg-paper-raised px-2.5 py-1.5 text-[12.5px] text-ink-2">
          Decided: <b className="text-ink">{check.decision.replace('_', ' ')}</b>{check.decided_by ? ` by ${check.decided_by}` : ''}
          {check.decision_note ? ` · “${check.decision_note}”` : ''}
        </p>
      )}

      {shares.length > 0 && (
        <div>
          <div className="flex h-2.5 overflow-hidden rounded-full bg-rule-soft" role="img"
               aria-label={shares.map(([k, v]) => `${GROUP_STYLE[k]?.label ?? k} ${Math.round(v * 100)}%`).join(', ')}>
            {shares.map(([k, v]) => (
              <span key={k} style={{ width: `${v * 100}%`, background: GROUP_STYLE[k]?.color ?? '#C9D2CD' }} />
            ))}
          </div>
          <ul className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-2">
            {shares.map(([k, v]) => (
              <li key={k} className="flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: GROUP_STYLE[k]?.color ?? '#C9D2CD' }} />
                {GROUP_STYLE[k]?.label ?? k} {Math.round(v * 100)}%
              </li>
            ))}
          </ul>
        </div>
      )}

      {(check.zones?.length ?? 0) > 0 && (
        <p className="text-[12.5px] text-ink-2">
          Zones: {check.zones!.map((z) => `${z.kind === 'main' ? 'main' : 'second sowing'} ${Math.round(z.share * 100)}%${z.greenup ? ` (green-up ${z.greenup})` : ''}`).join(' · ')}
        </p>
      )}
      {check.shift_m && <p className="text-[12.5px] text-ink-2">Suggested shift: {Math.abs(check.shift_m[0])} m {check.shift_m[0] >= 0 ? 'south' : 'north'}{check.shift_m[1] ? `, ${Math.abs(check.shift_m[1])} m ${check.shift_m[1] > 0 ? 'east' : 'west'}` : ''}.</p>}

      {(drawn || check.suggested_geometry || groups.length > 0) && (
        <>
          <BoundaryMap drawn={drawn} suggested={check.suggested_geometry} groups={groups} height={compact ? 220 : 300} />
          <ul className="flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-ink-2" aria-label="Map legend">
            {drawn && <li className="flex items-center gap-1.5"><span className="inline-block w-5 border-t-2 border-dashed" style={{ borderColor: '#4A5A54' }} />Drawn line <span className="text-ink-muted">(white on the map)</span></li>}
            {check.suggested_geometry && <li className="flex items-center gap-1.5"><span className="inline-block h-[3px] w-5" style={{ background: LINE_SUGGESTED }} />Suggested line</li>}
            {groups.length > 0 && Object.entries(GROUP_STYLE).filter(([k]) => groups.some((g) => g.properties.group === k)).map(([k, v]) => (
              <li key={k} className="flex items-center gap-1.5"><span className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: v.color }} />{v.label}</li>
            ))}
          </ul>
        </>
      )}

      {canDecide && (
        <div className="flex flex-col gap-2 rounded-[10px] border border-rule bg-paper-raised p-3">
          <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={500} placeholder="Note (optional): what you checked"
                 className="h-9 rounded-lg border border-rule-strong bg-card px-3 text-[13px] text-ink outline-none focus:border-ink-muted" />
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy || !check.suggested_geometry} onClick={() => void act('accept')}
                    className="inline-flex h-9 items-center rounded-lg bg-brand px-3 text-[13px] font-semibold text-brand-ink hover:bg-brand-hover disabled:opacity-50"
                    title={check.suggested_geometry ? 'Make the suggested line this farm’s boundary (a new version; the old one is kept)' : 'No suggested line for this finding'}>
              Accept suggested line
            </button>
            <button type="button" disabled={busy} onClick={() => void act('reject')}
                    className="inline-flex h-9 items-center rounded-lg border border-rule-strong bg-card px-3 text-[13px] text-ink hover:border-ink-muted">
              The drawn line is right
            </button>
            <button type="button" disabled={busy} onClick={() => void act('ask-farmer')}
                    className="inline-flex h-9 items-center rounded-lg border border-rule-strong bg-card px-3 text-[13px] text-ink hover:border-ink-muted">
              Ask the farmer
            </button>
          </div>
          {!check.suggested_geometry && <p className="text-[12px] text-ink-muted">This finding has no suggested line (two sowing dates or a crop mismatch): confirm the line or ask the farmer.</p>}
          {err && <p className="text-[12px] text-bad">{err}</p>}
        </div>
      )}
      <p className="text-[12px] text-ink-muted">
        A suggestion only: the boundary changes when a person accepts, and the old line is kept. The check says where the
        satellite pixels behave differently from the crop, never why.
      </p>
    </div>
  );
}
