'use client';

/**
 * Administration › Organisations & users (Super Admin).
 *
 * Organisations are the client accounts (a bank, an agribusiness…). Each login has
 * a role (which products it opens) and, inside an organisation, is either the
 * head (sees everything the organisation's people onboarded) or a field executive
 * (sees only their own). New sign-ups wait here until given a role.
 * Changes apply at the user's next sign-in.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useAuth } from '../components/providers/AuthProvider';
import { WebhooksSection } from './WebhooksSection';
import { ASSIGNABLE_ROLES, ROLE_LABELS, normalizeRole, type Role } from '../lib/access';

interface Org {
  id: string;
  name: string;
  kind: string;
  active: boolean;
  members: number;
  heads: number;
  farmers: number;
}

interface UserRow {
  id: string;
  name: string;
  email: string;
  role: string;
  role_effective: Role;
  legacy_role: boolean;
  org_id: string | null;
  org_role: 'head' | 'member' | null;
  active: boolean;
  farmers: number;
  is_me: boolean;
}

type Filter = 'all' | 'pending' | 'none' | string;

const KIND_ROLE: Record<string, Role> = { bank: 'bank', agribusiness: 'agribusiness', esg: 'esg', cluster: 'cluster' };
const INPUT = 'h-10 rounded-lg border border-rule-strong bg-card px-3 text-[14px] text-ink outline-none focus:border-accent';
const BTN_PRIMARY = 'inline-flex h-10 items-center justify-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover disabled:opacity-50';
const BTN_SECONDARY = 'inline-flex h-10 items-center justify-center rounded-lg border border-rule-strong bg-card px-4 text-sm text-ink hover:border-ink-muted';

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/admin/${path}`, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((body as { error?: string }).error || `Request failed (${res.status})`);
  return body as T;
}

export default function AdminPage() {
  const { user } = useAuth();
  const [orgs, setOrgs] = useState<Org[] | null>(null);
  const [kinds, setKinds] = useState<Record<string, string>>({});
  const [users, setUsers] = useState<UserRow[] | null>(null);
  const [filter, setFilter] = useState<Filter>('all');
  const [query, setQuery] = useState('');
  const [notice, setNotice] = useState<{ tone: 'ok' | 'bad'; text: string } | null>(null);
  const [panel, setPanel] = useState<'none' | 'org' | 'user'>('none');

  const load = useCallback(async () => {
    try {
      const [o, u] = await Promise.all([
        api<{ organisations: Org[]; kinds: Record<string, string> }>('orgs'),
        api<{ users: UserRow[] }>('users'),
      ]);
      setOrgs(o.organisations);
      setKinds(o.kinds);
      setUsers(u.users);
    } catch (e) {
      setNotice({ tone: 'bad', text: e instanceof Error ? e.message : 'Could not load' });
      setOrgs((c) => c ?? []);
      setUsers((c) => c ?? []);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loads from the API when the page opens: syncing with the server is what this effect is for
    if (user) void load();
  }, [user, load]);

  const orgName = useMemo(() => new Map((orgs ?? []).map((o) => [o.id, o.name])), [orgs]);
  const pending = (users ?? []).filter((u) => u.role_effective === 'pending');
  const legacy = (users ?? []).filter((u) => u.legacy_role && !u.is_me);
  const shown = (users ?? [])
    .filter((u) => filter === 'all' ? true
      : filter === 'pending' ? u.role_effective === 'pending'
        : filter === 'none' ? !u.org_id
          : u.org_id === filter)
    .filter((u) => !query.trim() || [u.name, u.email].some((v) => v.toLowerCase().includes(query.trim().toLowerCase())));

  const patchUser = async (u: UserRow, change: Record<string, unknown>, confirmText?: string) => {
    if (confirmText && !window.confirm(confirmText)) return;
    try {
      const out = await api<{ moved: { records: number; jobs: number; farms: number | null; farms_error?: string } | null }>(
        `users/${u.id}`, { method: 'PATCH', body: JSON.stringify(change) });
      const m = out.moved;
      setNotice({
        tone: m?.farms_error ? 'bad' : 'ok',
        text: m
          ? `${u.name || u.email} moved: ${m.records} farmer records, ${m.jobs} jobs${m.farms != null ? `, ${m.farms} monitored farms` : ''}.${m.farms_error ? ` Farm Monitoring farms were not moved: ${m.farms_error}` : ''} Applies at their next sign-in.`
          : `${u.name || u.email} updated. Applies at their next sign-in.`,
      });
      await load();
    } catch (e) {
      setNotice({ tone: 'bad', text: e instanceof Error ? e.message : 'Could not save' });
    }
  };

  const patchOrg = async (o: Org, change: Record<string, unknown>) => {
    try {
      await api(`orgs/${o.id}`, { method: 'PATCH', body: JSON.stringify(change) });
      await load();
    } catch (e) {
      setNotice({ tone: 'bad', text: e instanceof Error ? e.message : 'Could not save' });
    }
  };

  if (user && normalizeRole(user.role) !== 'super_admin') {
    return <p className="px-8 py-10 text-sm text-ink-2">Only a Super Admin can manage organisations.</p>;
  }

  return (
    <div className="mx-auto flex w-full max-w-[1480px] flex-col gap-5 px-4 py-6 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <span className="label-mono">Administration</span>
          <h1 className="font-display text-[28px] font-semibold tracking-tight text-ink">Organisations & users</h1>
          <p className="max-w-3xl text-[14px] text-ink-2">
            A <b className="text-ink">head</b> sees every farmer and farm the organisation&apos;s people onboarded; a{' '}
            <b className="text-ink">field executive</b> sees only their own. The role decides which products a login opens.
            Changes apply at the user&apos;s next sign-in.
          </p>
        </div>
        <div className="flex gap-2">
          <button type="button" className={BTN_SECONDARY} onClick={() => setPanel(panel === 'org' ? 'none' : 'org')}>New organisation</button>
          <button type="button" className={BTN_PRIMARY} onClick={() => setPanel(panel === 'user' ? 'none' : 'user')}>New login</button>
        </div>
      </div>

      {notice && (
        <p className={`flex items-start justify-between gap-3 rounded-lg px-4 py-3 text-sm ${notice.tone === 'ok' ? 'bg-ok-bg text-ok' : 'bg-bad-bg text-bad'}`}>
          {notice.text}
          <button type="button" className="text-xs underline" onClick={() => setNotice(null)}>Dismiss</button>
        </p>
      )}

      {pending.length > 0 && (
        <button type="button" onClick={() => setFilter('pending')}
                className="flex items-center justify-between rounded-[12px] border border-warn/30 bg-warn-bg px-4 py-3 text-left text-sm text-warn">
          <span><b>{pending.length} sign-up{pending.length === 1 ? '' : 's'} waiting for access.</b> Give each a role and an organisation.</span>
          <span className="font-semibold">Show →</span>
        </button>
      )}
      {legacy.length > 0 && (
        <p className="rounded-[12px] border border-rule bg-card px-4 py-3 text-[13px] text-ink-2">
          <b className="text-ink">{legacy.length} older login{legacy.length === 1 ? '' : 's'}</b> still have full Super Admin access because
          they were created before roles existed ({legacy.slice(0, 3).map((u) => u.email).join(', ')}{legacy.length > 3 ? '…' : ''}).
          Give them a client role if they should not see every client.
        </p>
      )}

      {panel === 'org' && <NewOrg kinds={kinds} onDone={(msg) => { setPanel('none'); setNotice({ tone: 'ok', text: msg }); void load(); }} />}
      {panel === 'user' && (
        <NewUser orgs={orgs ?? []} preset={filter !== 'all' && filter !== 'pending' && filter !== 'none' ? filter : null}
                 onDone={(msg) => { setPanel('none'); setNotice({ tone: 'ok', text: msg }); void load(); }} />
      )}

      <div className="grid gap-4 lg:grid-cols-[340px_1fr]">
        <section aria-label="Organisations" className="flex flex-col gap-2">
          <FilterCard on={filter === 'all'} onClick={() => setFilter('all')} title="Everyone" meta={`${users?.length ?? '–'} logins`} />
          <FilterCard on={filter === 'none'} onClick={() => setFilter('none')} title="No organisation"
                      meta={`${(users ?? []).filter((u) => !u.org_id).length} logins · see only their own records`} />
          <p className="label-mono mt-3 px-1">Organisations</p>
          {orgs === null ? <p className="px-1 text-sm text-ink-muted">Loading…</p> : orgs.length === 0 ? (
            <p className="rounded-[12px] border border-dashed border-rule-strong bg-card px-4 py-5 text-[13px] text-ink-2">
              No organisations yet. Create one for each client, then add its head and field executives.
            </p>
          ) : orgs.map((o) => (
            <div key={o.id} className={`rounded-[12px] border bg-card px-4 py-3 ${filter === o.id ? 'border-ink' : 'border-rule'} ${o.active ? '' : 'opacity-60'}`}>
              <button type="button" onClick={() => setFilter(o.id)} className="w-full text-left">
                <span className="flex items-center justify-between gap-2">
                  <span className="truncate text-[15px] font-semibold text-ink">{o.name}</span>
                  <span className="shrink-0 rounded-full bg-rule-soft px-2 py-0.5 text-[11px] text-ink-2">{kinds[o.kind] ?? o.kind}</span>
                </span>
                <span className="mt-1 block text-[13px] text-ink-2">
                  {o.members} login{o.members === 1 ? '' : 's'} · {o.heads} head{o.heads === 1 ? '' : 's'} · {o.farmers} farmers
                </span>
              </button>
              <div className="mt-2 flex items-center gap-3 text-[12px]">
                <button type="button" className="text-accent hover:underline"
                        onClick={() => { const n = window.prompt('Rename organisation', o.name); if (n && n.trim() !== o.name) void patchOrg(o, { name: n }); }}>
                  Rename
                </button>
                <button type="button" className={o.active ? 'text-bad hover:underline' : 'text-accent hover:underline'}
                        onClick={() => { if (window.confirm(o.active ? `Pause ${o.name}? Its logins can no longer sign in.` : `Resume ${o.name}?`)) void patchOrg(o, { active: !o.active }); }}>
                  {o.active ? 'Pause access' : 'Resume access'}
                </button>
              </div>
            </div>
          ))}
        </section>

        <section aria-label="Logins" className="flex min-w-0 flex-col rounded-[14px] border border-rule bg-card">
          <div className="flex flex-wrap items-center gap-2 border-b border-rule-soft px-4 py-3">
            <h2 className="text-[16px] font-semibold text-ink">
              {filter === 'all' ? 'All logins' : filter === 'pending' ? 'Waiting for access' : filter === 'none' ? 'Logins without an organisation' : orgName.get(filter) ?? 'Logins'}
            </h2>
            <span className="text-[13px] text-ink-muted">{shown.length}</span>
            <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search name or email"
                   className={`${INPUT} ml-auto h-9 w-56 text-[13px]`} />
          </div>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[900px] border-collapse text-[14px]">
              <thead>
                <tr className="label-mono text-left text-[11px]">
                  <th className="border-b border-rule px-4 py-2.5 font-medium">Login</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Role (products)</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Organisation</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Sees</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Farmers</th>
                  <th className="border-b border-rule px-3 py-2.5 font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {users === null ? (
                  <tr><td colSpan={6} className="px-4 py-8 text-center text-ink-muted">Loading…</td></tr>
                ) : shown.length === 0 ? (
                  <tr><td colSpan={6} className="px-4 py-8 text-center text-ink-2">No logins here.</td></tr>
                ) : shown.map((u) => (
                  <tr key={u.id} className={`border-b border-rule-soft align-top ${u.active ? '' : 'opacity-60'}`}>
                    <td className="px-4 py-3">
                      <span className="font-semibold text-ink">{u.name || '—'}</span>{u.is_me && <span className="ml-1.5 text-[12px] text-ink-muted">(you)</span>}
                      <div className="text-[13px] text-ink-muted">{u.email}</div>
                    </td>
                    <td className="px-3 py-3">
                      <select value={u.role_effective === 'pending' ? '' : u.legacy_role ? 'super_admin' : u.role_effective}
                              disabled={u.is_me}
                              onChange={(e) => void patchUser(u, { role: e.target.value },
                                e.target.value === 'super_admin' ? `Give ${u.email} Super Admin? They will see every client's data.` : undefined)}
                              className={`${INPUT} h-9 text-[13px]`}>
                        {u.role_effective === 'pending' && <option value="">Choose a role…</option>}
                        {ASSIGNABLE_ROLES.map((r) => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
                      </select>
                      {u.legacy_role && <div className="mt-1 text-[12px] text-warn">older login: full access</div>}
                    </td>
                    <td className="px-3 py-3">
                      <select value={u.org_id ?? ''}
                              onChange={(e) => {
                                const next = e.target.value || null;
                                const label = next ? orgName.get(next) : 'no organisation';
                                void patchUser(u, { org_id: next, ...(next && !u.org_id ? { org_role: 'member' } : {}) },
                                  `Move ${u.email} to ${label}? Everything they onboarded moves with them.`);
                              }}
                              className={`${INPUT} h-9 max-w-[200px] text-[13px]`}>
                        <option value="">No organisation</option>
                        {(orgs ?? []).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                      </select>
                    </td>
                    <td className="px-3 py-3">
                      {u.role_effective === 'super_admin' || u.legacy_role ? (
                        <span className="text-[13px] text-ink-2">Every client</span>
                      ) : u.org_id ? (
                        <select value={u.org_role ?? 'member'} onChange={(e) => void patchUser(u, { org_role: e.target.value })}
                                className={`${INPUT} h-9 text-[13px]`}>
                          <option value="head">Whole organisation (head)</option>
                          <option value="member">Own records (field executive)</option>
                        </select>
                      ) : <span className="text-[13px] text-ink-2">Own records</span>}
                    </td>
                    <td className="px-3 py-3 tabular text-ink-2">{u.farmers}</td>
                    <td className="px-3 py-3">
                      <div className="flex flex-col items-start gap-1.5">
                        <span className={`rounded-full px-2 py-0.5 text-[12px] font-semibold ${u.role_effective === 'pending' ? 'bg-warn-bg text-warn' : u.active ? 'bg-ok-bg text-ok' : 'bg-rule-soft text-ink-2'}`}>
                          {u.role_effective === 'pending' ? 'Waiting' : u.active ? 'Active' : 'Disabled'}
                        </span>
                        {!u.is_me && (
                          <button type="button" className={`text-[12px] hover:underline ${u.active ? 'text-bad' : 'text-accent'}`}
                                  onClick={() => void patchUser(u, { active: !u.active }, u.active ? `Disable ${u.email}? They can no longer sign in.` : undefined)}>
                            {u.active ? 'Disable' : 'Enable'}
                          </button>
                        )}
                        <button type="button" className="text-[12px] text-accent hover:underline"
                                onClick={() => {
                                  const pw = window.prompt(`New password for ${u.email} (8+ characters)`);
                                  if (pw) void patchUser(u, { password: pw });
                                }}>
                          Reset password
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>

      <WebhooksSection />
    </div>
  );
}

function FilterCard({ on, onClick, title, meta }: { on: boolean; onClick: () => void; title: string; meta: string }) {
  return (
    <button type="button" onClick={onClick}
            className={`rounded-[12px] border bg-card px-4 py-3 text-left ${on ? 'border-ink' : 'border-rule hover:border-ink-muted'}`}>
      <span className="block text-[15px] font-semibold text-ink">{title}</span>
      <span className="text-[13px] text-ink-2">{meta}</span>
    </button>
  );
}

function NewOrg({ kinds, onDone }: { kinds: Record<string, string>; onDone: (msg: string) => void }) {
  const [name, setName] = useState('');
  const [kind, setKind] = useState('bank');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <form className="flex flex-wrap items-end gap-3 rounded-[14px] border border-rule bg-card p-5"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            setError(null);
            try {
              await api('orgs', { method: 'POST', body: JSON.stringify({ name, kind }) });
              onDone(`${name} created. Add its head and field executives with “New login”.`);
            } catch (err) {
              setError(err instanceof Error ? err.message : 'Could not create');
            } finally {
              setBusy(false);
            }
          }}>
      <Field label="Organisation name"><input className={`${INPUT} w-72`} value={name} onChange={(e) => setName(e.target.value)} required /></Field>
      <Field label="Type">
        <select className={INPUT} value={kind} onChange={(e) => setKind(e.target.value)}>
          {Object.entries(kinds).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </Field>
      <button type="submit" disabled={busy} className={BTN_PRIMARY}>Create organisation</button>
      {error && <p className="w-full text-sm text-bad">{error}</p>}
    </form>
  );
}

function NewUser({ orgs, preset, onDone }: { orgs: Org[]; preset: string | null; onDone: (msg: string) => void }) {
  const [form, setForm] = useState({ name: '', email: '', password: '', org_id: preset ?? '', org_role: 'member', role: '' });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // The organisation's type suggests the role (a bank's people get Bank / NBFC), still changeable.
  const org = orgs.find((o) => o.id === form.org_id);
  const role = form.role || (org ? KIND_ROLE[org.kind] ?? 'agribusiness' : 'agribusiness');
  return (
    <form className="grid gap-3 rounded-[14px] border border-rule bg-card p-5 sm:grid-cols-2 lg:grid-cols-3"
          onSubmit={async (e) => {
            e.preventDefault();
            setBusy(true);
            setError(null);
            try {
              await api('users', { method: 'POST', body: JSON.stringify({ ...form, role, org_id: form.org_id || null }) });
              onDone(`Login created for ${form.email}. Share the password with them securely; they can sign in now.`);
            } catch (err) {
              setError(err instanceof Error ? err.message : 'Could not create');
            } finally {
              setBusy(false);
            }
          }}>
      <Field label="Full name"><input className={INPUT} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required /></Field>
      <Field label="Email (sign-in)"><input type="email" className={INPUT} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required autoComplete="off" /></Field>
      <Field label="First password (8+ characters)">
        <input type="password" className={INPUT} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength={8} autoComplete="new-password" />
      </Field>
      <Field label="Organisation">
        <select className={INPUT} value={form.org_id} onChange={(e) => setForm({ ...form, org_id: e.target.value, role: '' })}>
          <option value="">No organisation</option>
          {orgs.filter((o) => o.active).map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
        </select>
      </Field>
      <Field label="Sees">
        <select className={INPUT} value={form.org_role} disabled={!form.org_id} onChange={(e) => setForm({ ...form, org_role: e.target.value })}>
          <option value="member">Own records (field executive)</option>
          <option value="head">Whole organisation (head)</option>
        </select>
      </Field>
      <Field label="Role (products)">
        <select className={INPUT} value={role} onChange={(e) => setForm({ ...form, role: e.target.value })}>
          {ASSIGNABLE_ROLES.map((r) => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
        </select>
      </Field>
      <div className="flex items-end gap-3 sm:col-span-2 lg:col-span-3">
        <button type="submit" disabled={busy} className={BTN_PRIMARY}>Create login</button>
        {error && <p className="text-sm text-bad">{error}</p>}
      </div>
    </form>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="flex flex-col gap-1.5">
      <span className="text-[13px] font-medium text-ink-2">{label}</span>
      {children}
    </label>
  );
}
