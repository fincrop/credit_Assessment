'use client';

/**
 * The console-wide location and season scope.
 *
 * Set once in the top bar and read by every product page, so a lender who
 * picks "Gujarat › Rajkot" sees Rajkot in Credit, Farm Monitoring and Cluster
 * Analysis alike. Kept per browser (a convenience, not a security boundary:
 * what an account may see is decided server-side).
 */

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { parseSeason, seasonFor, type Season } from '../../lib/season';

export type Place = { code: string; name: string };

export type Scope = {
  state: Place | null;
  district: Place | null;
  season: Season;
};

type ScopeContextValue = Scope & {
  setState: (state: Place | null) => void;
  setDistrict: (district: Place | null) => void;
  setSeason: (season: Season) => void;
  /** Case-insensitive match of a record's state/district names against the scope. */
  inScope: (state?: string | null, district?: string | null) => boolean;
  label: string;
};

const STORAGE_KEY = 'zucarto.scope.v1';

const ScopeContext = createContext<ScopeContextValue | null>(null);

function norm(s: string | null | undefined): string {
  return String(s || '').trim().toLowerCase();
}

export function ScopeProvider({ children }: { children: React.ReactNode }) {
  const [state, setStateRaw] = useState<Place | null>(null);
  const [district, setDistrict] = useState<Place | null>(null);
  const [season, setSeason] = useState<Season>(() => seasonFor(new Date()));
  const [ready, setReady] = useState(false);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const saved = JSON.parse(raw) as { state?: Place | null; district?: Place | null; season?: string };
        setStateRaw(saved.state ?? null);
        setDistrict(saved.district ?? null);
        const s = parseSeason(saved.season);
        if (s) setSeason(s);
      }
    } catch {
      /* storage blocked or corrupt: start from the defaults */
    }
    setReady(true);
  }, []);

  useEffect(() => {
    if (!ready) return;
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ state, district, season: season.id }));
    } catch {
      /* ignore */
    }
  }, [ready, state, district, season]);

  const setState = useCallback((next: Place | null) => {
    setStateRaw(next);
    setDistrict(null);
  }, []);

  const inScope = useCallback(
    (s?: string | null, d?: string | null) => {
      if (state && norm(s) !== norm(state.name)) return false;
      if (district && norm(d) !== norm(district.name)) return false;
      return true;
    },
    [state, district]
  );

  const value = useMemo<ScopeContextValue>(
    () => ({
      state,
      district,
      season,
      setState,
      setDistrict,
      setSeason,
      inScope,
      label: district && state ? `${state.name} › ${district.name}` : state ? state.name : 'All locations',
    }),
    [state, district, season, setState, inScope]
  );

  return <ScopeContext.Provider value={value}>{children}</ScopeContext.Provider>;
}

export function useScope(): ScopeContextValue {
  const ctx = useContext(ScopeContext);
  if (!ctx) throw new Error('useScope must be used inside ScopeProvider');
  return ctx;
}
