# Frontend (operator console)

Next.js App Router. Each component is a **route group**: a folder in parentheses, which does not change the URL. Its private code lives in `_components/` and `_lib/` (underscore folders are never routes).

```
app/
  page.tsx  layout.tsx  login/          dashboard home: the four components
  components/  lib/  store/  hooks/  types/  data/      shared across components

  (agristack)/                    1. AgriStack Connect
    agristack/  agristack/connect/   /agristack, /agristack/connect
    webhook/                         /webhook/on-seek, /webhook/farmers/on-seek, /webhook/kdss/on-seek
    _components/  _lib/              login form, API sandbox, Lambda proxy, ingest

  (credit-assessment)/            2. Credit Assessment (AgriStack first, farmer intake as fallback)
    dashboard/  report/  farmer/     /dashboard, /report/[farmer_id], /farmer, /farmer/farms
    _components/  _lib/              risk view, report client, charts, formatting

  (classification-monitoring)/    3. Classification & Monitoring
    classification/  monitoring/  clusters/

  (farm-monitoring)/              4. Farm Monitoring
    farm-monitoring/                 /farm-monitoring: Field Registry + GeoTIFF archive
    _lib/

  api/
    (agristack)/  (credit-assessment)/  (classification-monitoring)/  (farm-monitoring)/  (common)/
```

The browser calls only `/api/*`. Those server routes call the FastAPI gateway (`PIPELINE_API_URL`) and add the service key (`PIPELINE_API_SERVICE_KEY`) and the tenant (`FI_TENANT`, default `default`). Supabase keys are never used here.

```bash
npm run dev        # http://localhost:3000
npm run verify     # smoke + report contract + tsc
npm run build      # next build + required-route check
```
