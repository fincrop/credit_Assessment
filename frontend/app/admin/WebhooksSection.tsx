'use client';

/**
 * Webhooks (WP8): where signed alert.created events go, and what happened to each delivery.
 *
 * Super Admin only (the proxy refuses everyone else). The secret is shown once, when the
 * webhook is created; after that only its first characters. Deliveries are idempotent on the
 * event id: a delivered event is never sent again; failures are retried, then marked failed.
 */

import { useCallback, useEffect, useState } from 'react';

interface Hook {
  webhook_id: string;
  url: string;
  events: string[];
  active: boolean;
  description?: string | null;
  secret_hint?: string;
  created_at: string;
  created_by?: string | null;
}

interface Delivery {
  delivery_id: string;
  webhook_id: string;
  event_id: string;
  event_type: string;
  parcel_id?: string | null;
  status: 'pending' | 'delivered' | 'failed';
  attempts: number;
  last_status_code?: number | null;
  last_error?: string | null;
  delivered_at?: string | null;
  updated_at: string;
}

const INPUT = 'h-10 rounded-lg border border-rule-strong bg-card px-3 text-[14px] text-ink outline-none focus:border-accent';
const BTN = 'inline-flex h-9 items-center justify-center rounded-lg border border-rule-strong bg-card px-3 text-[13px] text-ink hover:border-ink-muted disabled:opacity-50';
const BTN_PRIMARY = 'inline-flex h-10 items-center justify-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover disabled:opacity-50';
const STATUS_TONE: Record<string, string> = {
  delivered: 'bg-ok-bg text-ok', pending: 'bg-warn-bg text-warn', failed: 'bg-bad-bg text-bad',
};

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/admin/webhooks${path}`, {
    credentials: 'include', ...init,
    headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = (body as { detail?: unknown; error?: unknown }).detail ?? (body as { error?: unknown }).error;
    throw new Error(typeof d === 'string' ? d : `HTTP ${res.status}`);
  }
  return body as T;
}

const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }) : '—');

export function WebhooksSection() {
  const [hooks, setHooks] = useState<Hook[] | null>(null);
  const [log, setLog] = useState<Delivery[] | null>(null);
  const [url, setUrl] = useState('');
  const [desc, setDesc] = useState('');
  const [secret, setSecret] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ tone: 'ok' | 'bad'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState<'' | 'pending' | 'delivered' | 'failed'>('');

  const fetchBoth = useCallback(() => Promise.all([
    call<{ webhooks: Hook[] }>(''),
    call<{ deliveries: Delivery[] }>(`/deliveries?limit=100${filter ? `&status=${filter}` : ''}`),
  ]), [filter]);

  const apply = useCallback((h: { webhooks: Hook[] }, d: { deliveries: Delivery[] }) => {
    setHooks(h.webhooks);
    setLog(d.deliveries);
  }, []);
  const failed = useCallback((e: unknown) => {
    setMsg({ tone: 'bad', text: e instanceof Error ? e.message : 'Could not load webhooks' });
    setHooks([]);
    setLog([]);
  }, []);

  /** Reload after an action. */
  const load = useCallback(async () => {
    try {
      const [h, d] = await fetchBoth();
      apply(h, d);
    } catch (e) {
      failed(e);
    }
  }, [fetchBoth, apply, failed]);

  useEffect(() => {
    let off = false;
    fetchBoth().then(([h, d]) => { if (!off) apply(h, d); }).catch((e) => { if (!off) failed(e); });
    return () => { off = true; };
  }, [fetchBoth, apply, failed]);

  const create = async () => {
    setBusy(true); setMsg(null); setSecret(null);
    try {
      const out = await call<Hook & { secret: string }>('', { method: 'POST', body: JSON.stringify({ url: url.trim(), description: desc.trim() || null }) });
      setSecret(out.secret);
      setUrl(''); setDesc('');
      await load();
    } catch (e) {
      setMsg({ tone: 'bad', text: e instanceof Error ? e.message : 'Could not create the webhook' });
    } finally { setBusy(false); }
  };

  const act = async (path: string, method: string, ok: string) => {
    setBusy(true); setMsg(null);
    try {
      const out = await call<Record<string, unknown>>(path, { method });
      setMsg({ tone: 'ok', text: typeof out.status === 'string' ? `${ok}: ${out.status}` : ok });
      await load();
    } catch (e) {
      setMsg({ tone: 'bad', text: e instanceof Error ? e.message : 'Request failed' });
    } finally { setBusy(false); }
  };

  return (
    <section className="flex flex-col gap-4 rounded-[14px] border border-rule bg-card p-5">
      <div>
        <h2 className="text-[16px] font-semibold text-ink">Webhooks</h2>
        <p className="mt-1 text-[13px] text-ink-2">
          Signed <code className="font-mono">alert.created</code> events (risk windows and weather exposure, never detections) are
          sent to these HTTPS endpoints. Each request carries <code className="font-mono">X-FI-Event-Id</code>,{' '}
          <code className="font-mono">X-FI-Timestamp</code> and <code className="font-mono">X-FI-Signature</code> (HMAC-SHA256 of
          “timestamp.body” with the webhook secret). Only alerts created after a webhook is added are sent to it.
        </p>
      </div>

      {msg && <p className={`rounded-lg px-3 py-2 text-[13px] ${msg.tone === 'ok' ? 'bg-ok-bg text-ok' : 'bg-bad-bg text-bad'}`}>{msg.text}</p>}
      {secret && (
        <div className="rounded-lg border border-warn/40 bg-warn-bg px-3 py-2 text-[13px] text-warn">
          <b>Copy this secret now; it is not shown again:</b>{' '}
          <code className="break-all font-mono text-ink">{secret}</code>
        </div>
      )}

      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void create(); }}>
        <label className="flex min-w-[280px] flex-1 flex-col gap-1 text-[12px] text-ink-2">Endpoint URL (https)
          <input className={INPUT} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://partner.example/fi-hooks" required />
        </label>
        <label className="flex min-w-[200px] flex-col gap-1 text-[12px] text-ink-2">Description
          <input className={INPUT} value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="AgriBegri staging" />
        </label>
        <button type="submit" className={BTN_PRIMARY} disabled={busy || !url.trim()}>Add webhook</button>
      </form>

      <div className="overflow-x-auto rounded-[10px] border border-rule">
        <table className="w-full text-[13px]">
          <thead className="bg-paper-raised text-left text-ink-2">
            <tr><th className="px-3 py-2">Endpoint</th><th className="px-3 py-2">Events</th><th className="px-3 py-2">Secret</th>
              <th className="px-3 py-2">Added</th><th className="px-3 py-2">State</th><th className="px-3 py-2" /></tr>
          </thead>
          <tbody className="divide-y divide-rule">
            {hooks === null ? <tr><td className="px-3 py-3 text-ink-muted" colSpan={6}>Loading…</td></tr>
              : hooks.length === 0 ? <tr><td className="px-3 py-3 text-ink-muted" colSpan={6}>No webhooks yet.</td></tr>
              : hooks.map((h) => (
                <tr key={h.webhook_id}>
                  <td className="px-3 py-2"><span className="break-all font-mono text-[12.5px] text-ink">{h.url}</span>
                    {h.description && <span className="block text-[12px] text-ink-muted">{h.description}</span>}</td>
                  <td className="px-3 py-2 font-mono text-[12px]">{h.events.join(', ')}</td>
                  <td className="px-3 py-2 font-mono text-[12px] text-ink-muted">{h.secret_hint}</td>
                  <td className="px-3 py-2 text-ink-2">{when(h.created_at)}</td>
                  <td className="px-3 py-2">{h.active ? <span className="rounded-full bg-ok-bg px-2 py-0.5 text-[12px] text-ok">Active</span>
                    : <span className="rounded-full bg-rule-soft px-2 py-0.5 text-[12px] text-ink-2">Off</span>}</td>
                  <td className="px-3 py-2">
                    {h.active && (
                      <span className="flex gap-1.5">
                        <button type="button" className={BTN} disabled={busy} onClick={() => void act(`/${h.webhook_id}/test`, 'POST', 'Test ping')}>Send test</button>
                        <button type="button" className={BTN} disabled={busy}
                                onClick={() => { if (window.confirm(`Stop sending events to ${h.url}?`)) void act(`/${h.webhook_id}`, 'DELETE', 'Webhook turned off'); }}>Turn off</button>
                      </span>
                    )}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-[14px] font-semibold text-ink">Delivery log</h3>
        <div className="flex items-center gap-2">
          <select className={`${INPUT} !h-9`} value={filter} onChange={(e) => setFilter(e.target.value as typeof filter)} aria-label="Delivery status">
            <option value="">All</option><option value="pending">Pending</option><option value="delivered">Delivered</option><option value="failed">Failed</option>
          </select>
          <button type="button" className={BTN} disabled={busy} onClick={() => void act('/dispatch', 'POST', 'Retried pending deliveries')}>Retry pending now</button>
        </div>
      </div>
      <div className="max-h-[360px] overflow-auto rounded-[10px] border border-rule">
        <table className="w-full text-[13px]">
          <thead className="sticky top-0 bg-paper-raised text-left text-ink-2">
            <tr><th className="px-3 py-2">When</th><th className="px-3 py-2">Event</th><th className="px-3 py-2">Farm</th>
              <th className="px-3 py-2">Status</th><th className="px-3 py-2 text-right">Attempts</th><th className="px-3 py-2">Last answer</th></tr>
          </thead>
          <tbody className="divide-y divide-rule">
            {log === null ? <tr><td className="px-3 py-3 text-ink-muted" colSpan={6}>Loading…</td></tr>
              : log.length === 0 ? <tr><td className="px-3 py-3 text-ink-muted" colSpan={6}>No deliveries yet.</td></tr>
              : log.map((d) => (
                <tr key={d.delivery_id}>
                  <td className="px-3 py-2 whitespace-nowrap text-ink-2">{when(d.updated_at)}</td>
                  <td className="px-3 py-2"><span className="font-mono text-[12px]">{d.event_type}</span>
                    <span className="block font-mono text-[11px] text-ink-muted">{d.event_id}</span></td>
                  <td className="px-3 py-2 font-mono text-[12px]">{d.parcel_id ?? '—'}</td>
                  <td className="px-3 py-2"><span className={`rounded-full px-2 py-0.5 text-[12px] font-semibold ${STATUS_TONE[d.status] ?? ''}`}>{d.status}</span></td>
                  <td className="px-3 py-2 text-right font-mono">{d.attempts}</td>
                  <td className="px-3 py-2 text-[12px] text-ink-2">{d.last_status_code ? `HTTP ${d.last_status_code}` : d.last_error ?? '—'}</td>
                </tr>
              ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
