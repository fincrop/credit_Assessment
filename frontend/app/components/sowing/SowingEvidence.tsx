'use client';

/**
 * What the satellite and the rain said about sowing (S9), on click: rain onset, each cue with the
 * sowing date it implies and its spread, the satellite-only estimate, and the radar looks per orbit
 * track with the gap before emergence. Shared by the Farm Monitoring parcel page and the
 * Classification & Monitoring field cards.
 */

import { useEffect, useRef, useState } from 'react';

export interface SowingCue { family: string; sowing?: string | null; sigma_days?: number | null; used?: boolean; detail?: string }
export interface RadarTrack { track: string; looks: number; emergence?: string | null }
export interface SowingEvidenceData {
  onset?: { date?: string | null; note?: string | null } | null;
  regime?: string;
  cues?: SowingCue[];
  satellite_only?: { status?: string; date?: string | null; p10?: string | null; p90?: string | null; note?: string } | null;
  radar?: {
    looks?: number; median_revisit_days?: number | null; emergence?: string | null; previous_look?: string | null;
    gap_days?: number | null; lag_days?: number | null; tracks?: RadarTrack[];
  } | null;
}

const CUE_LABEL: Record<string, string> = {
  optical_fit: 'Optical curve fit',
  optical_sos: 'Optical green-up',
  radar: 'Radar emergence',
};

const fmt = (d?: string | null) =>
  d ? new Date(`${d}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) : '—';

function trackLabel(t: string) {
  const [pass, orbit] = t.split(' ');
  return `${pass === 'ASCENDING' ? 'Ascending' : pass === 'DESCENDING' ? 'Descending' : pass} · orbit ${orbit ?? '?'}`;
}

export function SowingEvidence({ evidence, label = 'Evidence' }: { evidence?: SowingEvidenceData | null; label?: string }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', esc); };
  }, [open]);
  if (!evidence) return null;
  const cues = evidence.cues ?? [];
  const radar = evidence.radar;
  const so = evidence.satellite_only;
  return (
    <span ref={box} className="relative inline-flex">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
              className="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-info-bg px-1.5 py-0.5 text-[11px] font-medium text-info"
              title="Which satellite and rain cues dated the sowing">
        {label}: {cues.length ? cues.map((c) => CUE_LABEL[c.family]?.split(' ')[0] ?? c.family).join(' + ') : 'no cue'}
        {radar?.looks ? ` · ${radar.looks} radar looks` : ''}
      </button>
      {open && (
        <span role="dialog" aria-label="Sowing evidence"
              className="absolute left-0 top-full z-[1300] mt-1.5 w-[330px] rounded-[12px] border border-rule bg-card p-3 text-left text-[12.5px] shadow-overlay">
          <span className="mb-1.5 block text-[12.5px] font-semibold text-ink">Sowing evidence</span>
          <span className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
            <span className="text-ink-muted">Rain onset</span>
            <span className="text-ink" title={evidence.onset?.note ?? undefined}>{evidence.onset?.date ? fmt(evidence.onset.date) : 'not reached / not used'}</span>
            {cues.map((c, i) => (
              <span key={`${c.family}-${i}`} className="contents">
                <span className="text-ink-muted">{CUE_LABEL[c.family] ?? c.family}</span>
                <span className={c.used ? 'text-ink' : 'text-ink-muted line-through'} title={c.detail || undefined}>
                  sown ~{fmt(c.sowing)}{c.sigma_days != null ? ` ± ${Math.round(c.sigma_days)} d` : ''}{c.used ? '' : ' (outlier)'}
                </span>
              </span>
            ))}
            {so && (
              <>
                <span className="text-ink-muted">Satellite alone</span>
                <span className="text-ink">
                  {so.status === 'estimated' ? `${fmt(so.date)} (${fmt(so.p10)}–${fmt(so.p90)})`
                    : so.status === 'insufficient_evidence' ? `window ${fmt(so.p10)}–${fmt(so.p90)}, too wide for a date`
                      : so.status === 'before_window' ? 'canopy already up when imagery starts' : 'no cue'}
                </span>
              </>
            )}
          </span>
          {radar && (
            <span className="mt-2 block border-t border-rule-soft pt-2">
              <span className="block text-ink-2">
                Radar (Sentinel-1): {radar.looks ?? 0} looks
                {radar.median_revisit_days != null ? `, one every ${Math.round(radar.median_revisit_days)} days` : ''}.
                {radar.emergence
                  ? ` Canopy first seen ${fmt(radar.emergence)}${radar.gap_days != null ? `, ${radar.gap_days} d after the look before` : ''}; about ${radar.lag_days ?? '?'} d after sowing for this crop.`
                  : ' No bare-to-canopy change seen.'}
              </span>
              <span className="mt-1 grid grid-cols-[1fr_auto_auto] gap-x-3 gap-y-0.5">
                <span className="label-mono text-[10px]">Track</span>
                <span className="label-mono text-[10px]">Looks</span>
                <span className="label-mono text-[10px]">Emergence</span>
                {(radar.tracks ?? []).map((t) => (
                  <span key={t.track} className="contents">
                    <span className="text-ink">{trackLabel(t.track)}</span>
                    <span className="text-right tabular-nums text-ink">{t.looks}</span>
                    <span className="text-ink-2">{t.emergence ? fmt(t.emergence) : '—'}</span>
                  </span>
                ))}
              </span>
            </span>
          )}
          <span className="mt-2 block text-[11.5px] text-ink-muted">
            A wider gap between radar looks widens the radar cue. A farm record, when given, still sets the date.
          </span>
        </span>
      )}
    </span>
  );
}
