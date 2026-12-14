'use client';

/** Farms whose boundary finding two runs agreed on, waiting for a person (S18 review queue). */

import Link from 'next/link';
import { useEffect, useState } from 'react';
import { BOUNDARY_STATUS } from '../../components/boundary/BoundaryReview';
import { fmApi } from '../_lib/api';

interface Review { check_id: string; parcel_id: string; status: string; farm_code?: string | null; farmer_name?: string | null; village?: string | null; as_of: string }

export function BoundaryReviewsBanner() {
  const [rows, setRows] = useState<Review[] | null>(null);
  useEffect(() => {
    void fmApi<{ reviews: Review[] }>('boundary-reviews').then((r) => setRows(r.reviews)).catch(() => setRows([]));
  }, []);
  if (!rows?.length) return null;
  return (
    <details className="rounded-[12px] border border-warn/30 bg-warn-bg px-4 py-3 text-sm text-warn">
      <summary className="cursor-pointer select-none font-semibold">
        {rows.length} farm boundar{rows.length === 1 ? 'y' : 'ies'} to review: the satellite pixels do not fit the drawn line
      </summary>
      <ul className="mt-2 space-y-1 text-ink-2">
        {rows.map((r) => (
          <li key={r.check_id} className="flex flex-wrap items-center gap-2">
            <Link href={`/farm-monitoring/${r.parcel_id}`} className="font-medium text-accent hover:underline">
              {r.farm_code ?? r.parcel_id}{r.farmer_name ? ` · ${r.farmer_name}` : ''}
            </Link>
            <span>{BOUNDARY_STATUS[r.status]?.label ?? r.status}{r.village ? ` · ${r.village}` : ''}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
