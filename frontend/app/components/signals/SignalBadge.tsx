'use client';

/**
 * One published value's provenance (S8 + S15 signal envelope): evidence and support at a glance,
 * the rest (source, knowledge level, confidence, method version, period) on click.
 * Shared by the farm page, the alert log and the village cards.
 */

import { useEffect, useRef, useState } from 'react';

export interface Signal {
  indicator: string;
  value: unknown;
  unit?: string | null;
  period?: { start?: string | null; end?: string | null };
  support?: 'parcel' | 'village' | string;
  category?: string;
  status?: string | null;
  confidence?: string | null;
  evidence?: string | null;
  source?: string | null;
  knowledge_level?: string | null;
  method_version?: string | null;
  note?: string | null;
  [k: string]: unknown;
}

const EVIDENCE_TONE: Record<string, string> = {
  satellite: 'bg-info-bg text-info',
  'satellite+weather': 'bg-info-bg text-info',
  weather: 'bg-rule-soft text-ink-2',
  'weather (forecast)': 'bg-warn-bg text-warn',
  declared: 'bg-paper-raised text-ink-2',
  'soil map': 'bg-rule-soft text-ink-2',
  ground: 'bg-ok-bg text-ok',
};

export function SignalBadge({ signal, compact = false }: { signal: Partial<Signal>; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);
  const ev = signal.evidence ?? 'unknown';
  const rows: Array<[string, unknown]> = [
    ['Evidence', signal.evidence], ['Describes', signal.support === 'village' ? 'the village' : signal.support === 'parcel' ? 'this farm' : signal.support],
    ['Category', signal.category], ['Confidence', signal.confidence], ['Source', signal.source],
    ['Knowledge level', signal.knowledge_level], ['Method version', signal.method_version],
    ['Period', signal.period?.start ? `${signal.period.start}${signal.period.end && signal.period.end !== signal.period.start ? ` → ${signal.period.end}` : ''}` : null],
  ];
  return (
    <span ref={box} className="relative inline-flex">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-expanded={open}
              className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-1.5 py-0.5 text-[11px] font-medium ${EVIDENCE_TONE[ev] ?? 'bg-rule-soft text-ink-2'}`}
              title="Where this value comes from">
        {ev}{!compact && signal.support ? ` · ${signal.support}` : ''}
      </button>
      {open && (
        <span role="dialog" className="absolute right-0 top-full z-[1300] mt-1.5 w-[300px] rounded-[12px] border border-rule bg-card p-3 text-left text-[12.5px] shadow-overlay">
          <span className="mb-1.5 block font-mono text-[12px] font-semibold text-ink">{signal.indicator}</span>
          <span className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5">
            {rows.filter(([, v]) => v != null && v !== '').map(([k, v]) => (
              <span key={k} className="contents"><span className="text-ink-muted">{k}</span><span className="break-words text-ink">{String(v)}</span></span>
            ))}
          </span>
          {signal.note && <span className="mt-1.5 block text-ink-2">{signal.note}</span>}
        </span>
      )}
    </span>
  );
}
