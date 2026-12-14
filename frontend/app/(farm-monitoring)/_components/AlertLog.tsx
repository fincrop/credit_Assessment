'use client';

/**
 * Alert log (C8): every alert on the farm, with its evidence tier and, for weather exposure,
 * whether the crop then fell behind similar fields (S16). Risk windows, never detections;
 * exposure and impact are shown separately and no cause is claimed.
 */

import { SignalBadge } from '../../components/signals/SignalBadge';
import { Card, SeverityChip, fmtDate, sentenceCase, titleCase, todayIso } from './ui';
import type { ParcelAlert } from '../_lib/types';

const KIND: Record<string, string> = {
  pest_risk_window: 'Pest risk window',
  disease_risk_window: 'Disease risk window',
  heat_stress_window: 'Heat at a sensitive stage',
  cold_stress_window: 'Cold at a sensitive stage',
  heat: 'Heat (forecast)',
  heavy_rain: 'Heavy rain (forecast)',
  dry_spell: 'Dry spell (forecast)',
};

const IMPACT: Record<string, { label: string; tone: string; help: string }> = {
  yes: { label: 'Fell behind', tone: 'bg-warn-bg text-warn', help: 'A clear look after this weather showed the canopy behind similar fields. Cause not confirmed.' },
  no: { label: 'No decline seen', tone: 'bg-ok-bg text-ok', help: 'Clear looks after this weather stayed in line with similar fields.' },
  not_seen_yet: { label: 'Waiting for a clear look', tone: 'bg-rule-soft text-ink-2', help: 'No clear satellite look yet in the follow-up weeks.' },
  not_seen: { label: 'No clear look', tone: 'bg-rule-soft text-ink-2', help: 'The follow-up weeks passed without a clear look.' },
  pending: { label: 'Forecast, not yet', tone: 'bg-rule-soft text-ink-2', help: 'The window rests on forecast days.' },
  not_assessed: { label: 'Village context only', tone: 'bg-rule-soft text-ink-2', help: 'Plot too small for its own health score.' },
};

export function AlertLog({ alerts }: { alerts: ParcelAlert[] }) {
  const t = todayIso();
  const rows = [...alerts].sort((a, b) => (a.starts < b.starts ? 1 : -1));
  const exposureN = rows.filter((a) => (a.evidence as { impact?: unknown } | undefined)?.impact).length;
  return (
    <Card title="Alert log" eyebrow="Risk windows and weather exposure"
          subtitle={`${rows.length} alert${rows.length === 1 ? '' : 's'} this season${exposureN ? ` · ${exposureN} with an impact check` : ''}. Each is what reaches the partner through the API and webhooks.`}>
      {rows.length === 0 ? <p className="text-[13px] text-ink-muted">No alerts this season.</p> : (
        <div className="overflow-x-auto rounded-[10px] border border-rule">
          <table className="w-full text-[13px]">
            <thead className="bg-paper-raised text-left text-ink-2">
              <tr><th className="px-3 py-2">Alert</th><th className="px-3 py-2">Window</th><th className="px-3 py-2">Stage</th>
                <th className="px-3 py-2">Severity</th><th className="px-3 py-2">Evidence</th><th className="px-3 py-2">After the weather</th>
                <th className="px-3 py-2">Webhook</th></tr>
            </thead>
            <tbody className="divide-y divide-rule">
              {rows.map((a) => {
                const ev = (a.evidence ?? {}) as { tier?: string; impact?: { impact_observed?: string; look_date?: string }; forecast?: boolean; source?: string; rule_status?: string };
                const imp = ev.impact?.impact_observed ? IMPACT[ev.impact.impact_observed] : null;
                const open = a.starts <= t && a.expires >= t;
                return (
                  <tr key={a.alert_id}>
                    <td className="px-3 py-2">
                      <span className="font-medium text-ink">{a.agent ? sentenceCase(a.agent) : titleCase(a.type)}</span>
                      <span className="block text-[12px] text-ink-muted">{KIND[a.type] ?? titleCase(a.type)}{open ? ' · open now' : ''}</span>
                    </td>
                    <td className="px-3 py-2 whitespace-nowrap">{fmtDate(a.starts, false)} → {fmtDate(a.expires, false)}</td>
                    <td className="px-3 py-2 text-ink-2">{a.stage ? sentenceCase(a.stage) : '—'}</td>
                    <td className="px-3 py-2"><SeverityChip severity={a.severity} /></td>
                    <td className="px-3 py-2">
                      <SignalBadge compact signal={{ indicator: a.type, evidence: ev.tier ?? (ev.forecast ? 'weather (forecast)' : 'weather'),
                        support: 'parcel', source: ev.source ?? a.rule_id ?? undefined, knowledge_level: ev.rule_status,
                        period: { start: a.starts, end: a.expires }, note: a.note }} />
                    </td>
                    <td className="px-3 py-2">
                      {imp ? <span title={imp.help} className={`rounded-full px-2 py-0.5 text-[12px] font-medium ${imp.tone}`}>
                        {imp.label}{ev.impact?.look_date ? ` (${fmtDate(ev.impact.look_date, false)})` : ''}</span>
                        : <span className="text-[12px] text-ink-muted">{a.type.endsWith('risk_window') ? 'not checked (pest / disease)' : '—'}</span>}
                    </td>
                    <td className="px-3 py-2 text-[12px] text-ink-2">{a.delivered_at ? `sent ${fmtDate(a.delivered_at, false)}` : '—'}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="mt-2 text-[12px] text-ink-muted">
        Risk windows say the weather and the crop stage favour a pest, a disease or heat / cold damage; they are not detections.
        “After the weather” compares the next clear satellite looks with similar fields; it does not name a cause. Pest and disease
        windows are not checked this way.
      </p>
    </Card>
  );
}
