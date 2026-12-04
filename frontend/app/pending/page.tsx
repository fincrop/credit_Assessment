'use client';

/** Where a new sign-up lands until a Super Admin gives it a role and an organisation. */

import { useAuth } from '../components/providers/AuthProvider';

export default function PendingPage() {
  const { user, logout } = useAuth();
  return (
    <div className="grid min-h-[70vh] place-items-center px-4 py-10">
      <section className="w-full max-w-lg rounded-[16px] border border-rule bg-card p-8">
        <p className="label-mono">Zucarto · access pending</p>
        <h1 className="mt-2 font-display text-[26px] font-semibold tracking-tight text-ink">Your account is waiting for access</h1>
        <p className="mt-3 text-[15px] leading-relaxed text-ink-2">
          You are signed in as <b className="text-ink">{user?.email}</b>. A Zucarto administrator will add you to your
          organisation and choose what you can open. Sign in again once they confirm.
        </p>
        <button type="button" onClick={() => void logout()}
                className="mt-6 inline-flex h-10 items-center rounded-lg border border-rule-strong bg-card px-4 text-sm font-medium text-ink hover:border-ink-muted">
          Sign out
        </button>
      </section>
    </div>
  );
}
