/**
 * Who sees what in the Zucarto console.
 *
 * One table drives three things, so they cannot drift apart:
 *   - the sidebar (navFor),
 *   - the page and API guard in proxy.ts (canAccessPath),
 *   - which product cards the Overview shows (hasModule).
 *
 * The guard is the enforcement; the sidebar only hides what the guard would
 * refuse. Edge-safe: no Node imports, proxy.ts runs this.
 */

export type Role = 'super_admin' | 'bank' | 'agribusiness' | 'esg' | 'cluster' | 'farmer' | 'pending';

export type Module = 'overview' | 'credit' | 'agristack' | 'farm' | 'cluster' | 'esg' | 'admin';

export const ROLE_LABELS: Record<Role, string> = {
  super_admin: 'Super Admin',
  bank: 'Bank / NBFC',
  agribusiness: 'Agribusiness',
  esg: 'ESG / Carbon',
  cluster: 'Cluster-level user',
  farmer: 'Farmer',
  pending: 'Awaiting access',
};

/** Roles a Super Admin can give a login (everything except the sign-up holding role). */
export const ASSIGNABLE_ROLES: Role[] = ['super_admin', 'bank', 'agribusiness', 'esg', 'cluster', 'farmer'];

const ROLE_MODULES: Record<Role, Module[]> = {
  super_admin: ['overview', 'credit', 'agristack', 'farm', 'cluster', 'esg', 'admin'],
  // ESG serves every client type (28 Nov 2026): lenders (climate risk), agribusiness (EUDR,
  // BRSR value chain) and carbon / ESG clients, who also register their project plots.
  bank: ['overview', 'credit', 'agristack', 'farm', 'cluster', 'esg'],
  agribusiness: ['overview', 'agristack', 'farm', 'cluster', 'esg'],
  esg: ['overview', 'agristack', 'farm', 'esg'],
  cluster: ['cluster'],
  farmer: ['farm'],
  pending: [],
};

/**
 * Map the stored `users.role` string onto a Role.
 *
 * Accounts created before roles existed carry 'user' (signup's default) or
 * nothing. They keep the full console they had, so they map to super_admin;
 * new client accounts must be given an explicit role.
 */
export function normalizeRole(raw: string | null | undefined): Role {
  const r = String(raw || '').trim().toLowerCase().replace(/[\s/-]+/g, '_');
  switch (r) {
    case 'bank':
    case 'nbfc':
    case 'bank_nbfc':
    case 'lender':
      return 'bank';
    case 'agribusiness':
    case 'agri':
    case 'agri_business':
      return 'agribusiness';
    case 'esg':
    case 'carbon':
    case 'esg_carbon':
      return 'esg';
    case 'cluster':
    case 'cluster_user':
    case 'regional':
      return 'cluster';
    case 'farmer':
      return 'farmer';
    case 'pending':
      return 'pending';
    default:
      return 'super_admin';
  }
}

export function hasModule(role: Role, module: Module): boolean {
  return ROLE_MODULES[role].includes(module);
}

/* ---------------------------------------------------------------- routes */

type Rule = { prefix: string; exact?: boolean; anyOf: Module[] };

// Longest prefix wins, so '/agristack/connect' overrides '/agristack'.
const RULES: Rule[] = [
  { prefix: '/', exact: true, anyOf: ['overview'] },

  { prefix: '/credit', anyOf: ['credit'] },
  { prefix: '/dashboard', anyOf: ['credit'] },
  { prefix: '/farmer', anyOf: ['credit'] },
  { prefix: '/report', anyOf: ['credit'] },
  { prefix: '/agristack/connect', anyOf: ['agristack'] },
  { prefix: '/agristack', anyOf: ['admin'] }, // API sandbox: a developer tool
  { prefix: '/farm-monitoring', anyOf: ['farm'] },
  { prefix: '/clusters', anyOf: ['cluster'] },
  { prefix: '/classification', anyOf: ['cluster'] },
  { prefix: '/monitoring', anyOf: ['cluster'] },
  { prefix: '/esg', anyOf: ['esg'] },
  { prefix: '/admin', anyOf: ['admin'] },

  { prefix: '/api/assess', anyOf: ['credit'] },
  { prefix: '/api/assessments', anyOf: ['credit'] },
  { prefix: '/api/report', anyOf: ['credit'] },
  { prefix: '/api/farms', anyOf: ['credit'] },
  { prefix: '/api/farm-info', anyOf: ['credit', 'agristack'] },
  { prefix: '/api/agristack', anyOf: ['agristack', 'admin'] },
  { prefix: '/api/token', anyOf: ['agristack', 'admin'] },
  { prefix: '/api/ingest-farmer', anyOf: ['agristack', 'admin'] },
  { prefix: '/api/krishi-dss-seek', anyOf: ['agristack', 'admin'] },
  { prefix: '/api/webhook-responses', anyOf: ['admin'] },
  { prefix: '/api/farm-monitoring', anyOf: ['farm'] },
  { prefix: '/api/classification', anyOf: ['cluster'] },
  { prefix: '/api/monitoring', anyOf: ['cluster'] },
  { prefix: '/api/clusters', anyOf: ['cluster'] },
  { prefix: '/api/esg', anyOf: ['esg'] },
  { prefix: '/api/admin', anyOf: ['admin'] },
];

/** All a login awaiting approval may reach: the waiting page and its own session. */
const PENDING_PATHS = ['/pending', '/api/me', '/api/logout'];

function matches(rule: Rule, pathname: string): boolean {
  if (rule.exact) return pathname === rule.prefix;
  return pathname === rule.prefix || pathname.startsWith(rule.prefix + '/');
}

/** True when the role may open this page or call this API. Unlisted paths are open to any signed-in user. */
export function canAccessPath(role: Role, pathname: string): boolean {
  if (role === 'pending') return PENDING_PATHS.some((p) => pathname === p || pathname.startsWith(p + '/'));
  let best: Rule | null = null;
  for (const rule of RULES) {
    if (matches(rule, pathname) && (!best || rule.prefix.length > best.prefix.length)) best = rule;
  }
  if (!best) return true;
  return best.anyOf.some((m) => hasModule(role, m));
}

/* ------------------------------------------------------------------- nav */

export type NavLink = { label: string; href: string };
export type NavItem = NavLink & { code: string; children?: NavLink[] };
export type NavSection = { title: string; items: NavItem[] };

const CREDIT: NavItem = {
  code: 'CA',
  label: 'Credit Assessment',
  href: '/credit',
  children: [
    { label: 'Portfolio', href: '/credit' },
    { label: 'Farmers', href: '/farmer/farms' },
    { label: 'New assessment', href: '/dashboard' },
    { label: 'Add farmer manually', href: '/farmer' },
  ],
};

const FARM: NavItem = {
  code: 'FM',
  label: 'Farm Monitoring',
  href: '/farm-monitoring',
  children: [
    { label: 'Farms', href: '/farm-monitoring' },
    { label: 'Register farms', href: '/farm-monitoring?register=1' },
  ],
};

const CLUSTER: NavItem = {
  code: 'CL',
  label: 'Cluster Analysis',
  href: '/clusters',
  children: [
    { label: 'Regional compare', href: '/clusters' },
    { label: 'Crop maps', href: '/classification' },
    { label: 'Field monitoring', href: '/monitoring' },
  ],
};

const ESG: NavItem = {
  code: 'ES',
  label: 'ESG & Carbon DMRV',
  href: '/esg',
  children: [
    { label: 'Projects', href: '/esg' },
    { label: 'New project', href: '/esg?new=1' },
  ],
};
const OVERVIEW: NavItem = { code: 'OV', label: 'Overview', href: '/' };

export function navFor(role: Role): NavSection[] {
  switch (role) {
    case 'super_admin':
      return [
        { title: 'Workspace', items: [OVERVIEW, CREDIT, FARM, CLUSTER, ESG] },
        {
          title: 'Administration',
          items: [
            { code: 'OU', label: 'Organisations & users', href: '/admin' },
            { code: 'AS', label: 'AgriStack API sandbox', href: '/agristack' },
          ],
        },
      ];
    case 'bank':
      return [{ title: 'Workspace', items: [OVERVIEW, CREDIT, { ...FARM, children: undefined }, CLUSTER, ESG] }];
    case 'agribusiness':
      return [{ title: 'Workspace', items: [OVERVIEW, FARM, CLUSTER, ESG] }];
    case 'esg':
      return [{ title: 'Workspace', items: [OVERVIEW, ESG, FARM] }];
    case 'cluster':
      return [{ title: 'Workspace', items: [CLUSTER] }];
    case 'farmer':
      return [{ title: 'Workspace', items: [{ code: 'MF', label: 'My farms', href: '/farm-monitoring' }] }];
    case 'pending':
      return [{ title: 'Workspace', items: [{ code: 'AW', label: 'Access pending', href: '/pending' }] }];
  }
}

/** Where a role lands when it opens '/' without the Overview module. */
export function homeFor(role: Role): string {
  return hasModule(role, 'overview') ? '/' : navFor(role)[0].items[0].href;
}

/** The nav href that best matches the current path (longest prefix), for highlighting. */
export function activeHref(sections: NavSection[], pathname: string): string | null {
  let best: string | null = null;
  const consider = (href: string) => {
    const path = href.split('?')[0];
    const hit = path === '/' ? pathname === '/' : pathname === path || pathname.startsWith(path + '/');
    if (hit && (!best || path.length > best.split('?')[0].length)) best = href;
  };
  for (const s of sections) for (const i of s.items) {
    consider(i.href);
    i.children?.forEach((c) => consider(c.href));
  }
  return best;
}
