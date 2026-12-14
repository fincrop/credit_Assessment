'use client';

import type { ReactNode } from 'react';
import { STATUS_LABELS, STATUS_STYLES, type StressLook } from '../_lib/types';

export function fmtDate(iso?: string | null, withYear = true): string {
  if (!iso) return '—';
  return new Date(`${iso.slice(0, 10)}T00:00:00Z`).toLocaleDateString('en-IN', {
    day: 'numeric', month: 'short', ...(withYear ? { year: 'numeric' } : {}), timeZone: 'UTC',
  });
}

/** What people read as the farm's name: the readable code, then the client's own reference. */
export function farmName(p?: { farm_code?: string | null; external_ref?: string | null; parcel_id?: string } | null): string {
  return p?.farm_code || p?.external_ref || p?.parcel_id || '';
}

export function titleCase(s?: string | null): string {
  return s ? s.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) : '—';
}

/** "boll_opening" → "Boll opening" (sentence case, for chips and headings). */
/** Stage names that read wrongly on their own ("Fill" next to cloud-filled images). */
export const STAGE_WORDS: Record<string, string> = { fill: 'Grain / fruit fill' };

export function sentenceCase(s?: string | null): string {
  if (!s) return '—';
  const t = s.replace(/_/g, ' ').trim();
  if (STAGE_WORDS[t.toLowerCase()]) return STAGE_WORDS[t.toLowerCase()];
  return t.charAt(0).toUpperCase() + t.slice(1);
}

export function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

export function daysBetween(a: string, b: string): number {
  return Math.round((Date.parse(b) - Date.parse(a)) / 86400000);
}

/**
 * Look classes. `color` fills map fields and chart dots; `tone` picks the text
 * chip. Always shown with a label, never colour alone.
 */
export const LOOK_STYLE: Record<string, { label: string; color: string; tone: Tone }> = {
  healthy: { label: 'Healthy', color: '#2E8B57', tone: 'ok' },
  mild: { label: 'Mild stress', color: '#D9B23A', tone: 'warn' },
  moderate: { label: 'Moderate stress', color: '#E07B24', tone: 'warn' },
  severe: { label: 'Severe stress', color: '#C2410C', tone: 'bad' },
  establishing: { label: 'Establishing', color: '#A9B5AF', tone: 'neutral' },
  pre_sowing: { label: 'Before sowing', color: '#C9D2CD', tone: 'neutral' },
  not_compared: { label: 'Not compared', color: '#DDE3DF', tone: 'neutral' },
};

export const SCORED = ['healthy', 'mild', 'moderate', 'severe'];

export function latestScored(looks: StressLook[]): StressLook | undefined {
  return [...looks].reverse().find((l) => l.class && SCORED.includes(l.class));
}

/** Red-edge chlorophyll z against comparable fields. A canopy signal, never a nitrogen diagnosis. */
export function nutrientStatus(z: number | null | undefined): { label: string; color: string; text: string; tone: Tone } | null {
  if (z == null) return null;
  if (z >= -1) return { label: 'Adequate', color: '#2E8B57', tone: 'ok', text: 'Red-edge chlorophyll is in line with comparable fields.' };
  if (z >= -1.5) return { label: 'Below similar fields', color: '#E07B24', tone: 'warn', text: 'Red-edge chlorophyll is lower than similar fields.' };
  return { label: 'Low', color: '#C2410C', tone: 'bad', text: 'Red-edge chlorophyll is clearly lower than similar fields.' };
}

/* ------------------------------------------------------------------ primitives */

export type Tone = 'ok' | 'warn' | 'bad' | 'info' | 'neutral' | 'brand';

const TONE_CLASS: Record<Tone, string> = {
  ok: 'bg-ok-bg text-ok',
  warn: 'bg-warn-bg text-warn',
  bad: 'bg-bad-bg text-bad',
  info: 'bg-info-bg text-info',
  neutral: 'bg-rule-soft text-ink-2',
  brand: 'bg-[#EDF7D6] text-[#3B5A0E]',
};

/** Rounded status chip. Text carries the meaning; tone only reinforces it. */
export function Pill({ tone = 'neutral', children, className = '' }: { tone?: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-[3px] text-xs font-medium ${TONE_CLASS[tone]} ${className}`}>
      {children}
    </span>
  );
}

export function Card({ title, subtitle, action, children, className = '', eyebrow }: {
  title?: string; subtitle?: string; action?: ReactNode; children: ReactNode; className?: string; eyebrow?: string;
}) {
  return (
    <section className={`rounded-[14px] border border-rule bg-card p-5 ${className}`}>
      {(title || eyebrow || action) && (
        <div className="mb-4 flex items-start justify-between gap-3">
          <div className="min-w-0">
            {eyebrow && <p className="label-mono mb-1">{eyebrow}</p>}
            {title && <h2 className="text-[17px] font-semibold text-ink">{title}</h2>}
            {subtitle && <p className="mt-1 text-[13.5px] leading-snug text-ink-2">{subtitle}</p>}
          </div>
          {action}
        </div>
      )}
      {children}
    </section>
  );
}

export function Kpi({ label, value, hint, dot, trend, loading, tone }: {
  label: string; value: string; hint?: string; dot?: string; trend?: 'up' | 'down' | null; loading?: boolean; tone?: 'warn' | 'bad';
}) {
  return (
    <div className="min-w-0 rounded-[10px] bg-paper-raised px-3.5 py-3">
      <p className="label-mono truncate text-[10px]">{label}</p>
      {loading ? (
        <Skeleton className="mt-1.5 h-6 w-20" />
      ) : (
        <p className={`mt-0.5 flex min-w-0 items-center gap-1.5 font-display tabular text-xl font-semibold ${
          tone === 'bad' ? 'text-bad' : tone === 'warn' ? 'text-warn' : 'text-ink'
        }`}>
          {dot && <span className="inline-block h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: dot }} aria-hidden />}
          <span className="truncate">{value}</span>
          {trend && (
            <span className={`text-xs ${trend === 'up' ? 'text-ok' : 'text-accent-gold'}`} aria-label={trend === 'up' ? 'rising' : 'falling'}>
              {trend === 'up' ? '▲' : '▼'}
            </span>
          )}
        </p>
      )}
      {hint && !loading && <p className="truncate text-xs text-ink-muted">{hint}</p>}
    </div>
  );
}

export function Skeleton({ className = '' }: { className?: string }) {
  return <div className={`animate-pulse rounded bg-rule-soft ${className}`} />;
}

export function SkeletonBlock({ lines = 4 }: { lines?: number }) {
  return (
    <div className="space-y-2">
      {Array.from({ length: lines }).map((_, i) => (
        <Skeleton key={i} className={`h-3 ${i % 3 === 2 ? 'w-2/3' : 'w-full'}`} />
      ))}
    </div>
  );
}

export function Row({ k, v }: { k: string; v: ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-2">
      <dt className="text-ink-muted">{k}</dt>
      <dd className="text-right text-ink">{v}</dd>
    </div>
  );
}

export function ClassChip({ cls }: { cls?: string | null }) {
  const s = LOOK_STYLE[cls || ''];
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap">
      <span className="inline-block h-2 w-2 rounded-full" style={{ background: s?.color ?? '#C9D2CD' }} aria-hidden />
      {s?.label ?? titleCase(cls)}
    </span>
  );
}

export function SeverityChip({ severity }: { severity: string }) {
  const tone: Tone = severity === 'high' ? 'bad' : severity === 'moderate' ? 'warn' : 'neutral';
  return <Pill tone={tone}>{titleCase(severity)}</Pill>;
}

export function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`inline-flex shrink-0 items-center rounded-full px-2.5 py-[3px] text-xs font-medium ${STATUS_STYLES[status] ?? 'bg-rule-soft text-ink-2'}`}>
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}

/** Crop health chip; village-context and uncompared farms say so instead of guessing. */
export function HealthPill({ health, villageContext, monitored = true }: {
  health?: string | null; villageContext?: boolean; monitored?: boolean;
}) {
  if (!monitored) return <Pill tone="neutral">Not monitored yet</Pill>;
  if (villageContext) return <Pill tone="neutral">Village context only</Pill>;
  const s = health ? LOOK_STYLE[health] : null;
  if (!s) return <Pill tone="neutral">Not compared</Pill>;
  return (
    <Pill tone={s.tone}>
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: s.color }} aria-hidden />
      {s.label}
    </Pill>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: {
  tabs: Array<{ key: T; label: string; count?: number }>; value: T; onChange: (t: T) => void;
}) {
  return (
    <div role="tablist" className="mb-4 flex overflow-x-auto border-b border-rule">
      {tabs.map((t) => (
        <button key={t.key} type="button" role="tab" aria-selected={value === t.key} onClick={() => onChange(t.key)}
                className={`-mb-px whitespace-nowrap border-b-2 px-3.5 py-2.5 text-sm ${
                  value === t.key ? 'border-ink font-semibold text-ink' : 'border-transparent text-ink-2 hover:text-ink'
                }`}>
          {t.label}{t.count != null ? <span className="ml-1.5 font-normal text-ink-muted">{t.count}</span> : null}
        </button>
      ))}
    </div>
  );
}

/** Primary and secondary button looks, shared by the Farm Monitoring pages. */
export const BTN_PRIMARY =
  'inline-flex h-10 items-center justify-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover disabled:opacity-50';
export const BTN_SECONDARY =
  'inline-flex h-10 items-center justify-center rounded-lg border border-rule-strong bg-card px-3.5 text-sm text-ink hover:border-ink-muted disabled:opacity-50';
