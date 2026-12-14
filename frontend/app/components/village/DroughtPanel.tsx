'use client';

/**
 * Village drought panel (S3 + S13): one card per indicator, each with its own status.
 *
 * Indicators are never merged into one drought score. Rainfall and SPI describe exposure;
 * VCI, soil water and moisture adequacy describe impact. Thresholds and sources come from
 * the Knowledge Library (fi_knowledge drought/indicators.yaml) and are shown with each card.
 * Shared by Farm Monitoring (Village view, farm page) and Classification & Monitoring.
 */

export interface DroughtIndicator {
  value: number | null;
  status: 'normal' | 'watch' | 'alert' | 'unavailable' | string;
  label: string;
  unit: string;
  watch: number;
  alert: number;
  direction: 'below' | 'above' | string;
  source?: string;
  knowledge_status?: string;
  note?: string | null;
}

export interface DroughtPanelData {
  indicators?: Record<string, DroughtIndicator>;
  as_of?: string;
  season_start?: string;
  base_years?: string | null;
  rain_source?: string;
  note?: string;
}

const ORDER = ['rain_deviation_pct', 'spi_1', 'spi_3', 'dry_spell_days', 'vci_pct', 'soil_water_pct', 'mai_pct'];
const EXPOSURE = new Set(['rain_deviation_pct', 'spi_1', 'spi_3', 'dry_spell_days']);

const STATUS: Record<string, { label: string; tone: string; mark: string }> = {
  normal: { label: 'Normal', tone: 'bg-ok-bg text-ok', mark: '●' },
  watch: { label: 'Watch', tone: 'bg-warn-bg text-warn', mark: '▲' },
  alert: { label: 'Alert', tone: 'bg-bad-bg text-bad', mark: '■' },
  unavailable: { label: 'Not available', tone: 'bg-rule-soft text-ink-2', mark: '○' },
};

function fmt(v: number | null, unit: string): string {
  if (v == null) return '—';
  if (unit === 'SPI') return v.toFixed(2);
  if (unit === 'days') return `${Math.round(v)} d`;
  if (unit === '%') return `${Math.round(v)} %`;
  return `${v} ${unit}`;
}

function rule(i: DroughtIndicator): string {
  const op = i.direction === 'below' ? '≤' : '≥';
  const u = i.unit === 'SPI' ? '' : i.unit === 'days' ? ' d' : ` ${i.unit}`;
  return `watch ${op} ${i.watch}${u} · alert ${op} ${i.alert}${u}`;
}

/** Counts of indicators per status, for a compact summary. */
export function droughtCounts(d: DroughtPanelData | null | undefined): { alert: number; watch: number; normal: number; total: number } {
  const v = Object.values(d?.indicators ?? {});
  return {
    alert: v.filter((i) => i.status === 'alert').length,
    watch: v.filter((i) => i.status === 'watch').length,
    normal: v.filter((i) => i.status === 'normal').length,
    total: v.filter((i) => i.status !== 'unavailable').length,
  };
}

export function DroughtSummary({ drought }: { drought: DroughtPanelData | null | undefined }) {
  const c = droughtCounts(drought);
  if (!drought?.indicators) return <span className="text-ink-muted">No drought indicators yet</span>;
  if (!c.total) return <span className="text-ink-muted">Drought indicators not available</span>;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5 text-[12.5px]">
      {c.alert > 0 && <span className={`rounded-full px-2 py-0.5 font-semibold ${STATUS.alert.tone}`}>{c.alert} alert</span>}
      {c.watch > 0 && <span className={`rounded-full px-2 py-0.5 font-semibold ${STATUS.watch.tone}`}>{c.watch} watch</span>}
      {c.alert + c.watch === 0 && <span className={`rounded-full px-2 py-0.5 font-semibold ${STATUS.normal.tone}`}>all normal</span>}
      <span className="text-ink-muted">of {c.total} drought indicators</span>
    </span>
  );
}

export function DroughtPanel({ drought, compact = false }: { drought: DroughtPanelData | null | undefined; compact?: boolean }) {
  const ind = drought?.indicators;
  if (!ind) {
    return <p className="text-[13px] text-ink-muted">No drought indicators in this run. They come with the next monitoring run.</p>;
  }
  const keys = ORDER.filter((k) => ind[k]).concat(Object.keys(ind).filter((k) => !ORDER.includes(k)));
  const group = (exposure: boolean) => keys.filter((k) => EXPOSURE.has(k) === exposure);
  const card = (k: string) => {
    const i = ind[k];
    const s = STATUS[i.status] ?? STATUS.unavailable;
    return (
      <div key={k} className="flex min-w-0 flex-col gap-1 rounded-[10px] border border-rule bg-paper-raised px-3 py-2.5"
           title={[i.note, i.source ? `Source: ${i.source}` : ''].filter(Boolean).join(' · ')}>
        <span className="text-[11.5px] leading-snug text-ink-2">{i.label}</span>
        <span className="flex items-baseline justify-between gap-2">
          <span className="font-display text-[19px] font-semibold text-ink">{fmt(i.value, i.unit)}</span>
          <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-[11.5px] font-semibold ${s.tone}`}>
            <span aria-hidden>{s.mark}</span>{s.label}
          </span>
        </span>
        {!compact && (
          <span className="text-[11px] text-ink-muted">
            {rule(i)}{i.knowledge_status ? ` · ${i.knowledge_status}` : ''}
          </span>
        )}
      </div>
    );
  };
  return (
    <div className="flex flex-col gap-3">
      <div>
        <p className="label-mono mb-1.5 text-[10px]">Rainfall (exposure)</p>
        <div className={`grid gap-2 ${compact ? 'grid-cols-2' : 'sm:grid-cols-2 xl:grid-cols-4'}`}>{group(true).map(card)}</div>
      </div>
      <div>
        <p className="label-mono mb-1.5 text-[10px]">Crop and soil (impact)</p>
        <div className={`grid gap-2 ${compact ? 'grid-cols-2' : 'sm:grid-cols-3'}`}>{group(false).map(card)}</div>
      </div>
      <p className="text-[12px] text-ink-muted">
        Each indicator has its own status; there is no combined drought score. Rain from {drought.rain_source ?? 'CHIRPS'}
        {drought.base_years ? `, compared with ${drought.base_years}` : ''}{drought.season_start ? `, season from ${drought.season_start}` : ''}.
        Thresholds are drafts until reviewed. Village-level only.
      </p>
    </div>
  );
}
