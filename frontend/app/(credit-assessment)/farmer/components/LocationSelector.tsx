'use client';

import { useState, useEffect, useCallback } from 'react';
import type { FarmerLocation, LgdSelection } from '../types';
import { SearchableSelect } from './SearchableSelect';

interface Props {
  value: FarmerLocation;
  onChange: (v: FarmerLocation) => void;
  /** Soften required markers when farms/upload already provide location. */
  optional?: boolean;
  /** Fill paired column height beside Farm boundaries map. */
  fillHeight?: boolean;
}

interface LocItem {
  lgd_code: string;
  name: string;
}

export function LocationSelector({ value, onChange, optional = false, fillHeight = false }: Props) {
  const [states, setStates] = useState<LocItem[]>([]);
  // Each list remembers the code it was fetched for: it is loading while that differs from
  // the current code, and empty when there is no code. A list stays on screen while the next loads.
  const [districtRes, setDistrictRes] = useState<{ key: string; items: LocItem[] }>({ key: '', items: [] });
  const [talukaRes, setTalukaRes] = useState<{ key: string; items: LocItem[]; source: string }>({ key: '', items: [], source: '' });
  const [villageRes, setVillageRes] = useState<{ key: string; items: LocItem[] }>({ key: '', items: [] });
  const [villageQ, setVillageQ] = useState('');
  const [geoMsg, setGeoMsg] = useState<string | null>(null);

  const stateCode = value.state?.lgd_code ?? '';
  const districtCode = value.district?.lgd_code ?? '';
  const talukaCode = value.taluka?.lgd_code ?? '';
  const villageKey = talukaCode || districtCode ? `${talukaCode ? `t:${talukaCode}` : `d:${districtCode}`}|${villageQ}` : '';
  const districts = stateCode ? districtRes.items : [];
  const talukas = districtCode ? talukaRes.items : [];
  const talukaSource = districtCode ? talukaRes.source : '';
  const villages = villageKey ? villageRes.items : [];
  const loading = stateCode && districtRes.key !== stateCode ? 'districts'
    : districtCode && talukaRes.key !== districtCode ? 'talukas'
      : villageKey && villageRes.key !== villageKey ? 'villages' : null;

  useEffect(() => {
    fetch('/api/location/states')
      .then((r) => r.json())
      .then((d) => setStates(d.states || []))
      .catch(() => setStates([]));
  }, []);

  useEffect(() => {
    if (!stateCode) return;
    let live = true;
    fetch(`/api/location/districts?state_code=${encodeURIComponent(stateCode)}`)
      .then((r) => r.json())
      .then((d) => live && setDistrictRes({ key: stateCode, items: d.districts || [] }))
      .catch(() => live && setDistrictRes({ key: stateCode, items: [] }));
    return () => { live = false; };
  }, [stateCode]);

  useEffect(() => {
    if (!districtCode) return;
    let live = true;
    fetch(`/api/location/talukas?district_code=${encodeURIComponent(districtCode)}`)
      .then((r) => r.json())
      .then((d) => live && setTalukaRes({ key: districtCode, items: d.talukas || [], source: d.source || '' }))
      .catch(() => live && setTalukaRes((cur) => ({ key: districtCode, items: [], source: cur.source })));
    return () => { live = false; };
  }, [districtCode]);

  useEffect(() => {
    if (!villageKey) return;
    let live = true;
    const t = setTimeout(() => {
      const params = new URLSearchParams();
      if (talukaCode) params.set('taluka_code', talukaCode);
      else params.set('district_code', districtCode);
      if (villageQ) params.set('q', villageQ);
      fetch(`/api/location/villages?${params}`)
        .then((r) => r.json())
        .then((d) => live && setVillageRes({ key: villageKey, items: d.villages || [] }))
        .catch(() => live && setVillageRes({ key: villageKey, items: [] }));
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [villageKey, talukaCode, districtCode, villageQ]);

  const pick = useCallback(
    (level: keyof FarmerLocation, item: LgdSelection | null) => {
      const next: FarmerLocation = { ...value, [level]: item };
      if (level === 'state') {
        next.district = null;
        next.taluka = null;
        next.village = null;
      } else if (level === 'district') {
        next.taluka = null;
        next.village = null;
      } else if (level === 'taluka') {
        next.village = null;
      }
      onChange(next);
    },
    [value, onChange]
  );

  const geocodeAndCenter = async (parts: string[], base: FarmerLocation) => {
    const q = parts.filter(Boolean).join(', ') + ', India';
    try {
      const res = await fetch(
        `https://nominatim.openstreetmap.org/search?format=json&limit=1&q=${encodeURIComponent(q)}`,
        { headers: { Accept: 'application/json' } }
      );
      const data = await res.json();
      if (data?.[0]) {
        onChange({
          ...base,
          mapCenter: { lat: parseFloat(data[0].lat), lng: parseFloat(data[0].lon) },
        });
      }
    } catch {
      /* ignore */
    }
  };

  useEffect(() => {
    const parts = [
      value.village?.name,
      value.taluka?.name,
      value.district?.name,
      value.state?.name,
    ].filter(Boolean) as string[];
    if (parts.length >= 2) {
      const t = setTimeout(() => geocodeAndCenter(parts, value), 400);
      return () => clearTimeout(t);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value.state?.name, value.district?.name, value.taluka?.name, value.village?.name]);

  const useMyLocation = () => {
    if (!navigator.geolocation) {
      setGeoMsg('Geolocation is not supported in this browser.');
      return;
    }
    setGeoMsg('Detecting location…');
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const { latitude, longitude } = pos.coords;
        const { fillLocationFromCoords } = await import('../lib/fillLocationFromCoords');
        const filled = await fillLocationFromCoords(latitude, longitude, value);
        onChange(filled);
        setGeoMsg(
          filled.state || filled.district
            ? `Filled from GPS: ${[filled.village?.name, filled.taluka?.name, filled.district?.name, filled.state?.name].filter(Boolean).join(', ')}`
            : `Map centered at ${latitude.toFixed(4)}, ${longitude.toFixed(4)}.`
        );
      },
      () => setGeoMsg('Could not get your location. Check browser permissions.'),
      { enableHighAccuracy: true, timeout: 10000 }
    );
  };

  const inputCls =
    'w-full bg-white border border-rule rounded-lg px-3 py-2.5 text-sm text-stone-800 focus:outline-none focus:border-emerald-500 disabled:opacity-40';

  const req = optional ? '' : ' *';

  return (
    <div className={`space-y-3 ${fillHeight ? 'flex flex-col flex-1 min-h-0' : ''}`}>
      <div className="shrink-0 min-h-[6.5rem] flex flex-col justify-center gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[11px] text-stone-500 leading-snug">
          {optional
            ? 'Optional when boundaries exist — auto-filled from map or upload.'
            : 'Select location, or use GPS / draw-upload to auto-fill.'}
        </p>
        <button
          type="button"
          onClick={useMyLocation}
          className="text-xs font-medium px-3 py-1.5 rounded-lg border border-rule text-sky-700 hover:bg-sky-50 transition-colors shrink-0"
        >
          Use my location
        </button>
        </div>
      </div>
      {geoMsg && <p className="text-xs text-stone-500 shrink-0">{geoMsg}</p>}

      <div
        className={`grid grid-cols-1 gap-2.5 ${fillHeight ? 'flex-1 content-start' : ''}`}
      >
        <div>
          <label className="block text-xs font-medium text-stone-600 mb-1">
            State{req}
          </label>
          <SearchableSelect
            options={states.map((s) => ({
              value: s.lgd_code,
              label: s.name,
              meta: `LGD ${s.lgd_code}`,
            }))}
            value={value.state?.lgd_code || ''}
            onChange={(code) => {
              const s = states.find((x) => x.lgd_code === code);
              pick('state', s ? { lgd_code: s.lgd_code, name: s.name } : null);
            }}
            placeholder="Search state…"
          />
          {value.state && !value.state.lgd_code && (
            <p className="text-[10px] text-stone-500 mt-1">{value.state.name}</p>
          )}
        </div>

        <div>
          <label className="block text-xs font-medium text-stone-600 mb-1">
            District{req}
          </label>
          <SearchableSelect
            options={districts.map((d) => ({
              value: d.lgd_code,
              label: d.name,
              meta: `LGD ${d.lgd_code}`,
            }))}
            value={value.district?.lgd_code || ''}
            onChange={(code) => {
              const d = districts.find((x) => x.lgd_code === code);
              pick('district', d ? { lgd_code: d.lgd_code, name: d.name } : null);
            }}
            placeholder="Search district…"
            disabled={!value.state}
            loading={loading === 'districts'}
          />
          {value.district && !value.district.lgd_code && (
            <p className="text-[10px] text-stone-500 mt-1">{value.district.name}</p>
          )}
        </div>

        <div>
          <label className="block text-xs font-medium text-stone-600 mb-1">
            Taluka / Sub-district
          </label>
          <SearchableSelect
            options={talukas.map((t) => ({
              value: t.lgd_code,
              label: t.name,
              meta: `LGD ${t.lgd_code}`,
            }))}
            value={value.taluka?.lgd_code || ''}
            onChange={(code) => {
              const t = talukas.find((x) => x.lgd_code === code);
              pick('taluka', t ? { lgd_code: t.lgd_code, name: t.name } : null);
            }}
            placeholder={talukas.length === 0 ? 'Type taluka name…' : 'Search taluka…'}
            disabled={!value.district}
            loading={loading === 'talukas'}
            allowFreeText={talukas.length === 0}
            freeTextValue={!value.taluka?.lgd_code ? value.taluka?.name : undefined}
            onFreeText={(text) => {
              if (talukas.length === 0) {
                pick('taluka', text ? { lgd_code: '', name: text } : null);
              }
            }}
          />
          {talukaSource && (
            <p className="text-[10px] text-ink-muted mt-1">Source: {talukaSource}</p>
          )}
        </div>

        <div>
          <label className="block text-xs font-medium text-stone-600 mb-1">Village</label>
          <input
            className={`${inputCls} mb-2`}
            placeholder="Search or type village…"
            value={villageQ || (!value.village?.lgd_code ? value.village?.name || '' : '')}
            onChange={(e) => {
              setVillageQ(e.target.value);
              if (villages.length === 0) {
                pick('village', e.target.value ? { lgd_code: '', name: e.target.value } : null);
              }
            }}
            disabled={!value.district && !optional}
          />
          {villages.length > 0 ? (
            <SearchableSelect
              options={villages.map((v) => ({
                value: v.lgd_code,
                label: v.name,
                meta: `LGD ${v.lgd_code}`,
              }))}
              value={value.village?.lgd_code || ''}
              onChange={(code) => {
                const v = villages.find((x) => x.lgd_code === code);
                pick('village', v ? { lgd_code: v.lgd_code, name: v.name } : null);
              }}
              placeholder="Select village…"
            />
          ) : (
            <p className="text-[10px] text-ink-muted">
              {loading === 'villages' ? 'Searching villages…' : 'Free-text village is saved if DB has no match.'}
            </p>
          )}
        </div>

        <div>
          <label className="block text-xs font-medium text-stone-600 mb-1">
            Katha / Survey number
          </label>
          <input
            className={inputCls}
            value={value.katha_number}
            onChange={(e) => onChange({ ...value, katha_number: e.target.value })}
            placeholder="Optional"
          />
        </div>
      </div>
    </div>
  );
}
