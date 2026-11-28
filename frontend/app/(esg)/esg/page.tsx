'use client';

/**
 * ESG & Carbon DMRV: entry page.
 *
 * The module's screens are built from the owner's separate ESG package; this
 * page holds its place in the console so the route, the sidebar entry and the
 * access rules are already in force.
 */

import { useScope } from '../../components/shell/ScopeProvider';

export default function EsgPage() {
  const scope = useScope();
  return (
    <div className="mx-auto flex w-full max-w-[1280px] flex-col gap-6 px-4 py-6 sm:px-8 sm:py-8">
      <div className="flex flex-col gap-1.5">
        <span className="label-mono">ESG & Carbon DMRV · {scope.label}</span>
        <h1 className="font-display text-[28px] font-semibold tracking-tight text-ink">Projects</h1>
      </div>
      <section className="rounded-[14px] border border-rule bg-card px-6 py-10 text-center">
        <p className="text-base font-medium text-ink">No projects in this scope yet</p>
        <p className="mx-auto mt-2 max-w-[520px] text-sm leading-relaxed text-ink-2">
          Project areas, carbon measurement, monitoring evidence and verification reports appear here once projects are
          added.
        </p>
      </section>
    </div>
  );
}
