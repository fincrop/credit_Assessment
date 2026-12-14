'use client';

/**
 * Where a run's crop knowledge came from (Knowledge Library, CLAUDE.md §4.14).
 *
 * Every crop-dependent output carries a readiness level (L0-L4) and the scopes
 * of the fallback chain that answered (national -> state -> zone -> taluka).
 * The badge shows the level; the popover shows the scopes and what the level
 * means, so a template answer is never mistaken for a calibrated one.
 * Shared by Farm Monitoring and Classification & Monitoring.
 */

import { useEffect, useRef, useState } from 'react';

export interface CropKnowledge {
  readiness?: string;
  readiness_reason?: string;
  season?: string;
  pack_version?: string;
  scopes?: string[];
  yield_window?: { das: [number, number]; source: string };
  stage_clock?: string;
  base_temp_c?: number | null;
}

export interface KnowledgeInfo {
  zone_id?: string | null;
  matched_by?: string | null;
  state?: string | null;
  season?: string | null;
  crops?: Record<string, CropKnowledge>;
  onset_rule?: { source?: string; anchors_sowing?: boolean; [k: string]: unknown };
  water_balance?: { awc_mm?: number; kc?: number; source?: string; status?: string; scope?: string; note?: string };
}

/** "pack:zone:MH-marathwada" -> "zone · MH-marathwada"; "generic_default" -> "generic default". */
function sourceText(s?: string): string {
  if (!s) return '—';
  if (s === 'generic_default') return 'generic default (no crop value)';
  if (s === 'default') return 'default (no local value)';
  return scopeText(s.replace(/^pack:/, ''));
}

const LEVELS: Record<string, { label: string; text: string; tone: string }> = {
  L0: { label: 'L0 · no crop knowledge', tone: 'bg-bad-bg text-bad',
    text: 'The library has no usable values for this crop and season; crop-specific outputs are withheld.' },
  L1: { label: 'L1 · template', tone: 'bg-warn-bg text-warn',
    text: 'Inherited or template values (national or generic), not yet reviewed for this place.' },
  L2: { label: 'L2 · reviewed', tone: 'bg-info-bg text-info',
    text: 'Literature-sourced values reviewed by an agronomist.' },
  L3: { label: 'L3 · calibrated', tone: 'bg-ok-bg text-ok',
    text: 'Values calibrated on labelled fields.' },
  L4: { label: 'L4 · validated', tone: 'bg-ok-bg text-ok',
    text: 'Passes spatially blocked validation at 85% or more.' },
};

const MATCHED: Record<string, string> = {
  zone_id: 'agro-climatic zone',
  taluka: 'taluka',
  district: 'district',
  state: 'state',
  none: 'no agro-climatic zone matched (state and national packs still apply where they exist)',
  legacy_default: 'legacy default (Marathwada, no location given)',
};

const REASON: Record<string, string> = {
  required_blocks_not_local: 'the required values come from a national or generic pack, not a local one',
  reviewed: 'values reviewed by an agronomist',
  calibrated: 'calibrated on labelled fields',
  validated: 'passed blocked validation',
  required_blocks_empty: 'required values are empty',
  unknown_crop: 'crop unknown',
  crop_not_in_library: 'crop not in the library',
  season_not_in_library: 'season not in the library',
  not_in_library: 'crop not in the library',
};

function reasonText(r?: string): string {
  if (!r) return '';
  if (r.startsWith('weakest_status:')) return `the weakest value is still "${r.split(':')[1]}" (not reviewed)`;
  if (r.startsWith('missing_required_blocks:')) return `missing values: ${r.split(':')[1].replace(/,/g, ', ')}`;
  return REASON[r] ?? r.replace(/_/g, ' ');
}

/** "Cotton@state:Telangana" -> "state · Telangana" */
function scopeText(s: string): string {
  const after = s.includes('@') ? s.split('@')[1] : s;
  const [level, id] = after.split(':');
  return id && id !== level ? `${level} · ${id}` : level;
}

export function KnowledgeBadge({ knowledge, crop }: { knowledge?: KnowledgeInfo | null; crop?: string | null }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', esc); };
  }, [open]);

  if (!knowledge) return null;
  const crops = knowledge.crops ?? {};
  const key = crop && crops[crop] ? crop
    : Object.keys(crops).find((k) => k.toLowerCase() === String(crop ?? '').toLowerCase()) ?? Object.keys(crops)[0];
  const ck = key ? crops[key] : undefined;
  const level = ck?.readiness ?? 'L0';
  const lv = LEVELS[level] ?? { label: level, text: '', tone: 'bg-rule-soft text-ink-2' };
  const matched = MATCHED[knowledge.matched_by ?? 'none'] ?? knowledge.matched_by ?? '—';

  return (
    <div ref={box} className="relative inline-flex">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-haspopup="dialog"
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] font-semibold ${lv.tone}`}
              title="Where this farm's crop knowledge comes from">
        Knowledge {lv.label}
      </button>
      {open && (
        <div role="dialog" aria-label="Crop knowledge source"
             className="absolute left-0 top-full z-[1300] mt-2 w-[340px] rounded-[14px] border border-rule bg-card p-3.5 text-[13px] shadow-overlay">
          <p className="font-semibold text-ink">{key ?? 'Crop'} · {lv.label}</p>
          <p className="mt-1 text-ink-2">{lv.text}</p>
          {ck?.readiness_reason && <p className="mt-1 text-ink-muted">Why: {reasonText(ck.readiness_reason)}.</p>}
          <dl className="mt-2.5 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
            <dt className="text-ink-muted">Place matched by</dt><dd className="text-ink">{matched}</dd>
            {knowledge.state && (<><dt className="text-ink-muted">State</dt><dd className="text-ink">{knowledge.state}</dd></>)}
            {knowledge.zone_id && (<><dt className="text-ink-muted">Zone</dt><dd className="text-ink">{knowledge.zone_id}</dd></>)}
            {(ck?.season || knowledge.season) && (<><dt className="text-ink-muted">Season</dt><dd className="text-ink">{ck?.season ?? knowledge.season}</dd></>)}
            {knowledge.onset_rule?.source && (<><dt className="text-ink-muted">Onset rule</dt><dd className="text-ink">{String(knowledge.onset_rule.source).replace(/_/g, ' ')}</dd></>)}
            {ck?.yield_window && (
              <>
                <dt className="text-ink-muted">Yield window</dt>
                <dd className="text-ink">day {ck.yield_window.das[0]}–{ck.yield_window.das[1]} · {sourceText(ck.yield_window.source)}</dd>
              </>
            )}
            {ck?.stage_clock && (
              <>
                <dt className="text-ink-muted">Stage clock</dt>
                <dd className="text-ink">
                  {ck.stage_clock === 'gdd' ? 'Thermal time (GDD)' : 'Days after sowing'}
                  {ck.base_temp_c != null ? ` · GDD base ${ck.base_temp_c} °C` : ''}
                </dd>
              </>
            )}
            {knowledge.water_balance?.awc_mm != null && (
              <>
                <dt className="text-ink-muted">Soil-water bucket</dt>
                <dd className="text-ink" title={knowledge.water_balance.note}>
                  {knowledge.water_balance.awc_mm} mm, Kc {knowledge.water_balance.kc} · {sourceText(knowledge.water_balance.scope)}
                  {knowledge.water_balance.status ? ` (${knowledge.water_balance.status})` : ''}
                </dd>
              </>
            )}
            {ck?.pack_version && (<><dt className="text-ink-muted">Pack version</dt><dd className="font-mono text-ink">{ck.pack_version}</dd></>)}
          </dl>
          {!!ck?.scopes?.length && (
            <>
              <p className="label-mono mt-2.5 text-[10px]">Packs used, general to specific</p>
              <ul className="mt-1 flex flex-wrap gap-1">
                {ck.scopes.map((s) => <li key={s} className="rounded-md bg-paper-raised px-1.5 py-0.5 text-[12px] text-ink-2">{scopeText(s)}</li>)}
              </ul>
            </>
          )}
        </div>
      )}
    </div>
  );
}
