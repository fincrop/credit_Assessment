'use client';

/**
 * The Zucarto app shell: dark sidebar built from the access table, and a top
 * bar with the console-wide location and season scope.
 *
 * Wraps every page except sign-in. The top bar is not sticky on purpose:
 * several pages pin their own toolbar at top-0 and must stay visible.
 */

import { useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useAuth } from '../providers/AuthProvider';
import { clearAgriStackSession, hasAgriStackSession, readSessionCreds } from '../../lib/agristackSession';
import { ROLE_LABELS, activeHref, navFor, normalizeRole, type NavItem, type NavSection, type Role } from '../../lib/access';
import { ALL_SEASONS, seasonOptions } from '../../lib/season';
import { ScopeProvider, useScope, type Place } from './ScopeProvider';
import { IconCalendar, IconChevronDown, IconClose, IconLogout, IconMenu, IconPanel, IconPin } from './icons';

const BARE_PATHS = ['/login'];
/** Overview pages that read the location scope; the filter shows only there. */
const SCOPE_PAGES = ['/', '/credit', '/farm-monitoring', '/clusters', '/esg'];
/** Overview pages that filter their farms by season; the season picker shows only there. */
const SEASON_PAGES = ['/', '/farm-monitoring'];
const COLLAPSE_KEY = 'zucarto.nav.collapsed';

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname() || '/';
  const { user } = useAuth();

  // The scope provider is always mounted: pages read the scope even while the
  // session is still loading (and during prerender), before the frame shows.
  const bare = BARE_PATHS.some((p) => pathname === p || pathname.startsWith(p + '/')) || !user;

  return (
    <ScopeProvider>
      {bare ? (
        <div id="main">{children}</div>
      ) : (
        <ShellFrame pathname={pathname} role={normalizeRole(user.role)} userName={user.name}>
          {children}
        </ShellFrame>
      )}
    </ScopeProvider>
  );
}

function ShellFrame({
  pathname,
  role,
  userName,
  children,
}: {
  pathname: string;
  role: Role;
  userName: string;
  children: React.ReactNode;
}) {
  const sections = useMemo(() => navFor(role), [role]);
  const active = activeHref(sections, pathname);
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);

  useEffect(() => {
    try {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- reads browser storage after hydration; reading it while rendering would not match the server render
      setCollapsed(window.localStorage.getItem(COLLAPSE_KEY) === '1');
    } catch {
      /* ignore */
    }
  }, []);

  // A new page closes the mobile drawer (reset while rendering, not in an effect).
  const [drawerPath, setDrawerPath] = useState(pathname);
  if (drawerPath !== pathname) {
    setDrawerPath(pathname);
    setDrawer(false);
  }

  const toggleCollapsed = () => {
    setCollapsed((c) => {
      try {
        window.localStorage.setItem(COLLAPSE_KEY, c ? '0' : '1');
      } catch {
        /* ignore */
      }
      return !c;
    });
  };

  return (
    <div className="min-h-screen flex bg-paper text-ink">
      {/* Desktop sidebar */}
      <aside
        className={`hidden lg:flex sticky top-0 h-screen shrink-0 flex-col bg-shell text-shell-ink transition-[width] duration-200 ${
          collapsed ? 'w-[72px]' : 'w-[248px]'
        }`}
      >
        <Sidebar sections={sections} active={active} collapsed={collapsed} role={role} onToggle={toggleCollapsed} />
      </aside>

      {/* Mobile drawer */}
      {drawer && (
        <div className="lg:hidden fixed inset-0 z-50 flex">
          <button type="button" aria-label="Close menu" className="absolute inset-0 bg-black/40" onClick={() => setDrawer(false)} />
          <aside className="relative w-[272px] max-w-[85vw] h-full flex flex-col bg-shell text-shell-ink shadow-overlay">
            <Sidebar sections={sections} active={active} collapsed={false} role={role} onClose={() => setDrawer(false)} />
          </aside>
        </div>
      )}

      <div className="flex-1 min-w-0 flex flex-col">
        <TopBar role={role} userName={userName} pathname={pathname} onMenu={() => setDrawer(true)} />
        <main id="main" className="flex-1 min-w-0">
          {children}
        </main>
      </div>
    </div>
  );
}

/* ---------------------------------------------------------------- sidebar */

function Sidebar({
  sections,
  active,
  collapsed,
  role,
  onToggle,
  onClose,
}: {
  sections: NavSection[];
  active: string | null;
  collapsed: boolean;
  role: Role;
  onToggle?: () => void;
  onClose?: () => void;
}) {
  return (
    <div className="flex h-full flex-col gap-6 overflow-y-auto px-3 py-4">
      <div className={`flex items-center gap-2.5 ${collapsed ? 'justify-center' : 'px-2'}`}>
        <Link href="/" className="flex items-center gap-2.5 min-w-0" aria-label="Zucarto home">
          <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-brand font-display text-[17px] font-bold text-brand-ink">
            Z
          </span>
          {!collapsed && (
            <span className="flex min-w-0 flex-col leading-tight">
              <span className="font-display text-[18px] font-semibold tracking-tight text-white">Zucarto</span>
              <span className="truncate text-[11px] text-shell-muted">{ROLE_LABELS[role]}</span>
            </span>
          )}
        </Link>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close menu"
            className="ml-auto grid h-9 w-9 place-items-center rounded-lg text-shell-ink hover:bg-shell-3"
          >
            <IconClose />
          </button>
        )}
      </div>

      {sections.map((section) => (
        <nav key={section.title} aria-label={section.title} className="flex flex-col gap-1">
          {!collapsed && <span className="label-mono px-2.5 pb-1.5 text-shell-muted">{section.title}</span>}
          {section.items.map((item) => (
            <SidebarItem key={item.href + item.label} item={item} active={active} collapsed={collapsed} />
          ))}
        </nav>
      ))}

      {onToggle && (
        <button
          type="button"
          onClick={onToggle}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          className={`mt-auto flex h-10 items-center gap-2.5 rounded-lg px-2.5 text-sm text-shell-muted hover:bg-shell-2 hover:text-white ${
            collapsed ? 'justify-center' : ''
          }`}
        >
          <IconPanel />
          {!collapsed && <span>Collapse</span>}
        </button>
      )}
    </div>
  );
}

function SidebarItem({ item, active, collapsed }: { item: NavItem; active: string | null; collapsed: boolean }) {
  const hrefs = [item.href, ...(item.children?.map((c) => c.href) ?? [])];
  const inSection = active != null && hrefs.includes(active);

  return (
    <div className="flex flex-col gap-0.5">
      <Link
        href={item.href}
        title={collapsed ? item.label : undefined}
        aria-current={inSection && !item.children ? 'page' : undefined}
        className={`flex h-10 items-center gap-2.5 rounded-lg px-2.5 text-sm transition-colors ${
          collapsed ? 'justify-center' : ''
        } ${inSection ? 'bg-shell-3 text-white' : 'text-shell-ink hover:bg-shell-2 hover:text-white'}`}
      >
        <span
          className={`grid h-[22px] w-[26px] shrink-0 place-items-center rounded-[5px] font-mono text-[10px] font-medium ${
            inSection ? 'bg-brand text-brand-ink' : 'bg-shell-3 text-shell-ink'
          }`}
        >
          {item.code}
        </span>
        {!collapsed && <span className="truncate">{item.label}</span>}
      </Link>
      {!collapsed && inSection && item.children && (
        <div className="flex flex-col gap-0.5 pb-1">
          {item.children.map((child) => {
            const on = child.href === active;
            return (
              <Link
                key={child.href + child.label}
                href={child.href}
                aria-current={on ? 'page' : undefined}
                className={`flex h-9 items-center rounded-lg pl-[46px] pr-2.5 text-[13px] transition-colors ${
                  on ? 'text-white font-medium' : 'text-shell-ink hover:bg-shell-2 hover:text-white'
                }`}
              >
                {child.label}
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}

/* ---------------------------------------------------------------- top bar */

function TopBar({ role, userName, pathname, onMenu }: { role: Role; userName: string; pathname: string; onMenu: () => void }) {
  const scope = useScope();
  const counts = scope.seasonCounts;
  const seasons = useMemo(() => seasonOptions(counts), [counts]);
  const showScope = SCOPE_PAGES.includes(pathname);
  const showSeason = SEASON_PAGES.includes(pathname);
  const total = counts ? Object.values(counts).reduce((a, b) => a + b, 0) : null;
  const optionLabel = (id: string, label: string) => {
    if (!counts) return label;
    const n = id === ALL_SEASONS.id ? total ?? 0 : counts[id] ?? 0;
    return `${label} · ${n} ${n === 1 ? 'farm' : 'farms'}`;
  };
  const initials =
    userName
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((w) => w[0]?.toUpperCase())
      .join('') || 'U';

  return (
    <header className="flex flex-wrap items-center gap-2.5 border-b border-rule bg-card px-4 py-3 sm:px-6">
      <button
        type="button"
        onClick={onMenu}
        aria-label="Open menu"
        className="lg:hidden grid h-10 w-10 place-items-center rounded-lg border border-rule-strong text-ink"
      >
        <IconMenu />
      </button>

      {showScope && <ScopePicker />}

      {showSeason && (
      <label className="flex h-10 items-center gap-2 rounded-lg border border-rule-strong bg-card pl-3 pr-2 text-[13px] text-ink"
             title="Crop season the farms were monitored in">
        <IconCalendar className="text-ink-2" />
        <span className="sr-only">Season</span>
        <select
          value={scope.season.id}
          onChange={(e) => {
            const next = seasons.find((s) => s.id === e.target.value);
            if (next) scope.setSeason(next);
          }}
          className="h-8 bg-transparent pr-1 text-[13px] outline-none"
        >
          {seasons.map((s) => (
            <option key={s.id} value={s.id}>
              {optionLabel(s.id, s.label)}
            </option>
          ))}
        </select>
      </label>
      )}

      <div className="ml-auto">
        <UserMenu role={role} userName={userName} initials={initials} />
      </div>
    </header>
  );
}

/** Avatar button → account panel: who is signed in, session tools, sign out. */
function UserMenu({ role, userName, initials }: { role: Role; userName: string; initials: string }) {
  const { user, logout } = useAuth();
  const scope = useScope();
  const [open, setOpen] = useState(false);
  const [agri, setAgri] = useState<string | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const item = 'flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-[13px] text-ink hover:bg-paper-raised';

  return (
    <div ref={boxRef} className="relative">
      <button type="button" aria-haspopup="menu" aria-expanded={open}
              onClick={() => {
                // Read the AgriStack session as the menu opens: it lives in browser storage.
                if (!open) setAgri(hasAgriStackSession() ? readSessionCreds()?.username ?? null : null);
                setOpen((v) => !v);
              }}
              className="flex items-center gap-2.5 rounded-xl py-1 pl-2 pr-1.5 hover:bg-paper">
        <span className="hidden flex-col items-end leading-tight sm:flex">
          <span className="text-[13px] font-medium text-ink">{userName}</span>
          <span className="text-[11px] text-ink-muted">{ROLE_LABELS[role]}</span>
        </span>
        <span className="grid h-9 w-9 place-items-center rounded-full bg-shell-3 text-[13px] font-semibold text-white">{initials}</span>
        <IconChevronDown className={`text-ink-2 transition ${open ? 'rotate-180' : ''}`} />
      </button>

      {open && (
        <div role="menu" className="absolute right-0 top-full z-[1300] mt-2 w-[280px] rounded-[14px] border border-rule bg-card p-2 shadow-overlay">
          <div className="flex items-center gap-3 px-3 pb-3 pt-2">
            <span className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-shell-3 text-[15px] font-semibold text-white">{initials}</span>
            <div className="min-w-0">
              <p className="truncate text-[14px] font-semibold text-ink">{userName}</p>
              <p className="truncate text-xs text-ink-muted">{user?.email}</p>
              <span className="mt-1 inline-block rounded-full bg-ok-bg px-2 py-0.5 text-[11px] font-semibold text-ok">{ROLE_LABELS[role]}</span>
              {user?.org_name && (
                <p className="mt-1 truncate text-xs text-ink-2">
                  {user.org_name} · {user.org_role === 'head' ? 'sees the whole organisation' : 'sees own records'}
                </p>
              )}
            </div>
          </div>
          <div className="border-t border-rule-soft py-1.5">
            <p className="label-mono px-3 pb-1 pt-1 text-[10px]">This session</p>
            <button type="button" role="menuitem" className={item}
                    onClick={() => { scope.setState(null); scope.setSeason(ALL_SEASONS); setOpen(false); }}>
              <IconPin className="text-ink-2" />
              <span className="min-w-0 flex-1">
                Reset location and season
                <span className="block text-[11px] text-ink-muted">Now: {scope.label} · {scope.season.label}</span>
              </span>
            </button>
            {agri ? (
              <button type="button" role="menuitem" className={item}
                      onClick={() => { clearAgriStackSession(); setAgri(null); }}>
                <span className="grid h-4 w-4 place-items-center font-mono text-[9px] font-bold text-info">AS</span>
                <span className="min-w-0 flex-1">
                  Sign out of AgriStack
                  <span className="block truncate text-[11px] text-ink-muted">Signed in as {agri} for this tab</span>
                </span>
              </button>
            ) : (
              <p className="flex items-center gap-2.5 px-3 py-2 text-[13px] text-ink-muted">
                <span className="grid h-4 w-4 place-items-center font-mono text-[9px] font-bold">AS</span>
                Not signed in to AgriStack
              </p>
            )}
          </div>
          <div className="border-t border-rule-soft pt-1.5">
            <button type="button" role="menuitem" onClick={() => void logout()} className={`${item} text-bad hover:bg-bad-bg`}>
              <IconLogout />
              Sign out
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

type LgdState = { lgd_code: string; name: string };
type LgdDistrict = { lgd_code: string; name: string };

function ScopePicker() {
  const scope = useScope();
  const [open, setOpen] = useState(false);
  const [states, setStates] = useState<LgdState[]>([]);
  const [stateDistricts, setDistricts] = useState<LgdDistrict[]>([]);
  const districts = scope.state ? stateDistricts : [];
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open || states.length) return;
    fetch('/api/location/states')
      .then((r) => r.json())
      .then((d) => setStates(Array.isArray(d.states) ? d.states : []))
      .catch(() => setStates([]));
  }, [open, states.length]);

  useEffect(() => {
    if (!scope.state) return;
    fetch(`/api/location/districts?state_code=${encodeURIComponent(scope.state.code)}`)
      .then((r) => r.json())
      .then((d) => setDistricts(Array.isArray(d.districts) ? d.districts : []))
      .catch(() => setDistricts([]));
  }, [scope.state]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const pick = (list: { lgd_code: string; name: string }[], code: string): Place | null => {
    const hit = list.find((x) => x.lgd_code === code);
    return hit ? { code: hit.lgd_code, name: hit.name } : null;
  };

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        aria-haspopup="dialog"
        className="flex h-10 max-w-[280px] items-center gap-2 rounded-lg border border-rule-strong bg-card px-3 text-[13px] text-ink hover:border-ink-muted"
      >
        <IconPin className="shrink-0 text-ink-2" />
        <span className="truncate">{scope.label}</span>
        <IconChevronDown size={14} className="shrink-0 text-ink-2" />
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Location scope"
          className="absolute left-0 top-12 z-40 w-[300px] rounded-xl border border-rule bg-card p-4 shadow-overlay"
        >
          <p className="label-mono mb-3">Location scope · every product</p>
          <label className="mb-3 flex flex-col gap-1.5 text-[12px] text-ink-2">
            State
            <select
              value={scope.state?.code ?? ''}
              onChange={(e) => scope.setState(pick(states, e.target.value))}
              className="h-10 rounded-lg border border-rule-strong bg-card px-2.5 text-[14px] text-ink"
            >
              <option value="">All states</option>
              {states.map((s) => (
                <option key={s.lgd_code} value={s.lgd_code}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label className="mb-4 flex flex-col gap-1.5 text-[12px] text-ink-2">
            District
            <select
              value={scope.district?.code ?? ''}
              disabled={!scope.state}
              onChange={(e) => scope.setDistrict(pick(districts, e.target.value))}
              className="h-10 rounded-lg border border-rule-strong bg-card px-2.5 text-[14px] text-ink disabled:bg-paper disabled:text-ink-muted"
            >
              <option value="">{scope.state ? 'All districts' : 'Choose a state first'}</option>
              {districts.map((d) => (
                <option key={d.lgd_code} value={d.lgd_code}>
                  {d.name}
                </option>
              ))}
            </select>
          </label>
          <div className="flex items-center justify-between">
            <button
              type="button"
              onClick={() => scope.setState(null)}
              className="text-[13px] text-ink-2 hover:text-ink underline-offset-2 hover:underline"
            >
              Clear
            </button>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="h-9 rounded-lg bg-brand px-4 text-[13px] font-semibold text-brand-ink hover:bg-brand-hover"
            >
              Done
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
