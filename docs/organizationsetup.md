# Organisations and users in Zucarto

**Last updated:** 28 Nov 2026
**Who this is for:** the Zucarto Super Admin (you), and anyone who later maintains the code.
**Where it lives in the app:** sidebar › Administration › **Organisations & users** (`/admin`). Only a Super Admin can open it.

Parts 1–7 explain how to use it. Part 8 is the technical reference for developers.

---

## Contents

1. [The idea in one minute](#1-the-idea-in-one-minute)
2. [What each login sees](#2-what-each-login-sees)
3. [Before you start](#3-before-you-start)
4. [Set up a new client, step by step](#4-set-up-a-new-client-step-by-step)
5. [Everyday changes](#5-everyday-changes)
6. [New sign-ups and older logins](#6-new-sign-ups-and-older-logins)
7. [Things to know, limits and troubleshooting](#7-things-to-know-limits-and-troubleshooting)
8. [Technical reference (for developers)](#8-technical-reference-for-developers)

---

## 1. The idea in one minute

- **Organisation**: one client account, for example "ABC Bank" or "XYZ Agri Inputs". Each client gets one organisation.
- **Login**: one person's sign-in (email and password). A login can belong to one organisation.
- Each login has **two separate settings**:

| Setting | What it decides | Choices |
|---|---|---|
| **Role (products)** | Which products the person can open | Super Admin, Bank / NBFC, Agribusiness, ESG / Carbon, Cluster-level user, Farmer |
| **Sees** (inside an organisation) | How much of the organisation's data they see | **Whole organisation (head)** or **Own records (field executive)** |

**Example:** a bank has a branch manager and three field executives.

- All four have the role **Bank / NBFC**, so they open Credit Assessment, Farm Monitoring and Cluster Analysis.
- The branch manager is the **head** and sees every farmer the three executives onboarded.
- Each executive sees only the farmers they onboarded themselves.

---

## 2. What each login sees

| Login | Sees |
|---|---|
| **Super Admin** (you) | Every client's farmers, assessments, farms and jobs |
| **Organisation head** | Everything anyone in their organisation onboarded |
| **Field executive**, or a login with no organisation | Only what they onboarded themselves |

**What the rule covers.** The same rule applies everywhere the app shows client data:

- Credit Assessment: farmers, plots, assessments and reports
- AgriStack imports (farmers fetched by AgriStack ID)
- Crop-map (classification) jobs and field-monitoring jobs
- Farm Monitoring farms: registration, the farm list, farm pages, imagery downloads and monitoring runs
- Cluster Analysis regional totals, which are built only from the farms the login can see

**How strongly it is enforced**

- **Farm Monitoring:** the backend enforces it, not just the screen. Another organisation's farm returns "not found", even if someone types or shares its direct link.
- **Farm names:** a farm name must be unique across the whole deployment. If another organisation already uses a name, the registration is refused with "already in use", and nothing about the other farm is revealed.
- **Ownership when you edit:** if you, as Super Admin, edit or refresh a client's farmer, the client stays the owner. Your edit does not move the farmer to you.

**Roles and the products they open**

| Role | Products |
|---|---|
| Super Admin | Everything, plus Administration |
| Bank / NBFC | Overview, Credit Assessment, AgriStack import, Farm Monitoring, Cluster Analysis |
| Agribusiness | Overview, AgriStack import, Farm Monitoring, Cluster Analysis |
| ESG / Carbon | Overview, ESG & Carbon DMRV |
| Cluster-level user | Cluster Analysis |
| Farmer | Their own farms (Farm Monitoring) |

---

## 3. Before you start

1. Restart the FastAPI server and the Next.js app once, so both have the organisation features.
2. **Sign out and sign back in.**

> **Important:** every change to a login (role, organisation, head or executive, disabled) takes effect at that person's **next sign-in**. If someone says "I still can't see it", ask them to sign out and in again.

---

## 4. Set up a new client, step by step

### Step 1: Create the organisation

1. Open **Organisations & users** and click **New organisation**.
2. Enter the client's name and choose the **type**: Bank / NBFC, Agribusiness, ESG / Carbon, Regional / cluster, or Other.
3. Click **Create organisation**. It appears in the list on the left.

### Step 2: Add the organisation head

1. Click the organisation on the left, then **New login**. The organisation is already filled in.
2. Fill in:
   - **Full name** and **Email**: the email is what they sign in with.
   - **First password**: at least 8 characters.
   - **Sees:** *Whole organisation (head)*.
   - **Role (products):** filled in from the organisation type, for example Bank / NBFC for a bank. You can change it.
3. Click **Create login**.

### Step 3: Add the field executives

Repeat Step 2 for each executive, with **Sees:** *Own records (field executive)*.

### Step 4: Give them their passwords

The page does not send emails. Share each first password with the person yourself, by a secure channel and never in a group chat. They can sign in straight away. If a password is lost, use **Reset password** (see [Section 5](#5-everyday-changes)).

### Step 5: Check it works (recommended the first time)

Sign in as an executive, register a test farmer or farm, and confirm it appears:

- for that executive;
- for the head;
- **not** for another executive;
- **not** for another organisation.

---

## 5. Everyday changes

The **users table** on the right of `/admin` lets you change each login in place:

| You want to… | Do this |
|---|---|
| Change which products someone opens | Change the **Role** dropdown in their row |
| Make an executive the head (or the reverse) | Change the **Sees** dropdown: *Whole organisation (head)* or *Own records (field executive)* |
| Move someone to another organisation | Change the **Organisation** dropdown and confirm. See below |
| Take someone out of any organisation | Set **Organisation** to *No organisation*. They then see only their own records |
| Stop someone signing in (they left the client) | Click **Disable** and confirm. Click **Enable** to restore it |
| Someone forgot their password | Click **Reset password**, type a new one (8+ characters), then share it with them |
| Rename a client | In the organisation's card, click **Rename** |
| Pause a whole client (e.g. contract paused) | In the organisation's card, click **Pause access**. All its logins stop at sign-in. Click **Resume access** to undo |

**Finding people**

- Click **Everyone**, **No organisation** or an organisation card to filter the table.
- Use the search box for a name or email.

**Moving a person moves their work**

When you move a login to another organisation, everything they onboarded moves with them:

- their farmers and farm records;
- their credit assessments and jobs;
- their crop-map and monitoring jobs;
- their monitored farms.

The new organisation's head sees it all straight away. A green message reports how much moved, for example "4 farmer records, 2 jobs, 3 monitored farms". If the Farm Monitoring part could not be reached (the backend was down), the message says so. Move the person again once the backend is running.

**Safety rules built in**

- You cannot disable your own login, or remove your own Super Admin role, so you can never lock yourself out.
- Giving someone **Super Admin** asks you to confirm first, because they will see every client.

---

## 6. New sign-ups and older logins

### New sign-ups

- **Before:** anyone who used the sign-up page became a Super Admin and could have seen every client.
- **Now:** a new sign-up gets **no access**. They land on an "Your account is waiting for access" page.
- `/admin` shows a yellow banner: "*N* sign-ups waiting for access". Click it to list them.

To approve someone:

1. Choose their **Role**.
2. Choose their **Organisation**.
3. Choose what they **See**.
4. Ask them to sign in again.

To refuse someone, click **Disable**.

> Prefer creating logins yourself (**New login**) over asking people to sign up. That way you choose the email, the role and the organisation from the start.

### Older logins

- Logins created before roles existed have the old role "user", or no role. They **still have full Super Admin access**. Your own Admin account is one of them.
- `/admin` lists them in a note and marks each with "older login: full access".
- For each one that belongs to a client, choose a client role, for example Bank / NBFC, and an organisation.
- Leave your own account as it is.

---

## 7. Things to know, limits and troubleshooting

### Records from before this change

- **Records created before this change belong to no organisation yet.** A head only sees them once you move the login that created them into the organisation. That move re-stamps everything they ever onboarded.
- **The two test farms in Farm Monitoring have no owner.** They were registered before this change (the Bhojgaon cotton field and the Upputur chilli plot), so only Super Admin sees them.
  - If you want a client to see them, register those farms again from a client login.
  - Or ask a developer to set their organisation (see [Section 8.6](#86-one-off-data-fixes)).

### Common questions

| Symptom | Likely cause | Fix |
|---|---|---|
| "I changed their role but nothing changed" | Changes apply at next sign-in | Ask them to sign out and in |
| "Your account is disabled" at login | The login was disabled | Click **Enable** in `/admin` |
| "Your organisation's access is paused" | The organisation was paused | Click **Resume access** on the organisation |
| A head can't see an executive's farmer | The executive is not in that organisation, or the farmer was onboarded before the executive joined and the move did not run | Check the executive's **Organisation** column. Set it to *No organisation* and back to re-run the move |
| An executive sees a colleague's farmers | They are set as **head** | Change **Sees** to *Own records (field executive)* |
| "already in use" when registering a farm | Another organisation (or the same one) already has a farm with that name | Use a different farm name, e.g. add the village or survey number |
| New person sees "access pending" | They signed up themselves | Give them a role and an organisation in `/admin` |
| The move message says Farm Monitoring farms were not moved | The FastAPI backend was not reachable | Start it, then move the person again |

### Good habits

- One organisation per client. Don't create a second one for the same client "to test"; use a test login inside it instead.
- Give every person their own login. Shared logins make "who onboarded this farmer" meaningless.
- When someone leaves a client, **Disable** their login rather than deleting it, so their records keep a named owner.
- Review the "older login" note and the pending banner from time to time.

---

## 8. Technical reference (for developers)

### 8.1 Data model

**Console database (MongoDB, `agristack`)**

`organisations` collection:

| Field | Meaning |
|---|---|
| `_id` | The organisation id. Its string form is stored as `org_id` everywhere else |
| `name`, `kind` | `kind`: `bank` · `agribusiness` · `esg` · `cluster` · `other` |
| `active` | `false` pauses all its logins |
| `created_at`, `updated_at`, `created_by` | Audit |

`users` collection, new fields:

| Field | Meaning |
|---|---|
| `role` | `super_admin` · `bank` · `agribusiness` · `esg` · `cluster` · `farmer` · `pending`. Legacy `user` or empty maps to Super Admin |
| `org_id` | Organisation id or `null` |
| `org_role` | `head` or `member` (field executive). `null` without an organisation |
| `active` | `false` refuses sign-in |

Data records:

- `farmer_farms`, `farm_info`: carry `created_by` (email), `user_id` and now **`org_id`**.
- `jobs`, `classification_jobs`, `monitoring_jobs`: carry `requested_by`, `requested_by_user_id` and now **`org_id`**.

**Farm Monitoring (Supabase Postgres, table `parcels`)**

- New fields on `Parcel` (`backend/common/packages/fi_platform/src/fi_platform/storage/models.py`):
  - **`org_id`**;
  - **`registered_by`** (the console login's email).
- Both are `None` on parcels registered before this change.

### 8.2 The access rule (console)

`frontend/app/lib/ownerScope.ts` is the **only** place the rule lives:

| Function | Use |
|---|---|
| `scopeOf(user)` | `all` (Super Admin) · `org` (head with an organisation) · `own` (everyone else) |
| `ownerFilter(user)` | Mongo filter for `created_by` / `user_id` records. `{}` for all, `{org_id}` for a head, own clauses otherwise |
| `jobOwnerFilter(user)` | The same rule for jobs (`requested_by` / `requested_by_user_id`) |
| `canSeeRecord(user, doc)` | The same rule for a document already loaded (e.g. a job by id) |
| `ownerFields(user)` | Ownership stamped on new records, including `org_id` |
| `farmScopeHeaders(user)` | Headers sent to the Farm Monitoring gateway (see 8.3) |

**Rule for new code:** any new route that reads client data must use these helpers. Never write its own `created_by` check.

**Super Admin edits keep the owner.** On updates, `farms/route.ts` and `(agristack)/_lib/ingestAgriStack.ts` write ownership only when the record is new.

### 8.3 The access rule (Farm Monitoring backend)

The console proxy (`frontend/app/api/(farm-monitoring)/farm-monitoring/[...path]/route.ts`) adds these headers to every gateway call. The browser can never set them, because the gateway sits behind the service key.

| Header | Meaning |
|---|---|
| `X-Scope-Org` | Only parcels of this organisation |
| `X-Scope-User` | Only parcels this login registered (field executive or no organisation) |
| `X-Actor` | The acting login: stamped as `registered_by` on a new parcel |
| `X-Actor-Org` | The acting login's organisation: stamped as `org_id` on a new parcel |

How `backend/farm_monitoring/api.py` enforces them:

- An async router dependency (`_read_scope`) puts the headers in a request-scoped `ContextVar`.
- `_owned()` and `_visible()` hide parcels outside the scope by returning 404.
- `list_parcels` filters through `for_tenant(org_id=…, registered_by=…)`.
- `start_run` only runs visible parcels.
- New parcels are stamped from `X-Actor` / `X-Actor-Org`.
- Registration refuses an `external_ref` that belongs to another organisation (409, without revealing it).
- No headers means no restriction (Super Admin, or a direct API client with the service key).

**Rule for new code:** any new parcel route must go through `_owned()` / `_visible()`.

### 8.4 Sessions

- `frontend/app/lib/sessionUser.ts` (`sessionFor`) builds the session at login from `users` plus `organisations`.
- It refuses disabled users and paused organisations.
- It puts `org_id`, `org_role` and `org_name` in the signed session token (`lib/jwt.ts`, `JWTPayload`).
- `/api/me` returns them. The user menu shows the organisation and whether the person sees the whole organisation or their own records.
- Because the scope lives in the token, changes apply at next sign-in. Tokens last 7 days, and a disabled user keeps an open session until it expires or they sign out.
- `/api/signup` creates role `pending`.
- `lib/access.ts`:
  - `pending` reaches only `/pending`, `/api/me` and `/api/logout`.
  - `/admin` and `/api/admin` need the `admin` module, which only Super Admin has.

### 8.5 Admin API (Super Admin only)

| Method and path | Does |
|---|---|
| `GET /api/admin/orgs` | Organisations with logins, heads and farmer counts |
| `POST /api/admin/orgs` | `{name, kind}`: create |
| `PATCH /api/admin/orgs/{id}` | `{name?, kind?, active?}`: rename, retype, pause or resume |
| `GET /api/admin/users` | All logins (no passwords), role, organisation, scope, farmers onboarded |
| `POST /api/admin/users` | `{name, email, password, role, org_id?, org_role?}`: create a login |
| `PATCH /api/admin/users/{id}` | `{name?, role?, org_id?, org_role?, active?, password?}`. Changing `org_id` runs `moveUserRecords` |

`moveUserRecords` (`frontend/app/lib/adminOrgs.ts`) re-stamps `org_id` on:

- `farmer_farms` and `farm_info` (matched by `created_by` / `user_id`);
- the three job collections (matched by `requested_by` / `requested_by_user_id`);
- the login's monitored farms, through the gateway's `POST /v1/parcels/assign-org` `{registered_by, org_id}`.

`assign-org` refuses any caller that sends scope headers, so only an unrestricted caller can move parcels.

### 8.6 One-off data fixes

- **Give an organisation to farmers onboarded before this change:** move their creator in `/admin` (the move re-stamps everything).
- **Give owners to parcels registered before this change (e.g. the two test farms):**
  1. Set their `registered_by` (and optionally `org_id`) once in the Supabase `parcels` table.
  2. Or register them again from a client login.

  Example for Postgres: the document is the `doc` JSONB column, and `<parcel_id>` is the farm ID shown at the end of the farm page URL. Run it in the Supabase SQL editor, never from the app.

  ```sql
  UPDATE parcels SET doc = doc || '{"registered_by": "exec@client.in", "org_id": "<organisation id>"}'::jsonb
  WHERE id = '<parcel_id>';
  ```

  The organisation id is the `_id` of the organisation in Mongo `organisations`; `GET /api/admin/orgs` returns it as `id`.

### 8.7 Tests

| Where | What it covers |
|---|---|
| `frontend/scripts/smoke-logic.ts` (`npm run smoke`) | 17 checks on the rule: Super Admin / head / executive filters, stamping, `canSeeRecord`, gateway headers, the pending role, admin-only paths |
| `backend/farm_monitoring/tests/test_parcel_registry.py` | Executives see their own, the head sees the organisation, another organisation and direct links get 404, Super Admin sees all, a name taken by another organisation is refused without leaking, runs only on visible parcels, `assign-org` is admin-only and moves parcels. Run through the real app (scope headers end to end) |

Results on 28 Nov 2026:

- Smoke: all pass.
- Type check and production build: pass.
- Backend: 557 passed, 1 skipped. The one failure, `test_fused_features`, was already failing before this work.

### 8.8 Files changed for this feature

**Frontend**

- New:
  - Shared helpers: `app/lib/sessionUser.ts`, `app/lib/adminOrgs.ts`
  - Admin API: `app/api/(common)/admin/orgs/route.ts`, `app/api/(common)/admin/orgs/[id]/route.ts`, `app/api/(common)/admin/users/route.ts`, `app/api/(common)/admin/users/[id]/route.ts`
  - Pages: `app/admin/page.tsx`, `app/pending/page.tsx`
- Changed, core: `app/lib/ownerScope.ts`, `app/lib/jwt.ts`, `app/lib/access.ts`, `app/lib/pipelineProxy.ts`
- Changed, sign-in: the login, signup and me routes, `components/providers/AuthProvider.tsx`, `components/shell/AppShell.tsx` (user menu)
- Changed, routes that stamp or check owners: the credit routes, the AgriStack ingest, the job enqueue and status routes, the Farm Monitoring proxy, `api/(classification-monitoring)/clusters/regions`

**Backend**

- `common/packages/fi_platform/src/fi_platform/storage/models.py`: `Parcel.org_id`, `Parcel.registered_by`
- `common/packages/fi_platform/src/fi_platform/storage/repositories.py`: `for_tenant` filters, `assign_org`
- `farm_monitoring/registry/service.py`: stamping, cross-organisation name check
- `farm_monitoring/api.py`: scope headers, `_visible`, `assign-org`, scoped runs
