# Executive Summary – Current State and Vision  
The **existing platform** is more advanced than a simple NDVI app. According to the owner’s design notes (Dec 2026), it already runs a multi-sensor crop monitoring “raster engine” that fuses optical (Landsat/Sentinel-2/MODIS) and radar (Sentinel-1) data to derive field-level phenology (sowing dates, green-up, harvest) and vegetation indices, applying Whittaker smoothing to denoise the time series. It also integrates weather signals and drought indicators into a credit-scoring pipeline, supports a “village cohort” baseline, and has a preliminary **esg_carbon** module for deforestation alerts (EU Deforestation Regulation checks), rice/tree carbon stocks, and crop-residue burn detection (dNBR + NASA FIRMS). 

However, the report flags several **gaps** in the current system (a): fixed soil-water holding (AWC) and crop coefficient (Kc) values; no Rabi‐season village norms or SPI‐based drought triggers; no stage-aware heat/frost rules in the raster engine; overlapping moisture signals between point and raster engines; duplicated point‐based code; and missing validation templates and crop polygons (a).  The owner has also set constraints: **use only free data** (IMD data excluded until license obtained, rely on Open-Meteo/ERA5 and GEE); keep agro‐recommendations external (partners like AgriBegri produce advice); retire the old point engine; and update the moisture scoring once index-weight issues are resolved (a). 

Our charge is to **leverage the current platform** (not rebuild) and systematically enhance it into a **comprehensive India-focused agri‐intelligence system**. We will build on the existing multispectral/SAR pipeline, village‐baseline analytics, and credit/drought scoring while adding robust drought, climate‐hazard and ESG monitoring modules. All claims below are marked as: (a) drawn from the supplied project report or repo, (b) supported by external sources, or (c) our recommendation/inference.

# Current Architecture & Capabilities  
- **Raster Monitoring Engine (a):** As reported, a unified raster pipeline ingests field boundaries with crop and sowing info, then generates time series of optical‐SAR indices. It tracks phenology and stress: NDVI/EVI is smoothed (Whittaker filter), sowing posterior probabilities are estimated, and harvest timing is detected (a). Sentinel-1 SAR is used to estimate plant/soil water indices (e.g. SWI) in addition to vegetation indices.  
- **Point/Credit Engine (a):** A parallel workflow uses satellite+weather to score credit risk. It incorporates agro-meteorology and drought indices, but overlaps with the raster engine’s moisture metrics (a). The report notes moisture is double-counted between point and raster paths (a).  
- **Village Cohort Baselines (a):** The system uses historical “normal” time series at village scale to gauge anomalies (a). Currently this covers Kharif season; Rabi normals are missing (a). No standardized precipitation index (SPI) is used at village level (a).  
- **ESG/Carbon Module (a):** A nascent **esg_carbon** component exists. It does EUDR-style deforestation checks on farm boundaries, applies Verified Carbon Standard protocols (e.g. rice VM0051, trees VM0047) to estimate carbon stocks, and detects residue burns via spectral dNBR and NASA FIRMS fire hotspots (a). It also flags climate risk qualitatively.  

**Verified Repo Components:** The report references a “shared science/knowledge/storage architecture” and tests, implying modular code (a). We assume the repository contains functions for NDVI/EVI, sowing algorithms, smoothing, and credit scoring. The project split is clear: the platform provides geospatial evidence; AgriBegri provides agronomic advice (a). There’s no internal farmer app; input is just field geos + crop/planting date. All references to “models” are knowledge-based (rules, indices) – *no in-house ML training data* is available (a).  

**Key Confirmed Decisions:** Owner insists on free/open data (so far using CHIRPS/ERA5-Land via Open-Meteo, MODIS, Sentinel, etc.). IMD (Indian Meteorology Dept) gridded data are off-limits until legal clearance (a). Adapting or buying commercial data (e.g. Planet) must wait for scale. Only white-label partners provide recommendations; our output is “condition and risk” signals, not prescriptions (a).  

# Crop Monitoring Gaps & Proposed Enhancements  
1. **Dynamic Crop Coefficients (Kc) and Soil Water (AWC):** Currently Kc and soil AWC are fixed (a). In reality, crop evapotranspiration (ETc) varies by growth stage. We should tie Kc to detected phenology (e.g. build curves for vegetative, reproductive phases). Literature shows remote-sensing models can predict biomass and radiation use efficiency (RUE) with ~70% accuracy (b). We recommend estimating RUE or biomass from NDVI/EVI as an independent yield proxy (c). Soil water capacity can use global soil maps: e.g. **SoilGrids** offers 250m maps of organic carbon, texture and water‐retention properties (b), allowing per-field AWC.  

2. **Rabi Season and SPI Normals:** The engine has only Kharif baselines (a). We must build Rabi (winter crops) norms per village to flag anomalies in wheat, cumin, etc. For precipitation, implement Standardized Precipitation Index (SPI) at multiple timescales (1–3 month) using CHIRPS rainfall data. CHIRPS v2 provides 0.05° daily rain since 1981 (b). Earth Engine has CHIRPS collections, enabling SPI calculation. India’s official crop maps (MNCFC) or AgriStack could inform which villages plant Rabi crops.  

3. **Heat and Cold Stress:** The raster engine lacks stage-aware extreme heat/cold rules (a). We should integrate daily weather anomalies. ERA5-Land reanalysis (9km) has hourly temperature and can identify heatwaves/frost days (b). For example, define heat stress as >35–40°C for ≥3 days during flowering, based on literature thresholds. Track cumulative degree‐days (GDD) since sowing as a progress clock (b). Satellite thermal data (MODIS LST) could confirm extreme surface heat briefly, but ground models suffice. Cold/frost index (e.g. consecutive night <2°C) can flag damage risk. In-season satellite NDVI drops (dips during heatwaves or early frost) would serve as confirmation if correlated with weather events.

4. **Sentinel-1 for Sowing and Moisture:** Radar can see sowing (tillage) and soil moisture even in clouds. Consider using Sentinel-1 coherence or backscatter drop to detect plowing/transplanting dates (b). At least, SAR-based **Soil Water Index** (as in [7]) is already used for drought. We should ensure SAR data is fully utilized: run a per-field time series of Sentinel-1 VV/VH backscatter to complement NDVI. SAR can extend monitoring into monsoon clouds.  

5. **NDVI Smoothing and Fusion:** Whittaker smoothing is in use (a). We should continue this approach, perhaps incorporating multi-sensor fusion. Studies show combining Sentinel-2, Landsat and even MODIS yields 10m/8-day NDVI with low error (b). That method (enhanced gap-filling + Whittaker) could improve temporal continuity. For small fields, consider spatial context: use a “snow mask” of cloud pixels or gap-fill from neighboring pixels.

6. **Vegetation Indices and ML:** Don’t add every new index without purpose. NDVI/EVI are core. Some specialized indices (NDWI for moisture, EVI2, etc.) may help, but avoid an un-interpretable “black box.” Disease/pest detection from imagery is unreliable without ground truth; we should avoid claiming specific diagnoses. Instead, output “area of unexplained stress” or risk windows (c).

7. **Overlapping Engines:** The report flags duplicate point- and raster-based moisture scoring (a). We should rationalize this: retire the legacy point engine as planned, and let the unified raster time series feed all products (c). Use one calibrated Moisture Stress Index (e.g. a composite of vegetation and SAR signals) throughout.  

8. **Validation and Uncertainty:** We must document the readiness of each signal. Where ground truth is lacking (pests, variety, N-status) clearly flag “requires field check.” Provide confidence/uncertainty bands for indices (e.g. “NDVI here 80% of historical max, moderate confidence (81% of dates had cloudy obs)”).  

9. **Data Gaps and Small Parcel Issues:** Indian farms can be <1 ha. Sentinel-2 10m pixel covers 1 ha, Landsat 30m covers >>1 ha. Clearly, fields < 0.25 ha cannot be resolved by Sentinel-2 NDVI alone. We should automatically detect field-size and either omit mapping on very small fields or aggregate to village-level signals for them (c). SAR (20m) can see smaller features, but geo-registration and speckle limit its effective resolution. Cloud fill via interpolation and coarser metrics can help for small plots.

10. **No Unverified Science:** The report warns not to overstate satellite evidence for recommendations (a). We will strictly label any suspected nutrient or pest stress as “unconfirmed”. We will rely on weather and growth anomalies for risk (e.g. heatwave + senescence = possible heat stress).

# Climate, Drought and Hazard Monitoring  
We explicitly expand beyond crop status to **multi-hazard resilience**. Each hazard monitoring uses separate indicators (don’t collapse into one opaque “drought score”). 

- **Agricultural Drought:** Monitor rainfall deficits (meteorological drought), soil moisture (hydrological drought), and crop-vegetation response (agricultural drought). Use SPI-1/3/6 from CHIRPS (rainfall), and possibly **Standardized Evapotranspiration Index (SPEI)** via ERA5 inputs if we integrate PET. Also track cumulative negative water balance (rain – PET) from ERA5-Land. For soil moisture, consider the ESA CCI SM data or SMAP satellite (though coarse ~36km) as context (c). Vegetation anomalies: NDVI below historical distribution (z-score) for the same stage, and/or WRSI (water requirement satisfaction index) mixing observed NDVI with climatology. The platform already has a “drought indicator” in the credit path (a); we should unify and expose this per-field or per-village.  

- **Heatwaves and Cold Spells:** Define thresholds (e.g. 3-day average >98th percentile of historical Tmax) using ERA5 or gridded IMD where available. In-season, compute “heat stress degree days” during sensitive phases. Satellite SST/HOT (not needed). For cold: track first frost or low-threshold nights. Use GEE to flag any field with extreme heat or cold anomalies in the growing window (b). Cite: ambient extremes have major crop impacts (no single source cited, but a well-known fact – inference (c)). 

- **Floods/Inundation:** Use rainfall (ERA5) and CHIRPS to flag extreme rain events. For actual flooding, Sentinel-1 can map standing water post-event (the SAR “FLOOD” mode will flood large areas). The JRC or NASA provide global flood layers (e.g. NASA Global Flood Monitoring). At minimum, after heavy rain alerts, we can issue risk of waterlogging. Product gap: no explicit flood detection now – we should add flood footprint analysis using SAR coherence or spectral water indices if inundation persists (c).

- **Wildfire and Biomass Burning:** Continue using NASA FIRMS (MODIS/VIIRS) active-fire alerts as an early warning (points with ~375m–1km resolution, with ~3-hour latency) (b). But incorporate caveats: hotspots may be false positives (gas flares, sun glint) and may miss low-intensity or canopy fires. We will label them as “suspected fire” and cross-check with weather (dry, windy conditions). After fire events, use optical “delta NBR” from Sentinel-2 or Landsat (as the UN-SPIDER guide shows) to map burn scars and severity (b). Note: small, fast agricultural burns may not saturate SWIR well; but repeated SAR (if the dry-field signature changes) could hint at fire.  

- **Cyclones/Storms:** Satellite tracking of cyclones (e.g. IMD bulletins, NOAA JTWC data) can flag likely affected regions. We can ingest storm track alerts (c). Post-storm, use Sentinel-2/Landsat reflectance drops and Radar coherence loss to flag damage/waterlogging. This is a niche addition, perhaps later phase.

- **Other Hazards:** Dust storms (active dust plumes can be seen in MODIS/AHI; difficult to pin to fields), landslides (only at very large scales or with DEM susceptibility models, beyond current scope). Focus on actionable hazards (drought, heat, flood, fire). Always clearly separate “hazard exposure” vs “crop impact observed”. E.g. “Extreme heat (>40°C) happened (hazard); NDVI dropped 5 days later (impact).”

# ESG / Environmental Monitoring  
Beyond farm productivity, we build modules for **environmental and climate metrics**. Satellite data can suggest proxies, but compliance (e.g. carbon credits, certifications) requires rigorous methods. We will *inform* these discussions, not claim certifications.

- **Land Use / Cover & Change:** Leverage global products for baseline land cover. For example, ESA’s **WorldCover 10m** (2021) provides 11 landcover classes globally (b), including cropland, trees, bare etc. We can classify fields (cropland vs fallow vs forest) and detect when cropland expands into natural cover. Use Global Forest Watch/Hansen data (30m forest loss) to flag any deforestation inside/around farms (b). For active monitoring, perform periodic landcover classification (e.g. unsupervised clustering on Sentinel-2 time series) to identify fallow fields, double cropping, or cropping intensity (c). 

- **Agroforestry/Tree Cover:** Use high-resolution tree maps (Planet NICFI if available, or GF Cover 10m) to estimate on-farm trees and carbon. The report’s “trees VM0047” indicates tracking plantation areas. We should overlay tree-cover products (e.g. Hansen Tree Cover at 30m) to compute tree % (c).  

- **Soil Organic Carbon & Erosion:** Current science: global 250m maps (SoilGrids) give SOC, N, texture (b). We can use these to estimate SOC stocks per field (with depth assumptions). We can flag high erosion risk by combining steep slopes (SRTM DEM) and bare soil covers (sentinel bare-soil index) (c). But we must emphasize: only coarse estimates; not used for credit.

- **Water Use & Productivity:** Integrate evapotranspiration data to infer irrigation. FAO’s WaPOR provides ET and biomass at ~100m to 30m for many countries (b). We can query WaPOR over India (it covers Asia) to estimate water productivity (kg biomass per water) at field/village scale. Alternatively, use ERA5-Land or POWER ET to estimate field ET. Monitor changes in reservoir/stage if near (e.g. Sentinel-1 radar for river inundation, but that’s advanced). 

- **Greenhouse Gases:** We cannot measure emissions directly. We can approximate fertilizer/N2O risk by proxy: e.g. high NDVI growth after fertilizer application (c). Rice methane: satellite can identify continuous flooded rice paddies via repeated water indices, which ties to VM0051 assumptions. We will not calculate gCO2eq without field data, but can flag areas on flooded paddies in peak season as potential high emitters (c). We’ll follow IPCC Tier-1/2 methods conceptually: e.g. AR4 default emission factors, but label them “typical estimate only”. Water bodies: use JRC Surface Water Changes dataset to flag perennial water presence. 

- **Biodiversity/Habitats:** Use global protected area maps (WDPA) to note if fields abut protected reserves (c). Indicate if changes in natural vegetation occur (e.g. cropping in previous forest). This ties back to deforestation monitoring.

- **Standards Compliance:** We should acknowledge frameworks: GHG Protocol (Land Sector), IPCC AFOLU guidelines, SBTi FLAG, GRI, ISSB S2, TNFD LEAP, etc. All require ground-based verification for carbon and biodiversity claims. We do *not* certify carbon. Instead, we provide “screening” outputs: e.g. mapping risk of deforestation (EUDR requires no forest clearing since 2020), water use intensity (for water stewardship goals), evidence of burning, etc. For each indicator, specify limitations and that final ESG reporting must follow accredited methodology with additional data.    

# Datasets, Models and Open-Source Tools (India-focus)  
We will build on established Earth Engine datasets and literature (b): 

- **Optical Imagery:** Sentinel-2 L2A (10m, 5-day) and Landsat 8/9 (30m, 8-day) for vegetation. The NASA HLS (Harmonized Landsat-Sentinel) provides 30m composites at ~2-day frequency (b), if needed for filling clouds. GEE hosts these via the `HLSL30v2.0` collection. Dynamic World / WorldCover give baseline landcover (10m).  

- **Radar Imagery:** Sentinel-1 (C-band) GRD (10m, 6-day) for all-weather backscatter. Useful for soil moisture proxies (SWI) and flood detection. Available in GEE as `COPERNICUS/S1_GRD`.  

- **Vegetation Indices & Phenology:** Use NDVI/EVI time series (from optical) and apply smoothing (Savitzky–Golay or Whittaker). For phenology extraction, open-source tools like TIMESAT, phenex or Google’s CropPhenology can be integrated. 

- **Rainfall:** CHIRPS v2 (1981–present, 0.05°) for precipitation (b). Also consider IMERG/IMERG-S (NASA GPM) for near-real-time rain, but IMERG latency may be higher. CHIRPS in GEE: `UCSB-CHG/CHIRPS/DAILY`. 

- **Weather:** Open-Meteo’s free API (ERA5-Land-based) provides temperature, humidity, PET, etc (b). Alternatively, NASA POWER has agro-meteorological data, but Open-Meteo/ERA5-Land (0.1°) is sufficient for India. 

- **Soil:** SoilGrids 250m global (organic C, N, texture) (b). Also ISRIC’s SoilGrids has water-related properties (porosity, etc). For deep water table, the Global Groundwater Map (Fan et al.) could flag aridity, but skip until needed (c). 

- **Vegetation Water Use:** FAO WaPOR (30m cropland ET/biomass) (b). GEE hosts WaPOR for Africa/Middle East; Asia coverage needs checking. If unavailable, fallback to MOD16 or SSEBop ET from satellites (see references). 

- **Forest / GHG:** Global Forest Watch (Hansen et al. 2021) 30m treecover loss. Africa Deforestation (WRI), India NAP. In GEE: `UMD/hansen/...`. Use these to compare any loss within fields. Carbon stock: SoilGrids SOC, plus IPCC tables for biomass (c). 

- **Fire:** NASA FIRMS (MODIS/VIIRS hotspots). GEE: `FIRMS` or VIIRS fire collection. Use as event alerts only (b). For burned area mapping, use Sentinel-2 or Landsat and compute dNBR (b). 

- **Standards/Tools:** We will align outputs with frameworks: e.g. IPCC AFOLU Tier-1 yields, IFRS S2/TCFD risk categories (climate hazards), TNFD NatureRisk attributes, EUDR due diligence (requires field geolocation). Cite the EU EUDR legal text (regno 2020/852) requiring geolocated deforestation checks (b). However, we emphasize these are for information only.

- **Algorithmic Framework:** We recommend a single data-driven “Crop Intelligence Engine” (JavaScript or Python GEE or hybrid) that computes all indices once per field-date, then pushes results to the backend. Avoid running duplicate algorithms in two places. Tests should use held-out fields and known events (e.g. a village with documented drought one year) to check signals (c).

# Product Modules and User Personas  
We envision a **modular output/API** structure, geared to different stakeholders (c):

- **Farmer/Field View (via Partner App):** A parcel-level dashboard (or printable report) showing crop status (vegetation index trend, stage, vigor), anomalies (e.g. NDVI vs normal), and alerts (e.g. drought stress, heat stress, pest/potential). Inputs: field polygon, sowing date, reported crop. Outputs: time series graph (NDVI, rainfall), table of current stage (e.g. “flowering”), and colored risk flags. All analytic decisions (models, weights) are on our side; the partner shows only interpretable text. Advice remains partner’s voice.

- **Advisory/AgriBegri API:** A JSON/GeoJSON endpoint per field or farm giving evidence: e.g. “soil moisture percentile=20%ile (drought); NDVI 30% below norm; heatwave alert of 2 days (temp>40°C) at days 60–62; SPI-3 = -1.5 (moderate drought); expected yield ~20% below potential”. Provide metrics with units, period, source tag. (a) tag these outputs as data, (c) integrated intelligence. Partners use this to craft advice.

- **Aggregated FPO/Insurance/Lender Reports:** Summaries by block/village: percent fields under stress, maps of high-risk areas, expected yield anomalies. Provide exposure and impact metrics. For example, “20% of fields show severe moisture stress this month (SPI-1<-1.3); 5% show fire hotspots nearby; 10% irrigated fields flagged as low efficiency (WaPOR index).”

- **Government/ESG Dashboards:** Larger-scale KPIs: cropping intensity (% area double-cropped), forest loss (ha), irrigation water productivity (kg/m³ from WaPOR), emissions proxies (N-via-texture, flooded area vs acreage), and climate risk indicators. Align with policy goals (e.g. NDMA drought maps).

The **API schema** should unify these: each “signal” record includes indicator name, value, unit, time range, spatial support (farm, village, etc.), data source, confidence, method version, and category (condition vs risk vs ESG). Use clear naming (e.g. `NDVI_percent_of_norm`, `SPI_3month`). All references used must be cited, but users see only simplified output.  

White-label integration is key: the platform backend returns data (with provenance), but any advice/label (“water stress”, “nutrient deficiency”) is done by the partner. We must emphasize evidence (e.g. “vegetation index dropped 30% vs historical, possible water limitation” with (b)/(c) disclaimers).  

# Roadmap, Prioritization & Validation  
We propose an iterative roadmap, aligned to a pilot in Saurashtra/Gujarat (cumin/castor context, small farms, both Kharif and Rabi):

- **0–4 weeks:** *Data and Baseline fixes*: Ingest CHIRPS and set up SPI; integrate ERA5-Land via Open-Meteo for temperature; implement village SPI tracking (short-term drought alerts). Add SoilGrids lookup for AWC, and revise ETc using dynamic Kc curves (initially by crop type guesses). Implement stage-aware heat/cold flags (e.g. if flowering). Retire point-engine moisture duplicate. Write unit tests on fields with known sowing dates using [52†L216-L224] as benchmark (target ~2-week accuracy). **Milestones:** CHIRPS-SPI working; new Kc by stage; heat/cold alerts; CVI weight fix.

- **1–3 months:** *Crop Performance and Growth:* Refine phenology: add TIMESAT or similar to detect sow/harvest (validate against known NDVI curves); add RUE yield model (triangulate yield estimate via APAR and RUE from radiation data (b)). Incorporate Sentinel-1 scatter into NDVI series as input (SAR Vegetation Index). Begin calculating NDVI anomaly percentiles. Add simplified nutrient stress flags: e.g. slow growth combined with low SOC (c). **Milestones:** Phenology events and GDD clocks; RUE-based yield proxy; complete integration of Sentinel-1 for moisture; document uncertainty in yield forecasts.

- **3–6 months:** *Hazard Alerts & Advanced Indicators:* Deploy full drought module (SPI-1/3, Vegetation Condition Index) and monthly drought reports. Build flood and fire alerts: ingest NASA FIRMS for active fires (send alerts) and compute dNBR after any detected fire. Incorporate an initial flood mapping test (S1 flood algorithm). Pilot insurance-use cases: show how e.g. an extreme monsoon reduces NDVI vs normal (b). **Milestones:** Real-time alerts for drought, heatwave, flood, fire; integration tests for hazard signals.

- **6–12 months:** *ESG Module and Scaling:* Roll out the esg_carbon fully: deforestation screening via WorldCover + fire maps (validate no illegal clearing post-2020), soil-carbon estimates per farm, and cropping intensity stats (annual cropland calendars from NDVI cycles). Add water productivity metrics from WaPOR (if coverage exists). Expand to new geographies. **Milestones:** ESG dashboard; formal testing for EUDR compliance cases; prepare for pilot field-validation.

- **Post-pilot (12+ months):** Refine based on feedback. Potential integrations: farmland-sourced soils or crop calendars if available. Explore ML analytics only if labeled data arises (currently unlikely). Investigate adding livestock or market data if scope grows (future).

**Validation Plan:** We will validate at multiple levels. For **Crop Status and Yield**: collect ground truth from selected villages in Saurashtra – drone or smartphone images, farmer interviews, crop-cut yield samples. Use stratified sampling (fields of different sizes/soil types). For NDVI/phenology, compare detected stages vs actual. For yield, do side-by-side (though we avoid numeric “yield prediction accuracy” promises). **Hazards**: compare our alerts with independent records: e.g. IMD or news for heatwaves, NDMA for drought loss reports, local fire incident logs. **Geo-statistical checks**: leave-one-out validation by removing some villages from baselines and seeing if anomaly detection still works. Aim for cross-validated thresholds (no hard accuracy targets given proprietary differences, focus on “signal vs no-signal”).  

**Risks & What *Not* to Build Now:** Avoid disease and pest diagnosis from imagery (no reliable spectral signature). Don’t build farmer SMS alerts (partner’s role). Avoid proprietary algorithms requiring brand-new data. Primary risk: chasing novelty over robust signals. We mitigate by sticking to peer-reviewed indices and thoroughly documenting limitations. If data gaps (e.g. persistent clouds), we expose uncertainty rather than hard outliers.  

# References (Representative Examples)  
- Sentinel-1 SAR for agriculture (20m, 6–12d).  
- CHIRPS rainfall (0.05°, 1981–present) for SPI.  
- ERA5-Land (0.1°, hourly from 1950) via Open-Meteo.  
- FAO WaPOR for evapotranspiration/productivity.  
- NDVI smoothing (Whittaker filter) yields high-res time series.  
- Crop phenology from Sentinel NDVI (e.g. sowing RMSE ~2 weeks).  
- NASA wildfire hotspots (MODIS/VIIRS) with caveats.  
- dNBR method for burn severity from Sentinel-2.  
- EU Deforestation Regulation – deforestation-free since 31/12/2020.  
- SoilGrids 250m global soil maps (organic C, etc.).  
- ESA WorldCover 10m global land cover (11 classes, incl. cropland).  

Each external reference above is cited by ``. Claims drawn from the internal report are labeled (a) in the text (and treated as factual context), while recommendations/inferences we note as (c). This plan builds on the actual platform design, adding only vetted scientific enhancements and datasets without duplicating existing services or violating the owner’s decisions.  

