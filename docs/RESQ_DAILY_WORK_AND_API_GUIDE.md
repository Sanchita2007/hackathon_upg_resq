# ResQ Backend — Daily Engineering Summary & Important APIs Guide

**Date:** December 21, 2026  
**Repository:** `Sanchita2007/hackathon_upg_resq` (`campus_security`)  
**Branch:** `feat/disaster-management-updates`

---

## 1. Summary of All Work Done Today

Today's work evolved ResQ from a beacon-only campus security backend into a persistent, location-aware **Disaster Management & Emergency Coordination** backend with GPS-optional SOS, 500 m multi-hop alert propagation, lightweight active-alert polling, seeded hackathon accounts/devices, and disaster-management dashboard copy.

### Chronological Commit Breakdown

| Order | Commit | Scope & Summary |
|---|---|---|
| 1 | `7094786` | **`feat: implement disaster alert propagation and configure Render deployment`** — Created the `disasters` app (`DeviceLocation`, `DisasterEvent`, `DisasterDelivery`), coordinator permissions, 500 m BFS multi-hop propagation engine, atomic alert dispatcher with retry/backoff (`dispatch_disaster_alerts`), demo topology command (`seed_disaster_demo`), REST endpoints under `/api/disasters/`, 14 comprehensive tests, and Render config (`render.yaml`, `requirements.txt`, `campus_security/settings.py`). |
| 2 | `fd4457c` | **`feat: add test login bypass for hackathon accounts`** — Added `accounts.backends.TestBypassAuthBackend` (gated by `ENABLE_TEST_LOGIN_BYPASS`, default `True`) allowing instant login with password `'123'` for whitelisted test accounts, auto-creating them with their configured roles if missing. |
| 3 | `acf4429` | **`feat: seed student, guard, and admin test accounts`** — Added migration `accounts/migrations/0007_seed_test_users.py` to seed 9 test users (`STUDENT`, `GUARD`, `ADMIN`) plus `GuardProfile` rows for guards. |
| 4 | `b9a4674` | **`feat: seed default active beacon, physical devices, and guard locations`** — Added migration `incidents/migrations/0014_seed_default_beacon_and_devices.py` to seed the default active beacon (`ab907856-3412-3412-3412-341278563412`), fallback beacon, `BeaconProximity`, `ESP32-001`, `AI-AUDIO-001`, `AI-VISION-001`, guard beacon assignments, and `disaster_coordinator` group membership for `admin@gmail.com`. |
| 5 | `38a1491` | **`feat(sos): implement GPS-based SOS and active alert polling`** — Added optional `latitude`/`longitude` and nullable `beacon` on `incidents.Incident` (`incidents/migrations/0015_...`), unified `create_or_update_sos_incident` linking each SOS `Incident` to a `disasters.DisasterEvent` with the exact same UUID, added `GET /api/alerts/active/` polling endpoint, configured `SOS_ACTIVE_ALERT_LIFETIME_MINUTES` & `SOS_ACTIVE_ALERT_REQUIRES_APPROVAL`, and added `Phase2SOSAndActiveAlertTests`. |
| 6 | `3251b6f` | **`chore(ui): transform app copy to disaster management and remove beacon UI`** — Updated admin dashboard templates (`adminEnd/templates/adminEnd/*.html`), `adminEnd/views.py`, `adminEnd/static/adminEnd/css/custom.css`, `campus_security/templates/home.html`, push notification titles/messages (`accounts/push_notifications.py`), AI detection alert copy (`ai_engine/views.py`), and incident status polling message (`incidents/serializers.py` -> `"Help is coming. Respective authorities have been notified."`); removed beacon navigation links from the admin UI while keeping backend beacon support intact. |

---

## 2. How the Important APIs Work

All protected endpoints use **DRF Token Authentication**:

```http
Authorization: Token <auth_token>
Content-Type: application/json
```

---

### A. Authentication & Seeded Accounts (`/api/auth/`)

- **`POST /api/auth/login/`** (`accounts/views.py:login`)
  - Authenticates via `TestBypassAuthBackend` (when `ENABLE_TEST_LOGIN_BYPASS=True`) or `ModelBackend`.
  - Optionally auto-registers an Expo push token if `expo_token` (`ExponentPushToken[...]`) and `platform` are included.
  - **Response (`200 OK`):**
    ```json
    {
      "auth_token": "...",
      "user_id": "<uuid>",
      "role": "STUDENT | GUARD | ADMIN",
      "device_registered": true
    }
    ```
- **`POST /api/auth/signup/`** — Creates a new user (`STUDENT`, `GUARD`, or `ADMIN`) and returns an `auth_token`. Note: coordinator privileges in `disasters` **never** trust `User.role`; they require `is_staff=True`, `is_superuser=True`, or membership in the `disaster_coordinator` group (`disasters/permissions.py`).
- **`POST /api/auth/logout/`** — Deletes the caller's auth token.

**Pre-seeded Test Accounts (password: `123`):**
- Students: `shivansh@gmail.com`, `rudra@gmail.com`, `sanchita@gmail.com`, `student@gmail.com`, `student2@gmail.com`, `student3@gmail.com`
- Guards/Responders: `guard@gmail.com`, `teacher@gmail.com`
- Admin & Coordinator: `admin@gmail.com` (`is_staff=True`, `is_superuser=True`, member of `disaster_coordinator`)

---

### B. Device Registration & GPS Location Updates (`/api/devices/`, `/api/disasters/devices/`)

1. **Register Device — `POST /api/devices/register/`** (`accounts/views.py:register_device`)
   - Body: `{ "token": "ExponentPushToken[...]", "platform": "android" | "ios" }`
   - Creates or reactivates an `accounts.Device` owned by the authenticated user and returns its numeric `id` (`device_id`).
   - Also available: `POST /api/devices/unregister/`, `GET /api/devices/`.

2. **Update Device GPS Location — `POST / PUT / PATCH /api/disasters/devices/location/`** (or `/api/disasters/devices/<device_id>/location/`) (`disasters/views.py:update_device_location`)
   - Body:
     ```json
     {
       "device_id": 8,
       "latitude": 28.618409,
       "longitude": 77.209021,
       "accuracy": 10.0,
       "district_code": "D1"
     }
     ```
   - Validates finite coordinates (`latitude` in `[-90, 90]`, `longitude` in `[-180, 180]`), non-negative `accuracy <= 100000`, `captured_at` not more than 5 minutes in the future, and strict device ownership (`403 Forbidden` if another user owns `device_id`).
   - **Freshness rule:** Multi-hop propagation strictly uses `DeviceLocation.captured_at` (within `DISASTER_LOCATION_MAX_AGE_MINUTES`, default `10` min) and `accuracy <= DISASTER_LOCATION_MAX_ACCURACY_M` (default `100.0` m). `Device.last_seen_at` is never used for freshness.

---

### C. Emergency SOS API (`POST /api/incidents/report_sos/`)

**Access:** Authenticated `STUDENT` (`403 Forbidden` for other roles).  
**Implementation:** `incidents/views.py:IncidentViewSet.report_sos` -> `incidents/services.py:create_or_update_sos_incident`

Supports **three input modes** in a single endpoint:

1. **GPS-only SOS (no beacon required):**
   ```json
   {
     "description": "Emergency SOS at sector 4",
     "latitude": 28.613912,
     "longitude": 77.209021
   }
   ```
2. **Beacon-based SOS (with optional GPS):**
   ```json
   {
     "beacon_id": "ab907856-3412-3412-3412-341278563412",
     "description": "Emergency near Lab 7"
   }
   ```
3. **Minimal SOS (neither `beacon_id` nor GPS):**
   ```json
   {
     "description": "Need immediate help"
   }
   ```

**Validation Rules (`incidents/serializers.py:IncidentCreateSerializer`):**
- `latitude` and `longitude` must either **both** be provided or **both** be omitted/`null` (incomplete pairs return `400 Bad Request`).
- `latitude` in `[-90, 90]`, `longitude` in `[-180, 180]`, max 6 decimal places.

**Internal Execution Flow:**
1. Creates (or deduplicates within 5 min if `beacon_id` is supplied) an `incidents.Incident` with `priority=CRITICAL` and `report_type='DISASTER_SOS'` (when no beacon), an `IncidentSignal` (`STUDENT_SOS`), a `Conversation`, an `IncidentEvent` audit record, and sets `buzzer_status=PENDING`.
2. Creates/links a canonical `disasters.DisasterEvent` with the **exact same UUID** (`id=incident.id`), `disaster_type='DISASTER_SOS'`, and `expires_at = now + SOS_ACTIVE_ALERT_LIFETIME_MINUTES` (default `15` min).
   - If `SOS_ACTIVE_ALERT_REQUIRES_APPROVAL=False` (default), `approval_status='approved'` immediately.
   - If `SOS_ACTIVE_ALERT_REQUIRES_APPROVAL=True`, `approval_status='pending'` until coordinator approval.
3. **500 m BFS Propagation:** Only when **valid coordinates are present** AND the event is approved/unexpired/unwithdrawn, calls `propagate_disaster_event(disaster_event)` to queue `DisasterDelivery` alerts for nearby devices within `500 m` per hop.
4. **Guard Alerts:** If a hardware `beacon` is attached and the incident is newly created, triggers `alert_guards_for_incident(incident)` for nearby guards.

**Response (`201 Created` or `200 OK` if deduplicated):**
```json
{
  "status": "incident_created",
  "incident_id": "09038061-619f-4eae-bef2-5b6aecc7f10d",
  "signal_id": 12,
  "incident": { "...full IncidentDetailedSerializer payload..." }
}
```

---

### D. Fetch Notification / Active Alert Polling API (`GET /api/alerts/active/`)

**Access:** Any authenticated user (`TokenAuthentication` + `IsAuthenticated`).  
**Routing Note:** Registered in `incidents/urls.py` **before** `security` router (`/api/alerts/{id}/`) so `/api/alerts/active/` does not collide with guard alert detail lookups.  
**Implementation:** `incidents/views.py:active_alert_endpoint`

**How It Works:**
1. Queries `disasters.DisasterEvent` for the most recent event (`-reported_at`, `-created_at`) matching all of:
   - `approval_status == 'approved'`
   - `withdrawn_at is None`
   - `expires_at > now`
   - `reported_at >= now - SOS_ACTIVE_ALERT_LIFETIME_MINUTES` (default `15` min)
   - Linked `incidents.Incident` (if any) is **not** `RESOLVED`.
2. **When no matching event exists (or after resolution/withdrawal/expiry):**
   ```json
   { "active": false }
   ```
3. **When an active event exists:**
   ```json
   {
     "active": true,
     "incident": {
       "id": "09038061-619f-4eae-bef2-5b6aecc7f10d",
       "type": "DISASTER_SOS",
       "description": "Emergency SOS at sector 4",
       "latitude": 28.613912,
       "longitude": 77.209021,
       "timestamp": "2026-12-21T10:15:34Z"
     }
   }
   ```

> **Important Scope Distinction:** `GET /api/alerts/active/` is a **campus-wide** polling endpoint — it returns the latest active alert to **all** authenticated users regardless of distance. Geographical **500 m radius** filtering is performed by `propagate_disaster_event()` into `DisasterDelivery` (inspected via coordinator-only `GET /api/disasters/events/<uuid>/deliveries/` and dispatched by `manage.py dispatch_disaster_alerts`).

---

### E. Disaster Events & 500 m Multi-Hop Propagation (`/api/disasters/events/`)

1. **`POST /api/disasters/events/`** — Citizen disaster report.
   - Body: `{ disaster_type, description?, origin_latitude, origin_longitude, location_name?, floor?, occurred_at?, reporting_device_id? }`.
   - Always created as `source='citizen'`, `approval_status='pending'`, `verification_status='unverified'`, expiring in `60` minutes (`DISASTER_REPORT_EXPIRY_MINUTES`). Client-supplied status/expiry fields are ignored.
   - **Rate limit:** `5` citizen events per `300` seconds per user (`429 Too Many Requests` beyond limit).
2. **`POST /api/disasters/events/official/`** *(Coordinator only)* — Issues an `official` / `approved` alert (coordinates optional for area-wide alerts). Does not run citizen BFS propagation.
3. **`GET /api/disasters/events/`** and **`GET /api/disasters/events/<uuid>/`** — Lists/retrieves approved unwithdrawn events, official unwithdrawn events, or the caller's own reports (coordinators see all).
4. **`POST /api/disasters/events/<uuid>/approve/`** *(Coordinator only)* — Approves event, optionally sets `guidance` / expiry, preserves original origin/floor/timestamps, and runs `propagate_disaster_event()` to queue `DisasterDelivery` rows without calling push providers inline.
5. **`POST /api/disasters/events/<uuid>/reject/`** & **`POST /api/disasters/events/<uuid>/withdraw/`** *(Coordinator only)* — Rejects/withdraws event and marks any `queued` deliveries as `skipped`.
6. **`POST /api/disasters/events/<uuid>/propagate/`** *(Coordinator only)* — Reruns BFS propagation idempotently, adding only newly eligible devices (`UniqueConstraint(event, device)` prevents duplicates).
7. **`GET /api/disasters/events/<uuid>/deliveries/`** *(Coordinator only)* — Paginated delivery audit rows (`device_id`, `via_device_id`, `hop_number`, `distance_m`, `origin_distance_m`, `status`, `attempts`, timestamps). Push tokens and recipient coordinates are never exposed.

#### How the 500 m BFS Multi-Hop Propagation Works (`disasters/propagation.py`)
- **Hop 1:** Finds all eligible devices (`device.is_active`, `user.is_active`, `accuracy <= 100 m`, `DeviceLocation.captured_at` < `10 min` old, excluding the reporting device) within **`500.0 m`** (`DISASTER_HOP_RADIUS_M`) Haversine distance of `(origin_latitude, origin_longitude)` (with `1e-6 m` floating-point boundary tolerance).
  - Example: A device at **500 m** is included in Hop 1; a standalone device at **600 m** with no closer relay device is **excluded** from Hop 1.
- **Hop 2..N (Multi-hop relay):** Expands BFS level-by-level from each reached device using the same **500 m** per-hop radius.
  - Example: If Device 1 is at **300 m** and Device 2 is at **600 m** (300 m away from Device 1), Device 1 receives **Hop 1** and Device 2 receives **Hop 2** (`via_device = Device 1`, `origin_distance_m = 600 m`).
- **Safety Caps:**
  - `DISASTER_MAX_HOPS = 10`
  - `DISASTER_MAX_RECIPIENTS = 500`
  - `DISASTER_MAX_ORIGIN_DISTANCE_KM = 5.0` (5,000 m max from origin)
  - Cutoff reasons (`hop_limit`, `recipient_limit`, `distance_limit`) are recorded on `DisasterEvent.propagation_cutoff_reasons`.

#### Queued Alert Dispatcher (`python manage.py dispatch_disaster_alerts`)
- Recovers stale `sending` rows older than `DISASTER_STUCK_SENDING_TIMEOUT_SECONDS` (`300` s).
- Atomically claims `queued` rows via conditional `UPDATE` (`claim_delivery_row`) so concurrent workers cannot double-send.
- Skips expired/withdrawn/unapproved events or inactive devices/users.
- Invokes `DISASTER_ALERT_SENDER` (default `disasters.sender.LoggingAlertSender`) and records `provider_accepted`, exponential-backoff retries (`30s`, `60s`, `120s`, up to `3` retries), or `failed`.

---

### F. Other Supporting Incident, Hardware, & Guard APIs

| Endpoint | Method | Access | Purpose |
|---|---|---|---|
| `/api/incidents/report/` | `POST` | `STUDENT` | Non-emergency incident report with optional multipart/base64 images (max 3). |
| `/api/incidents/<uuid>/status_poll/` | `GET` | Reporter / `ADMIN` | Student polls responder assignment status (`"Help is coming. Respective authorities have been notified."`). |
| `/api/incidents/<uuid>/resolve/` | `POST` | Assigned `GUARD` / `ADMIN` | Marks incident `RESOLVED`, stops buzzer, skips queued `DisasterDelivery` rows, clears `/api/alerts/active/`. |
| `/api/panic/` | `POST` | Public (`AllowAny`) | ESP32 hardware panic button trigger (`{"device_id": "ESP32-001"}`). |
| `/api/incidents/buzzer-status/?beacon_id=...` | `GET` | Public (`AllowAny`) | ESP32 buzzer polling (`{"incident_active": true \| false}`). |
| `/api/alerts/` | `GET` | `GUARD` / `ADMIN` | Guard alert queue (separate from `/api/alerts/active/`). |
| `/api/alerts/<id>/accept/` & `/decline/` | `POST` | `GUARD` | Responder accepts or declines an alert assignment. |
| `/api/guards/update_location/` | `POST` | `GUARD` | Updates guard's `current_beacon`. |

---

## 3. Configuration Reference (`campus_security/settings.py`)

- `ENABLE_TEST_LOGIN_BYPASS` (default `True`)
- `DISASTER_MAX_HOPS` (`10`), `DISASTER_MAX_RECIPIENTS` (`500`), `DISASTER_MAX_ORIGIN_DISTANCE_KM` (`5.0`), `DISASTER_HOP_RADIUS_M` (`500.0`)
- `DISASTER_LOCATION_MAX_AGE_MINUTES` (`10`), `DISASTER_LOCATION_MAX_ACCURACY_M` (`100.0`)
- `DISASTER_REPORT_EXPIRY_MINUTES` (`60`), `DISASTER_REPORT_RATE_LIMIT_COUNT` (`5`), `DISASTER_REPORT_RATE_LIMIT_WINDOW_SECONDS` (`300`)
- `DISASTER_DISPATCH_MAX_RETRIES` (`3`), `DISASTER_DISPATCH_BACKOFF_BASE_SECONDS` (`30`), `DISASTER_STUCK_SENDING_TIMEOUT_SECONDS` (`300`)
- `DISASTER_ALERT_SENDER` (`'disasters.sender.LoggingAlertSender'`)
- `SOS_ACTIVE_ALERT_LIFETIME_MINUTES` (`15`), `SOS_ACTIVE_ALERT_REQUIRES_APPROVAL` (`False`)

---

## 4. Verification Observed Today

1. **Automated Django Test Suite:** `python manage.py test disasters incidents accounts -v 2` — **33/33 passed (`OK`)**.
2. **Live HTTP End-to-End Verification** (isolated local `runserver` with temporary SQLite DB seeded via `seed_disaster_demo`):
   - Verified `/health/`, `/api/auth/login/`, `/api/devices/register/`, `/api/disasters/devices/location/`.
   - Verified `GET /api/alerts/active/` returns `{"active": false}` before SOS and after `POST /api/incidents/<id>/resolve/`, and `{"active": true, "incident": {...}}` across users while active.
   - Verified 500 m boundary and 600 m multi-hop behavior on GPS `POST /api/incidents/report_sos/`: `0` deliveries at 600 m alone, `1` Hop-1 delivery at 500 m, `2` deliveries (Hop 1 @ 300 m + Hop 2 @ 600 m) when relayed, and `provider_accepted` after `dispatch_disaster_alerts`.
   - Verified `POST /api/incidents/report_sos/` (without GPS/beacon, and with `beacon_id`), `GET /api/alerts/`, `GET /api/incidents/buzzer-status/`, `POST /api/panic/`, citizen report rate limiting (`429` on 6th report), and `POST /api/disasters/events/` + `approve/` (`created_count=4`, `hops_reached=3` on demo topology A–G).
