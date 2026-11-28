'use client';

import { useEffect, useMemo, useRef, useState } from 'react';
import type { CropOption } from '../_lib/types';

function norm(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, '');
}

/**
 * Crop picker: one box that is both a dropdown and a search. Matches the crop
 * name and its local names (kapas, mirchi, jeera…) from the Knowledge Library.
 * Only a crop from the list can be chosen, so the pipeline always gets a crop it knows.
 */
export function CropSelect({
  crops,
  value,
  onChange,
  loading,
}: {
  crops: CropOption[];
  value: string;
  onChange: (crop: string) => void;
  loading?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState(0);
  const boxRef = useRef<HTMLDivElement>(null);

  const matches = useMemo(() => {
    const q = norm(query);
    if (!q) return crops.map((c) => ({ crop: c, via: null as string | null }));
    const out: Array<{ crop: CropOption; via: string | null; rank: number }> = [];
    for (const c of crops) {
      const n = norm(c.name);
      if (n.startsWith(q)) out.push({ crop: c, via: null, rank: 0 });
      else if (n.includes(q)) out.push({ crop: c, via: null, rank: 1 });
      else {
        const alias = c.aliases.find((a) => norm(a).includes(q));
        if (alias) out.push({ crop: c, via: alias, rank: 2 });
      }
    }
    return out.sort((a, b) => a.rank - b.rank || a.crop.name.localeCompare(b.crop.name));
  }, [crops, query]);

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) {
        setOpen(false);
        setQuery('');
      }
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, []);

  const pick = (name: string) => {
    onChange(name);
    setQuery('');
    setOpen(false);
  };

  return (
    <div ref={boxRef} className="relative">
      <div className="flex items-center w-full text-sm border border-rule rounded-md bg-white focus-within:ring-2 focus-within:ring-emerald-500">
        <input
          role="combobox"
          aria-expanded={open}
          aria-controls="crop-options"
          aria-autocomplete="list"
          placeholder={loading ? 'Loading crops…' : 'Search or choose a crop'}
          value={open ? query : value}
          onFocus={() => {
            setOpen(true);
            setActive(0);
          }}
          onChange={(e) => {
            setQuery(e.target.value);
            setOpen(true);
            setActive(0);
          }}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault();
              setOpen(true);
              setActive((a) => Math.min(a + 1, matches.length - 1));
            } else if (e.key === 'ArrowUp') {
              e.preventDefault();
              setActive((a) => Math.max(a - 1, 0));
            } else if (e.key === 'Enter' && open && matches[active]) {
              e.preventDefault();
              pick(matches[active].crop.name);
            } else if (e.key === 'Escape') {
              setOpen(false);
              setQuery('');
            }
          }}
          className="flex-1 min-w-0 px-2 py-1.5 bg-transparent focus:outline-none"
        />
        <button
          type="button"
          aria-label="Show crops"
          tabIndex={-1}
          onClick={() => setOpen((o) => !o)}
          className="px-2 text-stone-400 hover:text-stone-600"
        >
          ▾
        </button>
      </div>
      {open && (
        <ul
          id="crop-options"
          role="listbox"
          className="absolute z-[1000] mt-1 w-full max-h-56 overflow-y-auto rounded-md border border-rule bg-white shadow-lg text-sm"
        >
          {matches.length === 0 && <li className="px-2 py-1.5 text-stone-400">No crop matches “{query}”</li>}
          {matches.map((m, i) => (
            <li
              key={m.crop.name}
              role="option"
              aria-selected={m.crop.name === value}
              onMouseDown={(e) => {
                e.preventDefault();
                pick(m.crop.name);
              }}
              onMouseEnter={() => setActive(i)}
              className={`px-2 py-1.5 cursor-pointer flex justify-between gap-2 ${
                i === active ? 'bg-emerald-50' : ''
              } ${m.crop.name === value ? 'font-semibold text-emerald-800' : 'text-stone-800'}`}
            >
              <span>{m.crop.name}</span>
              {m.via && <span className="text-[11px] text-stone-400">{m.via}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
