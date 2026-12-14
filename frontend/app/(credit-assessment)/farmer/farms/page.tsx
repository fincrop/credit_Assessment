'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useAuth } from '../../../components/providers/AuthProvider';
import { FarmerDetailPanel, FarmerFarmsTable } from '../../../components/farmers/FarmerFarmsTable';
import type { FarmerListItem } from '../../../lib/farmerLocation';

export default function SavedFarmsPage() {
  const { user, loading } = useAuth();
  const router = useRouter();
  const [farmers, setFarmers] = useState<FarmerListItem[]>([]);
  const [selected, setSelected] = useState<FarmerListItem | null>(null);
  const [fetching, setFetching] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    setFetching(true);
    try {
      const res = await fetch('/api/farms');
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to load');
      setFarmers(data.farmers || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load');
    } finally {
      setFetching(false);
    }
  };

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loads from the API when the page opens: syncing with the server is what this effect is for
    if (!loading && user) load();
  }, [loading, user]);

  if (loading) {
    return (
      <div className="min-h-screen bg-paper flex items-center justify-center text-ink-muted text-sm">
        Loading…
      </div>
    );
  }

  if (!user) {
    router.replace('/login?callbackUrl=/farmer/farms');
    return null;
  }

  const handleDelete = async (id: string) => {
    if (!confirm('Delete this farmer and all farm boundaries?')) return;
    const res = await fetch(`/api/farms/${id}`, { method: 'DELETE' });
    if (res.ok) {
      setFarmers((prev) => prev.filter((f) => f._id !== id));
      if (selected?._id === id) setSelected(null);
    }
  };

  return (
    <div className="min-h-screen bg-paper text-ink">
      <header className="page-shell flex flex-wrap items-end justify-between gap-3 pt-6">
        <div className="flex flex-col gap-1.5">
          <span className="label-mono">Credit Assessment · farmer records</span>
          <h1 className="font-display text-[28px] font-semibold tracking-tight text-ink">Farmers</h1>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href="/farmer" className="inline-flex h-10 items-center rounded-lg border border-rule-strong bg-card px-4 text-sm text-ink hover:border-ink-muted">
            Add farmer manually
          </Link>
          <Link href="/dashboard" className="inline-flex h-10 items-center rounded-lg bg-brand px-4 text-sm font-semibold text-brand-ink hover:bg-brand-hover">
            New assessment
          </Link>
        </div>
      </header>

      <main className="page-shell py-6">
        {error && (
          <div className="mb-4 rounded-lg border border-bad/20 bg-bad-bg px-4 py-3 text-sm text-bad">
            {error}
          </div>
        )}

        {fetching ? (
          <p className="text-sm text-ink-muted">Loading farms…</p>
        ) : farmers.length === 0 ? (
          <div className="text-center py-20 border border-dashed border-rule rounded-xl">
            <p className="mb-4 text-ink-2">No farmers yet.</p>
            <Link href="/dashboard" className="text-sm font-medium text-accent hover:underline">
              Import one from AgriStack →
            </Link>
          </div>
        ) : (
          <div className="grid lg:grid-cols-[1fr_320px] gap-6">
            <FarmerFarmsTable
              farmers={farmers}
              selectedId={selected?._id}
              onSelect={setSelected}
              onDelete={handleDelete}
              showManageActions
            />
            <FarmerDetailPanel
              selected={selected}
              onDelete={handleDelete}
              showManageActions
            />
          </div>
        )}
      </main>
    </div>
  );
}
