/** Shared colours and types of the boundary map (no Leaflet import, safe for server rendering). */

type Geom = { type?: string; coordinates?: unknown } | null | undefined;

export interface GroupFeature {
  type: 'Feature';
  properties: { group: string };
  geometry: Geom;
}

/** Okabe-Ito categories (colour-blind safe); each also has a text label in the legend. */
export const GROUP_STYLE: Record<string, { color: string; label: string }> = {
  main: { color: '#009E73', label: 'Main crop' },
  second_sowing: { color: '#0072B2', label: 'Second sowing' },
  other_crop: { color: '#E69F00', label: 'Other crop / neighbour' },
  non_crop: { color: '#999999', label: 'Not crop (bund, trees, fallow)' },
  adjoining_same_crop: { color: '#56B4E9', label: 'Same crop, adjoining land (a neighbour; information only)' },
};
export const LINE_DRAWN = '#FFFFFF';
export const LINE_SUGGESTED = '#D55E00';
