/**
 * Smoke tests for the pure decision logic — no test runner, no DOM.
 *
 *   npm run smoke
 *
 * These cover the two things that are silently wrong when they break: which
 * terminal state a payload resolves to (a refusal misread as a low score is
 * the worst failure this product has), and whether every consumer agrees on
 * the colour of a given index. Both were real defects; both are cheap to
 * re-break. Exits non-zero on any failure so CI can gate on it.
 */
import { terminalStateOf, terminalStateOfFarm, terminalStateOfReport, landCoverLabel } from '../app/(credit-assessment)/_lib/terminalState';
import { bandForIndex, scoreColor, bandForRiskCategory, toKbsScore } from '../app/lib/kbsScore';
import { linePath, segments, linearScale, ticks, areaPath } from '../app/(credit-assessment)/_lib/chart';
import { areaMismatchOf, areaMismatchSkipReason, formatHa } from '../app/(credit-assessment)/_lib/areaMismatch';
import {
  isMonitoringAreaTooSmall,
  MONITORING_MIN_HA,
} from '../app/(credit-assessment)/_lib/plotSkipMessage';
import { inferCyclesFromNdvi, resolveCropCycles } from '../app/(credit-assessment)/_lib/ndviCycles';
import { apiErrorMessage, nonJsonApiMessage } from '../app/lib/httpJson';
import { activeHref, canAccessPath, homeFor, navFor, normalizeRole } from '../app/lib/access';
import { recentSeasons, seasonFor, parseSeason } from '../app/lib/season';
import { aggregateRegions } from '../app/lib/regionCompare';
import { canSeeRecord, farmScopeHeaders, jobOwnerFilter, ownerFields, ownerFilter, scopeOf } from '../app/lib/ownerScope';

let failures = 0;
const t = (name: string, got: unknown, want: unknown) => {
  const pass = JSON.stringify(got) === JSON.stringify(want);
  if (!pass) failures += 1;
  console.log(
    `${pass ? 'ok  ' : 'FAIL'} ${name}` +
      (pass ? '' : `  got=${JSON.stringify(got)} want=${JSON.stringify(want)}`)
  );
};

// --- terminal states ---
t('reject -> NOT_FARMLAND',
  terminalStateOf({ status: 'REJECTED_NOT_AGRICULTURAL', rejection_reason: 'open water',
                    land_cover: { class: 'WATER', confidence: 0.91 } } as never).state, 'NOT_FARMLAND');
t('reject keeps backend reason',
  terminalStateOf({ status: 'REJECTED_NOT_AGRICULTURAL', rejection_reason: 'open water' } as never).reason, 'open water');
t('insufficient -> UNOBSERVED',
  terminalStateOf({ status: 'INSUFFICIENT_DATA', insufficient_reason: '4 px' } as never).state, 'UNOBSERVED');
t('insufficient prefers specific cause',
  terminalStateOf({ status: 'INSUFFICIENT_DATA', insufficient_reason: 'too small',
                    data_sufficiency: { reason: 'generic' } } as never).reason, 'too small');
t('failed -> FAILED', terminalStateOf({ status: 'FAILED', error: 'boom' } as never).state, 'FAILED');
t('scored -> SCORED',
  terminalStateOf({ status: 'SUCCESS', risk_assessment: { index_score: 61 } } as never).state, 'SCORED');
t('success w/o score -> PENDING', terminalStateOf({ status: 'SUCCESS' } as never).state, 'PENDING');
t('report reject -> NOT_FARMLAND',
  terminalStateOfReport({ status: 'REJECTED_NOT_AGRICULTURAL',
    land_cover: { class: 'WATER', reason: 'open water' } } as never).state, 'NOT_FARMLAND');
t('report insufficient -> UNOBSERVED',
  terminalStateOfReport({ status: 'INSUFFICIENT_DATA',
    parcel_viability: { reason: '5 px' } } as never).state, 'UNOBSERVED');
t('report scored -> SCORED',
  terminalStateOfReport({ status: 'SUCCESS', score: { kbs: 592, index_score: 48.7 } } as never).state, 'SCORED');
t('null -> PENDING', terminalStateOf(null).state, 'PENDING');
t('refusal is never scorable',
  terminalStateOf({ status: 'INSUFFICIENT_DATA' } as never).scorable, false);

// --- slim per-plot records: the prefix is load-bearing ---
t('plot not_agricultural',
  terminalStateOfFarm({ skipped_reason: 'not_agricultural:BUILTUP' } as never).state, 'NOT_FARMLAND');
t('plot insufficient',
  terminalStateOfFarm({ skipped_reason: 'insufficient_observation' } as never).state, 'UNOBSERVED');
t('plot area mismatch still UNOBSERVED',
  terminalStateOfFarm({ skipped_reason: 'insufficient_observation:area_mismatch' } as never).state, 'UNOBSERVED');
t('plot error',
  terminalStateOfFarm({ skipped_reason: 'error: ee timeout' } as never).state, 'FAILED');
t('plot error strips prefix',
  terminalStateOfFarm({ skipped_reason: 'error: ee timeout' } as never).reason, 'ee timeout');
t('plot scored', terminalStateOfFarm({ index_score: 55 } as never).state, 'SCORED');
t('landCoverLabel', landCoverLabel('BUILTUP'), 'Built-up land');
t('landCoverLabel unknown passthrough', landCoverLabel('MANGROVE'), 'MANGROVE');

// --- one mapping: band boundaries must line up with KBS quartiles ---
t('index 0   -> Poor',       bandForIndex(0)?.name, 'Poor');
t('index 24.9-> Poor',       bandForIndex(24.9)?.name, 'Poor');
t('index 25  -> Fair',       bandForIndex(25)?.name, 'Fair');
t('index 50  -> Good',       bandForIndex(50)?.name, 'Good');
t('index 68  -> Good',       bandForIndex(68)?.name, 'Good');   // the disputed value
t('index 75  -> Excellent',  bandForIndex(75)?.name, 'Excellent');
t('index 100 -> Excellent',  bandForIndex(100)?.name, 'Excellent');
t('kbs of 68', toKbsScore(68), 708);
t('null index -> no band',   bandForIndex(null), null);
t('null index -> grey',      scoreColor(null), '#A8A29E');

// the whole point of item 1: every consumer agrees on 68
t('68 colour == Good colour', scoreColor(68), bandForIndex(68)!.color);

// --- risk category mapping, incl. the VERY_HIGH substring trap ---
t('LOW -> Excellent',       bandForRiskCategory('LOW')?.name, 'Excellent');
t('MEDIUM -> Good',         bandForRiskCategory('MEDIUM')?.name, 'Good');
t('HIGH -> Fair',           bandForRiskCategory('HIGH')?.name, 'Fair');
t('VERY_HIGH -> Poor',      bandForRiskCategory('VERY_HIGH')?.name, 'Poor');
t('VERY HIGH (space)',      bandForRiskCategory('VERY HIGH')?.name, 'Poor');
t('unknown cat -> null',    bandForRiskCategory('INSUFFICIENT_DATA'), null);

/* ── Score build-up arithmetic (ScoreWaterfall) ──────────────────────────
   Mirrors risk_index_engine.py:
     additive  = Σ (score_i × weight_i / 100)
     raw_index = clip(additive + benefits.bonus)
     index     = clip(raw_index × gate)
   If the panel's arithmetic drifts from the engine's, the waterfall shows a
   reader a derivation that did not happen. */
const contribution = (score: number, weight: number) => (score * weight) / 100;

const SUBS = { landuse: 71, vigor: 42, stability: 65.5, weather: 56 };
const W = { landuse: 30, vigor: 35, stability: 20, weather: 15 };
const additive =
  contribution(SUBS.landuse, W.landuse) +
  contribution(SUBS.vigor, W.vigor) +
  contribution(SUBS.stability, W.stability) +
  contribution(SUBS.weather, W.weather);

t('weights sum to 100', W.landuse + W.vigor + W.stability + W.weather, 100);
// 21.3 + 14.7 + 13.1 + 8.4
t('additive composite', Number(additive.toFixed(1)), 57.5);
t('gated index', Number((additive * 0.924).toFixed(1)), 53.1);
t('gate loss is raw minus index',
  Number((additive - additive * 0.924).toFixed(1)), 4.4);

// Headroom is the number a loan officer acts on: points still available.
t('weakest driver has most headroom',
  Number((W.vigor - contribution(SUBS.vigor, W.vigor)).toFixed(1)), 20.3);
t('headroom + contribution == weight',
  Number((contribution(SUBS.vigor, W.vigor) + (W.vigor - contribution(SUBS.vigor, W.vigor))).toFixed(1)),
  W.vigor);

// A perfect holding must reach exactly the top of the scale, or the bar
// silently implies unreachable headroom.
t('all-100 reaches the index ceiling',
  contribution(100, W.landuse) + contribution(100, W.vigor) +
    contribution(100, W.stability) + contribution(100, W.weather), 100);
t('index 100 maps to KBS max', toKbsScore(100), 900);

/* -- Chart primitives: the rules that keep the trajectory honest ---------
   A line drawn across a bin with no observation asserts a measurement that
   was never taken. This is the single most important property of the NDVI
   chart, and it is one `M` vs `L` away from being silently wrong. */
const withGap = [
  { x: 0, y: 10 },
  { x: 10, y: 20 },
  { x: 20, y: null },
  { x: 30, y: 40 },
];
const d = linePath(withGap);
t('gap starts a new subpath, not a bridge', (d.match(/M/g) || []).length, 2);
t('no segment spans the gap', d.includes('L30.00'), false);
t('all-null series draws nothing', linePath([{ x: 0, y: null }]), '');
t('NaN counts as no observation', linePath([{ x: 0, y: NaN }, { x: 1, y: 5 }]).startsWith('M1.00'), true);

t('segments splits on the gap', segments(withGap).length, 2);
t('segments drop the null', segments(withGap).flat().length, 3);
t('empty in, empty out', segments([]).length, 0);

/* An area fill must close to the baseline, never to the previous point --
   otherwise the shaded region implies coverage across a gap. */
const ap = areaPath([{ x: 0, y: 10 }, { x: 10, y: 20 }], 100);
t('area closes to baseline', ap.endsWith('Z'), true);
t('area returns along the baseline', ap.includes('L10.00 100.00'), true);

/* Scales */
const sc = linearScale([0, 100], [0, 200]);
t('scale maps domain start', sc(0), 0);
t('scale maps domain end', sc(100), 200);
t('scale is linear', sc(25), 50);
t('scale inverts', sc.invert(50), 25);
t('inverted range works (y axis)', linearScale([0, 1], [200, 0])(1), 0);
t('zero-width domain does not divide by zero', Number.isFinite(linearScale([5, 5], [0, 10])(5)), true);

// Float accumulation used to emit 0.6000000000000001 here, which reaches an
// axis as a label unless every caller remembers to format it.
t('ticks land on round numbers', ticks([0, 1], 4).join(','), '0,0.2,0.4,0.6,0.8,1');
t('ticks handle a flat domain', ticks([3, 3]).length, 1);
t('ticks cover an integer domain', ticks([0, 100], 5).join(','), '0,20,40,60,80,100');
t('ticks respect a non-zero start', ticks([12, 30], 3).join(','), '15,20,25,30');

const mismatch = areaMismatchOf({ registeredHa: 0.67, measuredHa: 0.04 });
t('agristack vs mapped mismatch detected', mismatch != null, true);
t('mismatch flags measured much smaller', mismatch?.measuredMuchSmaller, true);
t('matching areas are not flagged', areaMismatchOf({ registeredHa: 1.2, measuredHa: 1.18 }), null);
t('formatHa keeps tiny plots precise', formatHa(0.004), '0.004 ha');
t(
  'area mismatch skip reason explains scoring',
  areaMismatchSkipReason({ registeredHa: 0.04, measuredHa: 0.07, ratio: 1.75, measuredMuchSmaller: false }).startsWith('Skipped'),
  true
);
t(
  '0.07 ha plot is below monitoring floor',
  isMonitoringAreaTooSmall({
    skipped_reason: 'insufficient_observation:too_small',
    parcel_viability: {
      outcome: 'not_viable',
      reason: 'Parcel covers about 7 Sentinel-2 pixel(s) (0.0700 ha).',
      evidence: {
        effective_ha: 0.07,
        geometry_ha: 0.07,
        registered_ha: 0.04,
        approx_pixels: 7,
        areas_disagree: true,
        thresholds: { min_pixels_hard: 15 },
      },
    },
  } as never),
  true
);
t('monitoring floor matches backend policy', MONITORING_MIN_HA, 0.15);

/* Modest NDVI ~0.5 crops must still count as growing seasons. */
function isoDaysFrom(start: string, n: number, step = 10): string[] {
  const t0 = new Date(start).getTime();
  return Array.from({ length: n }, (_, i) =>
    new Date(t0 + i * step * 86400000).toISOString().slice(0, 10)
  );
}
function hat(peak: number, length: number, base = 0.22): number[] {
  const half = Math.floor(length / 2);
  const up = Array.from({ length: half }, (_, i) => base + ((peak - base) * i) / Math.max(1, half - 1));
  const down = Array.from(
    { length: length - half },
    (_, i) => peak + ((base - peak) * i) / Math.max(1, length - half - 1)
  );
  return [...up, ...down];
}
const modestProfile = [
  ...Array(5).fill(0.22),
  ...hat(0.50, 12),
  ...Array(6).fill(0.20),
  ...hat(0.48, 11),
  ...Array(6).fill(0.21),
  ...hat(0.52, 12),
  ...Array(5).fill(0.20),
];
const modestTraj = { dates: isoDaysFrom('2023-06-15', modestProfile.length), ndvi: modestProfile, comparison_available: false };
const modestCycles = inferCyclesFromNdvi(modestTraj);
t('NDVI ~0.5 seasons are detected', modestCycles.length >= 3, true);

const mixedProfile = [
  ...Array(3).fill(0.22),
  ...hat(0.74, 14, 0.20),
  ...Array(5).fill(0.22),
  ...hat(0.50, 11, 0.20),
  ...Array(5).fill(0.20),
  ...hat(0.70, 14, 0.20),
  ...Array(5).fill(0.21),
  ...hat(0.48, 11, 0.20),
  ...Array(5).fill(0.20),
  ...hat(0.72, 14, 0.20),
  ...Array(5).fill(0.21),
  ...hat(0.52, 11, 0.20),
  ...Array(4).fill(0.20),
];
const mixedTraj = { dates: isoDaysFrom('2023-06-15', mixedProfile.length), ndvi: mixedProfile, comparison_available: false };
const mixedCycles = inferCyclesFromNdvi(mixedTraj);
t('kharif + modest rabi are both found', mixedCycles.length >= 5, true);
t('resolveCropCycles prefers richer NDVI read', resolveCropCycles([], mixedTraj).length >= 5, true);
t('barren wobble is not a season', inferCyclesFromNdvi({
  dates: isoDaysFrom('2023-06-15', 40),
  ndvi: Array.from({ length: 40 }, (_, i) => 0.12 + 0.012 * ((i * 7) % 5)),
  comparison_available: false,
}).length, 0);

// --- httpJson (API error messages) ---

t(
  'nonJson 404 mentions redeploy',
  nonJsonApiMessage(404, '<!DOCTYPE html><html>', 'Prepare farms').includes('404'),
  true
);
t(
  'apiErrorMessage prefers JSON error field',
  apiErrorMessage(
    {
      status: 502,
      ok: false,
      data: { error: 'AgriStack token failed' },
      text: '{"error":"AgriStack token failed"}',
      isJson: true,
    },
    'fallback'
  ),
  'AgriStack token failed'
);

// --- access (role gate + sidebar) ---

t('legacy "user" role keeps the full console', normalizeRole('user'), 'super_admin');
t('missing role keeps the full console', normalizeRole(undefined), 'super_admin');
t('NBFC alias maps to bank', normalizeRole('NBFC'), 'bank');
t('Agri-Business alias maps to agribusiness', normalizeRole('Agri-Business'), 'agribusiness');
t('bank opens credit portfolio', canAccessPath('bank', '/credit'), true);
t('bank opens farm monitoring (all client farms)', canAccessPath('bank', '/farm-monitoring/abc'), true);
t('bank opens cluster analysis', canAccessPath('bank', '/clusters'), true);
t('bank opens ESG (climate risk, EUDR)', canAccessPath('bank', '/esg'), true);
t('cluster user cannot open ESG', canAccessPath('cluster', '/esg'), false);
t('ESG proxy follows the ESG module', [canAccessPath('agribusiness', '/api/esg/projects'), canAccessPath('farmer', '/api/esg/projects')], [true, false]);
t('bank cannot open the AgriStack sandbox', canAccessPath('bank', '/agristack'), false);
t('bank can connect AgriStack', canAccessPath('bank', '/agristack/connect'), true);
t('agribusiness cannot open credit', canAccessPath('agribusiness', '/dashboard'), false);
t('agribusiness cannot call credit APIs', canAccessPath('agribusiness', '/api/assess'), false);
t('agribusiness can connect AgriStack', canAccessPath('agribusiness', '/agristack/connect'), true);
t('agribusiness may write farm-info (AgriStack register)', canAccessPath('agribusiness', '/api/farm-info'), true);
t('agribusiness opens cluster analysis', canAccessPath('agribusiness', '/classification'), true);
t('esg registers project plots in farm monitoring', canAccessPath('esg', '/farm-monitoring'), true);
t('cluster user has no overview', canAccessPath('cluster', '/'), false);
t('cluster user lands on clusters', homeFor('cluster'), '/clusters');
t('farmer lands on own farms', homeFor('farmer'), '/farm-monitoring');
t('farmer cannot call cluster APIs', canAccessPath('farmer', '/api/clusters/x'), false);
t('/farmer prefix does not swallow /farm-monitoring', canAccessPath('agribusiness', '/farm-monitoring'), true);
t('signed-in users may read locations', canAccessPath('esg', '/api/location/states'), true);
t('every nav link is allowed for its own role',
  (['super_admin', 'bank', 'agribusiness', 'esg', 'cluster', 'farmer'] as const).every((r) =>
    navFor(r).every((s) => s.items.every((i) => [i.href, ...(i.children ?? []).map((c) => c.href)]
      .every((h) => canAccessPath(r, h.split('?')[0]))))),
  true);
t('active nav prefers the longest match', activeHref(navFor('super_admin'), '/farmer/farms'), '/farmer/farms');
t('farm nav opens the register form', navFor('agribusiness').flatMap((x) => x.items).find((i) => i.href === '/farm-monitoring')?.children?.some((c) => c.href === '/farm-monitoring?register=1'), true);
t('overview active only on /', activeHref(navFor('bank'), '/'), '/');

// --- seasons ---

t('late November is rabi', seasonFor(new Date(2026, 10, 28)).label, 'Rabi 2026–27');
t('February is the previous rabi', seasonFor(new Date(2027, 1, 10)).id, 'rabi-2026');
t('July is kharif', seasonFor(new Date(2026, 6, 1)).id, 'kharif-2026');
t('April is zaid', seasonFor(new Date(2026, 3, 1)).id, 'zaid-2026');
t('recent seasons walk backwards',
  recentSeasons(new Date(2026, 10, 28), 4).map((s) => s.id),
  ['rabi-2026', 'kharif-2026', 'zaid-2026', 'rabi-2025']);
t('season ids round-trip', parseSeason('kharif-2027')?.label, 'Kharif 2027');
t('bad season id is rejected', parseSeason('monsoon-2027'), null);

// --- regional compare ---

const rp = [
  { status: 'active', area_ha: 1, declared_crop: 'Cotton', lgd: { state: 'Maharashtra', district: 'Beed', taluka: 'Ashti', village: 'Bhojgaon' },
    summary: { monitored: true, health: 'healthy', risk_windows_open: 2, stage: 'flowering', das: 90, last_clear_observation: '2026-11-01' } },
  { status: 'active', area_ha: 0.2, declared_crop: 'cotton', lgd: { state: 'MAHARASHTRA', district: 'Beed', village: 'Dhaswadi' },
    summary: { monitored: true, health: null, village_context: true, risk_windows_open: 0, stage: 'squaring', das: 60 } },
  { status: 'active', area_ha: 0.8, declared_crop: 'Chilli', lgd: { state: 'Andhra Pradesh', district: 'Bapatla', village: 'Upputur' },
    summary: { monitored: true, health: 'severe', risk_windows_open: 0, stage: 'fill', das: 167 } },
  { status: 'retired', area_ha: 5, declared_crop: 'Cotton', lgd: { state: 'Maharashtra', district: 'Beed' }, summary: null },
];
const rf = [
  { index_score: 80, has_assessment: true, location: { state: { name: 'Maharashtra' }, district: { name: 'Beed' } },
    farms: [{ primary_crop: 'Cotton', area_ha: 3, index_score: 80 }] },
  { index_score: 30, has_assessment: true, location: { state: { name: 'Maharashtra' }, district: { name: 'Beed' } },
    farms: [{ primary_crop: 'Soybean', area_ha: 1, index_score: 30 }] },
];
const rc = aggregateRegions({ parcels: rp, farmers: rf, today: '2026-11-28' });
t('regions: states at the top level', rc.regions.map((r) => r.name), ['Maharashtra', 'Andhra Pradesh']);
t('regions: state names merge across case', rc.regions[0].farm?.farms, 2);
t('regions: retired farms are left out', rc.total.farm?.farms, 3);
t('regions: village-context farms get no health score', rc.regions[0].farm?.scored, 1);
t('regions: stale imagery counted after 15 days', rc.regions[0].farm?.stale, 1);
t('regions: stages ordered by days after sowing', rc.stage_order, ['squaring', 'flowering', 'fill']);
t('regions: credit KBS is area-weighted', rc.regions[0].credit?.avg_index, 67.5);
const rd = aggregateRegions({ parcels: rp, farmers: rf, state: 'Maharashtra', district: 'Beed', today: '2026-11-28' });
t('regions: a district scope lists villages', rd.level === 'village' && rd.regions.map((r) => r.name).sort(), ['Bhojgaon', 'Dhaswadi', 'Unknown']);
t('regions: village carries its taluka', rd.regions.find((r) => r.name === 'Bhojgaon')?.parent, 'Ashti');
const rcrop = aggregateRegions({ parcels: rp, farmers: rf, crop: 'cotton', today: '2026-11-28' });
t('regions: crop filter keeps like with like', [rcrop.total.farm?.farms, rcrop.total.credit?.farmers, rcrop.total.credit?.avg_index], [2, 1, 80]);
t('regions: no credit block without credit access', aggregateRegions({ parcels: rp, farmers: null, today: '2026-11-28' }).total.credit, null);

// --- organisations: who sees which record ---

const admin = { id: 'a1', email: 'admin@x.in', role: 'super_admin' };
const legacyAdmin = { id: 'a2', email: 'old@x.in', role: 'user' };
const head = { id: 'h1', email: 'head@bank.in', role: 'bank', org_id: 'org1', org_role: 'head' as const };
const execA = { id: 'e1', email: 'a@bank.in', role: 'bank', org_id: 'org1', org_role: 'member' as const };
const solo = { id: 's1', email: 'solo@x.in', role: 'agribusiness' };
t('scope: super admin sees all', [scopeOf(admin), scopeOf(legacyAdmin)], ['all', 'all']);
t('scope: head sees the organisation', ownerFilter(head), { org_id: 'org1' });
t('scope: executive sees own records only', ownerFilter(execA), { $or: [{ created_by: 'a@bank.in' }, { user_id: 'e1' }] });
t('scope: a head without an organisation is just own', scopeOf({ ...head, org_id: null }), 'own');
t('scope: super admin filter is empty', ownerFilter(admin), {});
t('scope: job filter uses requested_by', jobOwnerFilter(solo), { $or: [{ requested_by: 'solo@x.in' }, { requested_by_user_id: 's1' }] });
t('scope: new records carry the organisation', ownerFields(execA), { created_by: 'a@bank.in', user_id: 'e1', org_id: 'org1' });
t('scope: no organisation, no org_id field', 'org_id' in ownerFields(solo), false);
t('scope: head sees an executive record', canSeeRecord(head, { created_by: 'a@bank.in', org_id: 'org1' }), true);
t('scope: executive cannot see a colleague', canSeeRecord(execA, { created_by: 'b@bank.in', org_id: 'org1' }), false);
t('scope: head cannot see another organisation', canSeeRecord(head, { created_by: 'x@agri.in', org_id: 'org2' }), false);
t('scope: farm headers for a head', farmScopeHeaders(head), { 'X-Actor': 'head@bank.in', 'X-Actor-Org': 'org1', 'X-Scope-Org': 'org1' });
t('scope: farm headers for an executive', farmScopeHeaders(execA)['X-Scope-User'], 'a@bank.in');
t('scope: super admin sends no restriction', ['X-Scope-Org', 'X-Scope-User'].some((k) => k in farmScopeHeaders(admin)), false);
t('pending sign-up opens nothing but the waiting page',
  [canAccessPath('pending', '/'), canAccessPath('pending', '/api/farms'), canAccessPath('pending', '/pending'), canAccessPath('pending', '/api/location/states')],
  [false, false, true, false]);
t('pending lands on the waiting page', homeFor('pending'), '/pending');
t('only super admin opens administration', [canAccessPath('super_admin', '/admin'), canAccessPath('bank', '/admin'), canAccessPath('bank', '/api/admin/users')], [true, false, false]);

console.log(failures === 0 ? '\nall checks pass' : `\n${failures} FAILED`);
process.exit(failures === 0 ? 0 : 1);
