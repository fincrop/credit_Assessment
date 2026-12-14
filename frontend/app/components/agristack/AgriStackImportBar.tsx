'use client';

/**
 * AgriStack import bar: one long strip that sits at the top of a form.
 *
 * Collapsed → "Import from AgriStack". Open → AgriStack sign-in (kept for this
 * browser tab only) → farmer ID → the farmer's plots. Picking a plot hands it
 * back to the page, which fills its own form; nothing navigates away.
 * Used by Farm Monitoring (register a farm) and Credit Assessment.
 */

import { useEffect, useState, type FormEvent } from 'react';
import {
  clearAgriStackSession,
  hasAgriStackSession,
  readSessionCreds,
  writeSessionAccessToken,
  writeSessionCreds,
} from '../../lib/agristackSession';
import { prepareFarmerFarms, type PrepareFarmerResult } from '../../lib/assessmentClient';

export interface AgriStackFarmer {
  farmer_id: string;
  name: string | null;
  state: string | null;
  district: string | null;
  village: string | null;
}

export interface AgriStackPlot {
  farm_id: string;
  plot_key: string | null;
  label: string;
  survey_number: string | null;
  area_ha: number | null;
  crop: string | null;
  sowing_date: string | null;
  geometry: GeoJSON.Polygon | GeoJSON.MultiPolygon | null;
  raw: Record<string, unknown>;
}

type Step = 'closed' | 'signin' | 'farmer' | 'plots';

const INPUT = 'h-10 rounded-lg border border-rule-strong bg-card px-2.5 text-[13px] text-ink placeholder:text-ink-muted outline-none focus:border-accent';
const BTN = 'inline-flex h-10 items-center justify-center rounded-lg px-3.5 text-[13px] font-semibold disabled:opacity-50';

function toPlot(f: Record<string, unknown>, i: number): AgriStackPlot {
  const g = f.geometry as { type?: string } | null | undefined;
  const geometry = g && (g.type === 'Polygon' || g.type === 'MultiPolygon')
    ? (g as GeoJSON.Polygon | GeoJSON.MultiPolygon) : null;
  const survey = f.survey_number != null && f.survey_number !== '' ? String(f.survey_number) : null;
  const sub = f.sub_survey_number != null && f.sub_survey_number !== '' ? `/${String(f.sub_survey_number)}` : '';
  const area = typeof f.area_ha === 'number' && f.area_ha > 0 ? f.area_ha : null;
  return {
    farm_id: String(f.farm_id ?? f.plot_key ?? i),
    plot_key: f.plot_key ? String(f.plot_key) : null,
    label: survey ? `Survey ${survey}${sub}` : String(f.farm_name || `Plot ${i + 1}`),
    survey_number: survey ? `${survey}${sub}` : null,
    area_ha: area,
    crop: f.primary_crop ? String(f.primary_crop) : null,
    sowing_date: f.sowing_date ? String(f.sowing_date).slice(0, 10) : null,
    geometry,
    raw: f,
  };
}

export function AgriStackImportBar({
  onPick,
  onFetched,
  pickLabel = 'Use this plot',
  description = 'Enter the farmer ID to bring in the plot boundary, village and any crop details AgriStack holds.',
  defaultOpen = false,
}: {
  /** Called when the user picks one plot. */
  onPick?: (plot: AgriStackPlot, farmer: AgriStackFarmer) => void;
  /** Called with every plot of the farmer once they are fetched. */
  onFetched?: (plots: AgriStackPlot[], farmer: AgriStackFarmer, result: PrepareFarmerResult) => void;
  pickLabel?: string;
  description?: string;
  defaultOpen?: boolean;
}) {
  const [step, setStep] = useState<Step>('closed');
  const [signedInAs, setSignedInAs] = useState<string | null>(null);
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [clientId, setClientId] = useState('registry_sandbox');
  const [farmerId, setFarmerId] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [farmer, setFarmer] = useState<AgriStackFarmer | null>(null);
  const [plots, setPlots] = useState<AgriStackPlot[]>([]);
  const [picked, setPicked] = useState<string | null>(null);

  useEffect(() => {
    const creds = hasAgriStackSession() ? readSessionCreds() : null;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the AgriStack session lives in browser storage; reading it while rendering would not match the server render
    setSignedInAs(creds?.username ?? null);
    if (defaultOpen) setStep(creds ? 'farmer' : 'signin');
  }, [defaultOpen]);

  const open = () => {
    setError(null);
    setStep(signedInAs ? 'farmer' : 'signin');
  };

  const signIn = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setBusy('Checking credentials…');
    try {
      const u = username.trim();
      const cid = clientId.trim() || 'registry_sandbox';
      const res = await fetch('/api/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({ username: u, password, client_id: cid, grant_type: 'password' }),
      });
      const result = await res.json().catch(() => ({}));
      const token = result?.data as { access_token?: string; token_type?: string; expires_in?: number; refresh_token?: string } | undefined;
      if (!result?.success || !token?.access_token) {
        setError(result?.error?.message || 'AgriStack did not accept these credentials.');
        return;
      }
      writeSessionCreds({ username: u, password, client_id: cid });
      writeSessionAccessToken({ ...token, access_token: token.access_token });
      setPassword('');
      setSignedInAs(u);
      setStep('farmer');
    } catch {
      setError('Could not reach the AgriStack token service. Try again.');
    } finally {
      setBusy(null);
    }
  };

  const signOut = () => {
    clearAgriStackSession();
    setSignedInAs(null);
    setPlots([]);
    setFarmer(null);
    setStep('signin');
  };

  const fetchFarmer = async (e: FormEvent, force = false) => {
    e.preventDefault();
    const id = farmerId.trim();
    if (!id) return;
    const creds = readSessionCreds();
    if (!creds) return signOut();
    setError(null);
    setPicked(null);
    setBusy('Fetching from AgriStack… this can take up to a minute the first time.');
    try {
      const out = await (force
        ? fetch('/api/agristack/prepare-farmer', {
            method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ farmer_id: id, username: creds.username, password: creds.password, client_id: creds.client_id, force: true }),
          }).then(async (r) => {
            const j = await r.json().catch(() => ({}));
            if (!r.ok) throw new Error(j?.error || 'AgriStack lookup failed');
            return j as PrepareFarmerResult;
          })
        : prepareFarmerFarms({ farmerId: id, username: creds.username, password: creds.password, clientId: creds.client_id }));
      const fi = out.farm_info;
      const f: AgriStackFarmer = {
        farmer_id: out.farmer_id || id,
        name: fi?.name ?? null,
        state: fi?.state ?? null,
        district: fi?.district ?? null,
        village: fi?.village ?? null,
      };
      const list = (Array.isArray(out.farms) ? out.farms : []).map(toPlot);
      setFarmer(f);
      setPlots(list);
      setStep('plots');
      onFetched?.(list, f, out);
      if (!list.length) setError('AgriStack returned this farmer but no plots.');
      else if (list.length === 1 && onPick) choose(list[0], f);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'AgriStack lookup failed');
    } finally {
      setBusy(null);
    }
  };

  const choose = (p: AgriStackPlot, f: AgriStackFarmer | null = farmer) => {
    if (!f) return;
    setPicked(p.farm_id);
    onPick?.(p, f);
  };

  return (
    <section aria-label="Import from AgriStack" className="rounded-[14px] border border-rule bg-card">
      <div className="flex flex-wrap items-center gap-3 px-4 py-3">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-info-bg font-mono text-[11px] font-semibold text-info">AS</span>
        <div className="min-w-[200px] flex-1">
          <p className="text-[13px] font-semibold text-ink">
            {farmer ? `${farmer.name || 'Farmer'} · ${farmer.farmer_id}` : 'Import from AgriStack'}
          </p>
          <p className="text-xs text-ink-muted">
            {farmer
              ? [farmer.village, farmer.district, farmer.state].filter(Boolean).join(', ') || 'Location not given'
              : description}
          </p>
        </div>

        {step === 'closed' && (
          <button type="button" onClick={open} className={`${BTN} border border-rule-strong bg-card text-ink hover:border-ink-muted`}>
            Import from AgriStack
          </button>
        )}

        {step === 'signin' && (
          <form onSubmit={signIn} className="flex flex-wrap items-end gap-2">
            <Labeled id="as-user" label="AgriStack username">
              <input id="as-user" name="agristack-username" className={`${INPUT} w-44`} autoComplete="off" required
                     value={username} onChange={(e) => setUsername(e.target.value)} />
            </Labeled>
            <Labeled id="as-pass" label="Password">
              <input id="as-pass" name="agristack-password" type="password" className={`${INPUT} w-40`} autoComplete="new-password" required
                     value={password} onChange={(e) => setPassword(e.target.value)} />
            </Labeled>
            <Labeled id="as-client" label="Client ID">
              <input id="as-client" className={`${INPUT} w-36 font-mono text-xs`}
                     value={clientId} onChange={(e) => setClientId(e.target.value)} />
            </Labeled>
            <button type="submit" disabled={!!busy} className={`${BTN} bg-ink text-white hover:bg-shell-3`}>Sign in</button>
            <button type="button" onClick={() => setStep('closed')} className={`${BTN} text-ink-2 hover:text-ink`}>Cancel</button>
          </form>
        )}

        {(step === 'farmer' || step === 'plots') && (
          <form onSubmit={(e) => void fetchFarmer(e)} className="flex flex-wrap items-end gap-2">
            <Labeled id="as-farmer" label="Farmer ID (AgriStack)">
              <input id="as-farmer" className={`${INPUT} w-52 font-mono text-xs`} placeholder="e.g. 10001921019" required autoFocus
                     value={farmerId} onChange={(e) => setFarmerId(e.target.value)} />
            </Labeled>
            <button type="submit" disabled={!!busy || !farmerId.trim()} className={`${BTN} bg-ink text-white hover:bg-shell-3`}>
              {busy ? 'Fetching…' : 'Fetch farms'}
            </button>
            <span className="pb-2 text-[12px] text-ink-muted">
              Signed in as <b className="text-ink-2">{signedInAs}</b> ·{' '}
              <button type="button" onClick={signOut} className="text-accent hover:underline">sign out</button>
            </span>
          </form>
        )}
      </div>

      {(busy || error) && (
        <p className={`border-t border-rule-soft px-4 py-2 text-xs ${error ? 'text-bad' : 'text-ink-2'}`}>{error || busy}</p>
      )}

      {step === 'plots' && plots.length > 0 && (
        <div className="border-t border-rule-soft px-4 py-3">
          <div className="mb-2 flex flex-wrap items-baseline justify-between gap-2">
            <span className="label-mono">{plots.length} plot{plots.length === 1 ? '' : 's'} on record</span>
            <button type="button" className="text-[11px] text-accent hover:underline" onClick={(e) => void fetchFarmer(e as unknown as FormEvent, true)}>
              Refresh from AgriStack
            </button>
          </div>
          <div className="flex gap-2 overflow-x-auto pb-1">
            {plots.map((p) => {
              const on = picked === p.farm_id;
              return (
                <div key={p.farm_id}
                     className={`flex min-w-[190px] flex-col gap-1 rounded-[10px] border px-3 py-2.5 text-xs ${on ? 'border-accent bg-ok-bg' : 'border-rule'}`}>
                  <span className="text-[13px] font-semibold text-ink">{p.label}</span>
                  <span className="text-ink-2">
                    {[p.area_ha != null ? `${p.area_ha.toFixed(2)} ha` : null, p.crop].filter(Boolean).join(' · ') || 'No area or crop given'}
                  </span>
                  <span className={p.geometry ? 'text-ink-muted' : 'text-warn'}>{p.geometry ? 'Boundary on record' : 'No boundary: draw it on the map'}</span>
                  {onPick && (
                    <button type="button" onClick={() => choose(p)}
                            className={`mt-1 h-7 rounded-md text-[12px] font-semibold ${on ? 'bg-accent text-white' : 'bg-brand text-brand-ink hover:bg-brand-hover'}`}>
                      {on ? 'Selected' : pickLabel}
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

function Labeled({ id, label, children }: { id: string; label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-[12px] font-medium text-ink-2">{label}</label>
      {children}
    </div>
  );
}
