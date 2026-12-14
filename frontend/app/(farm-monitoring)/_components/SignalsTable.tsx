'use client';

/**
 * "As published": the farm's signals exactly as the API returns them (GET /v1/parcels/{id}/signals),
 * one row per value with its provenance badge. Loaded only when opened.
 */

import { useState } from 'react';
import { SignalBadge, type Signal } from '../../components/signals/SignalBadge';
import { fmApi } from '../_lib/api';
import { Card, fmtDate, sentenceCase } from './ui';

const CATEGORY: Record<string, string> = {
  condition: 'Condition', exposure: 'Exposure', impact: 'Impact', risk_window: 'Risk window',
};

function show(s: Signal): string {
  const v = s.value;
  if (v == null) return s.status === 'withheld' ? 'withheld' : '—';
  if (typeof v === 'number') return `${Number.isInteger(v) ? v : v.toFixed(2)}${s.unit && s.unit !== 'ratio' && s.unit !== 'date' ? ` ${s.unit.replace('degC_days', '°C·d')}` : ''}`;
  if (s.unit === 'date') return fmtDate(String(v), false);
  return sentenceCase(String(v));
}

export function SignalsTable({ parcelId }: { parcelId: string }) {
  const [rows, setRows] = useState<Signal[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  const load = async () => {
    setOpen((v) => !v);
    if (rows || open) return;
    try {
      const out = await fmApi<{ signals: Signal[] }>(`parcels/${parcelId}/signals`);
      setRows(out.signals);
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Could not load the signals');
    }
  };

  return (
    <Card title="As published to partners" eyebrow="Signal envelope (API)"
          subtitle="Every value for this farm as the API and webhooks deliver it: what it describes, where it comes from and how sure it is."
          action={<button type="button" onClick={() => void load()} className="text-[13px] font-medium text-accent hover:underline">{open ? 'Hide' : 'Show'}</button>}>
      {!open ? null : err ? <p className="text-[13px] text-bad">{err}</p> : !rows ? <p className="text-[13px] text-ink-muted">Loading…</p> : (
        <div className="overflow-x-auto rounded-[10px] border border-rule">
          <table className="w-full text-[13px]">
            <thead className="bg-paper-raised text-left text-ink-2">
              <tr><th className="px-3 py-2">Signal</th><th className="px-3 py-2">Value</th><th className="px-3 py-2">Period</th>
                <th className="px-3 py-2">Type</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Provenance</th></tr>
            </thead>
            <tbody className="divide-y divide-rule">
              {rows.map((s, i) => (
                <tr key={`${s.indicator}-${i}`}>
                  <td className="px-3 py-2 font-mono text-[12px] text-ink">{s.indicator}</td>
                  <td className="px-3 py-2 text-ink">{show(s)}</td>
                  <td className="px-3 py-2 whitespace-nowrap text-ink-2">
                    {s.period?.start ? fmtDate(s.period.start, false) : '—'}{s.period?.end && s.period.end !== s.period.start ? ` → ${fmtDate(s.period.end, false)}` : ''}
                  </td>
                  <td className="px-3 py-2 text-ink-2">{CATEGORY[s.category ?? ''] ?? s.category ?? '—'}</td>
                  <td className="px-3 py-2 text-ink-2">{s.status ?? '—'}</td>
                  <td className="px-3 py-2"><SignalBadge signal={s} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
