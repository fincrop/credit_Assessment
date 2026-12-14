# P8 validation: test farms, kharif 2026 (10 Dec 2026)

**What this is.** The pre-pilot check from the build plan (`docs/deep-research-report-reviewed.md` §7 and §11.4, P8), run on the owner's 18 test parcels (`backend/Testing_farms`) from the imagery cache. No Earth Engine calls and nothing written to the database.

**What it is not.** It is not the rabi validation report. That report needs the §7 rabi sample: at least 15 cumin, 15 wheat and 10 gram parcels across 3 talukas, with farmer-declared dates and photos. None of those parcels is registered yet. The two rabi test parcels (Vijapur potato and Salvapur maize) are too few to report. The same script produces the rabi report once those parcels are registered and monitored.

**Reference data.** Sowing dates are what was typed into the old app; several are wrong by weeks (the canopy check already corrects them). Results are therefore given for "all records" and for "records the canopy agrees with" (canopy fit within 14 days of the record). Yield has no field records at all; `evaluation/reference/district_yields.csv` has no rows, so the only yardstick is each crop pack's national order of magnitude (`yield_prior.default_t_ha`).

**Rerun:**

```
cd backend
python Testing_farms/diagnose_testing_farms.py --as-of 2026-12-01
python classification_monitoring/crop_monitoring/scripts/sowing_yield_check.py Testing_farms/out/docs --out report.json
```

## 1. Radar sowing cue (S9)

| Crop (place) | Fields | Records the canopy agrees with | Radar looks per field | Revisit | Lag error, first-look dating | Lag error, mid-gap dating |
|---|---|---|---|---|---|---|
| Groundnut (Rajula, Amreli) | 4 | 4 | 15 | 12 d | +9.5 d (5 to 13) | **+3.5 d (−1 to 7)** |
| Cotton (Telangana) | 4 | 2 | 12–15 | 12 d | +9 d (−32 to 50) | +3 d (−38 to 44) |
| Maize (Telangana) | 4 | 4 | 2–16 | 12 d | +3 d (−14 to 74) | −6 d (−23 to 68) |
| Rice (Fatehgarh Sahib) | 4 | 1 | 30–32 | 7 d | not applicable (transplanted) | — |

Lag error is radar emergence minus the recorded date, minus the lag the engine assumes. The figures are the median, with the range in brackets.

- **Revisit is 12 days per field, not 6.** Nearly every test grid sits under one Sentinel-1 track. Two tracks overlap only in a few grids, and Punjab gets a 7-day revisit.
- **The radar cue arrived about 10 days late on the groundnut fields, whose records are reliable.** The engine dated emergence at the first canopy look. On average that look comes half a revisit gap after the real change.
- **Change made, for located runs only:** the cue is now dated at the middle of the gap before the first canopy look. Its spread is now √(9² + gap²/12) days, so a 6-day gap gives 9.2 days and a 24-day gap gives 11.4.
  - On groundnut the bias drops to +3.5 days.
  - The satellite-only sowing error drops from 5.5 to 3.5 days, and all 4 records fall inside P10–P90.
  - Maize moves to −6 days, but that rests on 3 fields, one of them 68 days off. Cotton records are too unreliable to judge.
- **The crop lags (`RADAR_LAG`, `radar_lag`) are unchanged.** The bias came from when the looks fall, not from the crops.
- **The no-location legacy path is unchanged.** The Marathwada golden file still matches.

## 2. Satellite-only sowing estimate

This is the estimate the engine would print with no farm record. It is now stored for every field as `sowing_evidence.satellite_only`.

| Crop | Median absolute error | Inside P10–P90 | Status |
|---|---|---|---|
| Groundnut | 3.5 d | 4 of 4 | 4 estimated |
| Cotton | 22.5 d | 1 of 4 | 3 estimated, 1 window too wide |
| Maize | 14 d | 0 of 3 | 2 estimated, 1 too wide, 1 no cue |
| Rice | 33.5 d | 0 of 4 | transplanting date ≠ canopy start |

The §7 gate is P10–P90 coverage of at least 80%. Only groundnut meets it on this sample, and only 4 fields. Telangana cotton and maize miss it, but their records disagree with the canopy by up to 22 days, so the gate can't be judged until WP9 brings photo-checked dates.

## 3. Radiation-use yield (S7)

| Crop | Product | Radiation-use median (range), t/ha | Water scalar | National order of magnitude, t/ha | Ratio |
|---|---|---|---|---|---|
| Cotton | lint | 1.18 (0.92–1.45) | 0.85 | 0.45 | 2.6× |
| Groundnut | pods | 2.61 (2.47–2.74) | 0.90 | 1.4 | 1.9× |
| Maize | not labelled in pack | 8.06 (4.28–8.89) | 0.90 | 3.1 | 2.6× |
| Rice | not labelled in pack | 5.53 (4.84–5.80) | 0.95 | 2.8 | 2.0× |

- With the packs' template RUE and harvest index, the Monteith line gives the attainable yield for the season's light and water. It does not give the expected harvest. The 2026 monsoon was good, so the CASA water scalar (W = 0.5 + 0.5 × actual ET / crop water demand) barely cut it.
- **Decision taken by default (owner to confirm):** the line is published as *attainable yield* (`kind: attainable`, signal `yield_attainable_radiation_use`, category `potential`). It is not averaged into the published yield (`combine` returns nothing for an attainable line). The design's "published median of both lines" waits for Stage 2 calibration on at least 30 farm yields per crop and zone, when the RUE line gets a calibrated scale.
- RUE and the harvest index stay as they were in the packs. Both sit inside the published ranges: cotton RUE 1.6 against 1.18–1.71 g/MJ intercepted PAR, and groundnut RUE 1.5 against 1.28–2.0 with a harvest index of 0.40 against 0.36–0.41. The gap to the national average is the yield gap: management, pests, stand. It is not a parameter error that could be fixed without data.

## 4. Kharif heat rules (S5)

- Across the 2026 test-farm season, the new rules opened one window: Rajula groundnut, 8–14 Oct, `GNT-HEAT`, high, at pod fill.
- Telangana cotton had 15–30 days at 36 °C or above. None fell between squaring and boll development, so no `CTN-HEAT` fired.
- The rules stay `draft` until an agronomist reviews them.

## 5. Boundary check (S18), first look on real fields

| Status | Fields |
|---|---|
| extends_beyond | 8 |
| consistent | 4 |
| mixed_sowing | 3 (all Rajula groundnut) |
| foreign_area | 1 |
| too_early | 1 (rabi maize) |

- **"Extends beyond" is too frequent to be credible.** On 10 m pixels, a neighbouring field of the same crop sown within days looks exactly like the field continuing.
- With two agreeing runs, these 8 fields would all go to the review queue.
- **Recorded as deferred fix D-6**, to be fixed in the final pass with the other deferred fixes. The proposed fix:
  - Report an extension only when the drawn area falls short of the recorded area, or when the outside match is clearly closer than the typical match between neighbouring fields.
  - Otherwise, show "same crop on adjoining land" as information, not as a finding.
- The three "mixed sowing" groundnut fields should be checked against the imagery and the farmers. Re-sowing after a dry spell is plausible in Saurashtra.

### 5.1 Re-run after D-6 (10 Dec 2026, `boundary_v2`)

| Status | Before | After |
|---|---|---|
| extends_beyond | 8 | 2 (cotton: Ankireddypally `pcl_1398c0…`, Motakondur `pcl_e5aae8…`) |
| consistent | 4 | 8 |
| mixed_sowing | 3 | 3 (Rajula groundnut `pcl_43e60c…`, `pcl_28d5b4…`, `pcl_353b23…`) |
| foreign_area | 1 | 3 |
| too_early | 1 | 1 |

- An outside patch now counts as "the same field continues" only when it is at least 15% of the field, greens up within the field's own spread (at least 3 days), and correlates with the field at least as well as the field's own lower quartile. Otherwise it is drawn as "same crop, adjoining land", for information only.
- Six of the eight extensions were neighbours. Two of them (Potato, one Maize) now show `foreign_area`: they already had more than 15% other crop or not crop inside the line. The status order (displaced, then extends_beyond, then foreign_area) had hidden it.
- The two cotton extensions and the three mixed-sowing groundnut fields go to the owner for an imagery and farmer check.
- The area-shortfall test proposed in D-6 is not used, because the test fields carry no recorded area to compare with.

## Not verified

- **All results rest on 4 fields per crop.** None is a validation in the §7 sense: there are no spatial folds and no blind photo-checked labels.
- **No yield was checked against a field record.** The national average is a scale check only.
- **No rabi sample yet.**
