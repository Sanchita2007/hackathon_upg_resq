<div align="center">

# 🚨 RESQ — Safety in Seconds

**A proactive, automated campus safety ecosystem that replaces slow, reactive manual security.**  
RESQ combines mobile SOS triggers, offline IoT hardware fallbacks, and autonomous AI threat detection  
to instantly locate and dispatch help during an emergency — *even without an active internet connection.*

[![Django](https://img.shields.io/badge/Backend-Django-092E20?style=for-the-badge&logo=django&logoColor=white)](https://www.djangoproject.com/)
[![React Native](https://img.shields.io/badge/Mobile-React%20Native-61DAFB?style=for-the-badge&logo=react&logoColor=black)](https://reactnative.dev/)
[![ESP32](https://img.shields.io/badge/IoT-ESP32-E7352C?style=for-the-badge&logo=espressif&logoColor=white)](https://www.espressif.com/)
[![TensorFlow](https://img.shields.io/badge/AI-TensorFlow-FF6F00?style=for-the-badge&logo=tensorflow&logoColor=white)](https://www.tensorflow.org/)
[![WebSockets](https://img.shields.io/badge/Realtime-WebSockets-010101?style=for-the-badge&logo=socket.io&logoColor=white)](https://developer.mozilla.org/en-US/docs/Web/API/WebSockets_API)

</div>

---

## 📸 App Preview

<table>
  <tr>
    <td width="33%"><img src="docs/screenshots/ss1.jpeg" width="100%" style="border-radius:12px"/></td>
    <td width="33%"><img src="docs/screenshots/ss2.jpeg" width="100%" style="border-radius:12px"/></td>
    <td width="33%"><img src="docs/screenshots/ss3.jpeg" width="100%" style="border-radius:12px"/></td>
  </tr>
  <tr>
    <td width="33%"><img src="docs/screenshots/ss4.jpeg" width="100%" style="border-radius:12px"/></td>
    <td width="33%"><img src="docs/screenshots/ss5.jpeg" width="100%" style="border-radius:12px"/></td>
    <td width="33%"><img src="docs/screenshots/ss6.jpeg" width="100%" style="border-radius:12px"/></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/ss7.jpeg" width="100%" style="border-radius:12px"/></td>
    <td width="50%"><img src="docs/screenshots/ss8.jpeg" width="100%" style="border-radius:12px"/></td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/ss9.jpeg" width="100%" style="border-radius:12px"/></td>
    <td width="50%"><img src="docs/screenshots/ss10.jpeg" width="100%" style="border-radius:12px"/></td>
  </tr>
</table>

---

## 🧠 The Core Concept

> *"What if every second after an emergency is already covered — automatically?"*

RESQ is built on a single principle: **human reporting is too slow**. By the time a bystander notices an incident, pulls out their phone, dials security, and explains the location — critical seconds are lost. RESQ eliminates every one of those steps through three parallel pillars:

| Pillar | What it does |
|---|---|
| 📱 **Mobile SOS** | One-tap panic button on the student's app sends a geo-tagged alert instantly |
| 📡 **Offline IoT Mesh** | If there's no internet, BLE + ESP32 gateways relay the alert through the campus network |
| 🤖 **Autonomous AI** | CCTV + microphone feeds are monitored 24/7 — no human trigger required |

---

## ⚙️ Tech Stack

### 📱 Frontend / Mobile
- **React Native + Expo** — Cross-platform iOS & Android guard + student apps

### 🖥️ Backend
- **Django + Django REST Framework** — Core API layer
- **Django Channels + WebSockets** — Real-time incident push to guard devices
- **PostgreSQL** (production) / **SQLite** (dev) — Data persistence

### 📡 IoT / Hardware
- **ESP32 Microcontrollers** — BLE gateway nodes + panic button hardware
- **Bluetooth Low Energy (BLE) Beacons** — Indoor precision location tracking
- **Condenser Microphones** — Audio threat detection (scream/distress detection)
- **C/C++ (Arduino / ESP-IDF)** — Firmware for all hardware nodes

### 🤖 AI / ML
- **Python + TensorFlow / PyTorch** — Model training and inference pipeline
- **CNN + LSTM architectures** — Video violence detection from CCTV feeds
- **Audio classification models** — Distress scream detection from mic arrays

---

## ✨ Key Features

### 🔌 Offline IoT Gateway
The biggest differentiator. When a student has **no internet**, the SOS signal is routed via **Bluetooth through a mesh of ESP32 gateways** until it reaches a node with connectivity and hits the server. Physical panic buttons on walls act as an additional hardware failover — no app, no phone needed.

### 📍 Precision Indoor Tracking
GPS fails inside buildings. RESQ uses **BLE beacon triangulation** to pinpoint exactly which floor, wing, and corridor an alert came from — removing all location ambiguity from the dispatch message.

### 🎯 Autonomous AI Detection
Doesn't wait for humans to report. **Deep learning models** analyze live CCTV feeds for violence/fights in real-time. Simultaneously, **ESP32 microphone arrays** listen for high-frequency distress screams — both trigger fully automated alerts with zero human intervention.

### 🧩 Smart Incident Aggregation
When 5 students panic simultaneously during one incident, the Django backend **intelligently groups** all those alerts into a single unified Incident, preventing the security dashboard from being flooded and ensuring guards respond to one clear, consolidated report.

### 📲 Multi-Channel Dispatch
Alerts are pushed to guards via **WebSockets in real-time** (< 1 second). If the WebSocket connection drops, an automated **WhatsApp bot message** acts as a secondary failover — ensuring the message always gets through.

---

## 🔄 Operational Workflow

```
┌─────────────────────────────────────────────────────────────────┐
│                         EMERGENCY OCCURS                        │
└──────────────────────────┬──────────────────────────────────────┘
                           │
          ┌────────────────┴─────────────────┐
          ▼                                  ▼
   MANUAL TRIGGER                    AUTO DETECTION
  (App SOS / Panic Button)     (AI Video / Mic Audio)
          │                                  │
          └────────────────┬─────────────────┘
                           ▼
                   SIGNAL TRANSMISSION
           ┌───────────────┴──────────────────┐
           ▼                                  ▼
   Online → Wi-Fi/4G              Offline → BLE Mesh Hop
   (Direct to server)          (ESP32 → ESP32 → Server)
           │                                  │
           └───────────────┬──────────────────┘
                           ▼
                  DJANGO BACKEND PROCESSING
            • BLE coordinate → indoor location
            • Duplicate alert aggregation
            • Incident object created
                           │
                           ▼
                      DISPATCH
           ┌───────────────┴──────────────────┐
           ▼                                  ▼
   Guard Mobile App                  Admin Dashboard
  (WebSocket push)               (Real-time incident feed)
           │
           ▼
   WhatsApp Bot Failover
  (if WebSocket drops)
```

---

## 🗂️ Project Structure

```
resq_backend/
├── accounts/          # Auth, user roles (student/guard/admin)
├── incidents/         # Incident model, aggregation logic, API
├── security/          # Guard profiles, patrol management
├── ai_engine/         # AI model integration, CCTV stream handlers
├── chat/              # WebSocket consumers, real-time channels
├── adminEnd/          # Admin dashboard APIs
├── campus_security/   # Django project settings & root URLs
├── credentials/       # Service account keys (GCS, etc.)
├── docs/screenshots/  # App screenshots
├── ESP32_BUZZER_CODE.ino  # Firmware for ESP32 panic button
├── manage.py
├── requirements.txt
├── Procfile           # Render/Heroku deployment
└── test.http          # Full API test suite (REST Client)
```

---

## 🚀 Getting Started

### Prerequisites
- Python 3.10+
- pip
- (Optional) Google Cloud Storage credentials for production media

### Installation

```bash
# Clone the repo
git clone https://github.com/your-org/resq_backend.git
cd resq_backend

# Create virtual environment
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # macOS/Linux

# Install dependencies
pip install -r requirements.txt

# Configure environment
cp .env.example .env
# Edit .env with your DB, secret key, GCS credentials

# Run migrations
python manage.py migrate

# Start server
python manage.py runserver
```

### Testing the API
Open `test.http` in VS Code with the **REST Client** extension to run the full API test suite — auth, incidents, guards, BLE beacons, AI endpoints, and more.

---

## 🌪️ Phase 1: Disaster Persistence & 500 m Multi-Hop Alert Relay (`disasters`)

The `disasters` app implements persistent disaster events, per-device location freshness tracking, coordinator review, BFS 500 m multi-hop alert propagation, and an atomic queued alert dispatcher separate from the existing beacon-based `incidents` app.

### Data Models
- **`disasters.DeviceLocation`**: Latest `latitude`, `longitude`, `accuracy` (meters), `captured_at`, and optional `district_code` (`OneToOneField` to `accounts.Device`). Location freshness always uses `DeviceLocation.captured_at` (never `Device.last_seen_at`).
- **`disasters.DisasterEvent`**: `UUID` primary key, `source` (`citizen` / `official`), `verification_status` (`unverified` / `corroborated` / `official` / `rejected`), `approval_status` (`pending` / `approved` / `rejected`), `disaster_type`, `description`, `guidance`, `guidance_author`, optional `origin_latitude` / `origin_longitude` (empty for official area alerts), `location_name`, `floor`, `occurred_at`, `reported_at`, `expires_at`, `reporter`, `reporting_device`, `approver`, `withdrawn_at` / `withdrawn_by`, propagation limit snapshots, and `propagation_truncated` / `propagation_cutoff_reasons`.
- **`disasters.DisasterDelivery`**: `event`, `device`, `hop_number`, `via_device` (`None` at hop 1), `distance_m`, `origin_distance_m`, `status` (`queued` / `sending` / `provider_accepted` / `failed` / `skipped`), `attempts`, `next_retry_at`, `last_error`, and timestamps, with a DB `UniqueConstraint(fields=['event', 'device'])`. `provider_accepted` means accepted by the sender backend and is never labeled `delivered`.

### API Contracts (`/api/disasters/`, Token Auth Required)
All endpoints require `Authorization: Token <key>` and never expose push tokens or other users' device locations. Coordinators are users with `is_staff=True`, `is_superuser=True`, or membership in the `disaster_coordinator` group (never `User.role` from public signup).

| Method & Path | Access | Contract |
|---|---|---|
| `POST/PUT/PATCH /api/disasters/devices/location/` (or `/api/disasters/devices/<device_id>/location/`) | Device owner | Body: `{device_id?, latitude, longitude, accuracy, captured_at?, district_code?}`. Validates coordinates, finite values, non-negative accuracy, and ownership. |
| `GET /api/disasters/events/` | Authenticated | Lists approved (unwithdrawn) events, official (unwithdrawn) events, or caller's own reports (coordinators see all). |
| `POST /api/disasters/events/` | Authenticated (rate-limited) | Body: `{disaster_type, description?, origin_latitude, origin_longitude, location_name?, floor?, occurred_at?, reporting_device_id?}`. Ignores client status/expiry fields; always creates `citizen` / `pending` / `unverified` expiring in 60 minutes. |
| `POST /api/disasters/events/official/` | Coordinator only | Creates an `official` / `approved` alert (`origin_latitude` and `origin_longitude` optional for area alerts). Does not run citizen BFS propagation. |
| `GET /api/disasters/events/<uuid>/` | Visible to caller | Returns event detail (404 if hidden from caller). |
| `POST /api/disasters/events/<uuid>/approve/` | Coordinator only | Optional `{guidance?, expires_at? | expiry_minutes?}`. Marks `approved` (and `corroborated` if `unverified`), preserves original location/floor/times, runs BFS propagation to queue deliveries (never calls push providers inline). |
| `POST /api/disasters/events/<uuid>/reject/` | Coordinator only | Optional `{reason?}`. Marks `rejected` and marks any queued deliveries `skipped`. |
| `POST /api/disasters/events/<uuid>/withdraw/` | Coordinator only | Optional `{reason?}`. Marks `withdrawn_at` and `approval_status='rejected'`, and marks any queued deliveries `skipped`. |
| `POST /api/disasters/events/<uuid>/propagate/` | Coordinator only | Reruns BFS propagation for approved, unexpired citizen events; adds only newly eligible devices without duplicating existing rows. |
| `GET /api/disasters/events/<uuid>/deliveries/` | Coordinator only | Paginated delivery audit rows (`device_id`, `via_device_id`, `hop_number`, `distance_m`, `origin_distance_m`, `status`, `attempts`, timestamps); excludes push tokens and device coordinates. |

### Configuration Settings (`campus_security/settings.py`)
- `DISASTER_MAX_HOPS` (default `10`): maximum BFS hops.
- `DISASTER_MAX_RECIPIENTS` (default `500`): maximum delivery rows per event.
- `DISASTER_MAX_ORIGIN_DISTANCE_KM` (default `5.0`): maximum Haversine distance from event origin.
- `DISASTER_HOP_RADIUS_M` (default `500.0`): inclusive per-hop Haversine radius in meters.
- `DISASTER_LOCATION_MAX_AGE_MINUTES` (default `10`): `DeviceLocation.captured_at` freshness window.
- `DISASTER_LOCATION_MAX_ACCURACY_M` (default `100.0`): maximum GPS accuracy in meters.
- `DISASTER_REPORT_EXPIRY_MINUTES` (default `60`): citizen report expiry window.
- `DISASTER_REPORT_RATE_LIMIT_COUNT` (default `5`) / `DISASTER_REPORT_RATE_LIMIT_WINDOW_SECONDS` (default `300`): per-user citizen report rate limit.
- `DISASTER_DISPATCH_MAX_RETRIES` (default `3`): max retries after initial send attempt (up to 4 total attempts) with exponential backoff (`DISASTER_DISPATCH_BACKOFF_BASE_SECONDS`, default `30`).
- `DISASTER_STUCK_SENDING_TIMEOUT_SECONDS` (default `300`): age after which `sending` rows are recovered.
- `DISASTER_ALERT_SENDER` (default `'disasters.sender.LoggingAlertSender'`): replaceable sender class/callable.

### Testing & Observed Results
```bash
# Run disasters tests (unit, API, BFS boundaries/cycles/limits, dispatcher retries/recovery, concurrency)
python manage.py test disasters -v 2

# Seed debug-only demo topology (requires DEBUG=True)
python manage.py seed_disaster_demo

# Run queued alert dispatcher worker once
python manage.py dispatch_disaster_alerts
```

- **Observed `disasters` test run**: `14` tests ran, `14` passed (`OK`).
- **Observed baseline (`adminEnd`) test run**: `6` pre-existing smoke tests in `adminEnd` (`1` pass, `5` pre-existing errors due to `Missing staticfiles manifest entry for 'adminEnd/css/custom.css'` and an `UnboundLocalError` in `adminEnd/views.py`); `adminEnd` was left untouched.

### Limitations
- **Logical relay through the backend, not offline Bluetooth**: multi-hop 500 m propagation is computed server-side over stored `DeviceLocation` records and queued for backend dispatch, rather than peer-to-peer BLE radio transmission.
- **Browser location updates only while the page is open**: web/browser clients can only post `DeviceLocation` updates while an active page session is open and permitted by the user.
- **Logging-only sender**: `LoggingAlertSender` logs alert dispatch metadata without calling external push providers (Expo/FCM/APNs) until swapped via `DISASTER_ALERT_SENDER`.
- **Single-repo / no background daemon**: `dispatch_disaster_alerts` is invoked manually or by an external scheduler/cron rather than Celery or Redis.

---

## 🚨 Phase 2: Beacon-Optional GPS SOS & Active Alert Polling

Phase 2 extends SOS reporting (`incidents`) and adds a lightweight campus-wide active alert polling endpoint while preserving Phase 1's `DisasterEvent` persistence, coordinator review, and 500 m multi-hop BFS propagation.

### Updated & New API Contracts (Token Auth Required)

| Method & Path | Access | Contract |
|---|---|---|
| `POST /api/incidents/report_sos/` | Authenticated `STUDENT` | Body: `{description?, latitude?, longitude?, beacon_id?}`. `beacon_id`, `latitude`, and `longitude` are all optional and nullable (`DecimalField` up to 6 decimal places; `latitude` in `[-90, 90]`, `longitude` in `[-180, 180]`; incomplete pairs rejected with `400`). Persists `incidents.Incident` and a linked `disasters.DisasterEvent` sharing the exact same canonical UUID (`incident_id`, 36 chars). Runs Phase 1 500 m BFS only when valid coordinates are provided; never fabricates beacons or coordinates. |
| `GET /api/alerts/active/` | Any authenticated user | Lightweight 2-second polling endpoint (routed ahead of `/api/alerts/{id}/` guard alerts). Returns `{"active": false}` when none exist, or `{"active": true, "incident": {"id", "type": "DISASTER_SOS", "description", "latitude", "longitude", "timestamp"}}` (UTC ISO 8601 `...Z`). Returns the same latest eligible alert to all users and becomes `{"active": false}` after resolution, withdrawal, rejection, or expiry. |

### Phase 2 Configuration (`campus_security/settings.py`)
- `SOS_ACTIVE_ALERT_LIFETIME_MINUTES` (default `15`): polling active-alert lifetime window in minutes.
- `SOS_ACTIVE_ALERT_REQUIRES_APPROVAL` (default `False`): activates SOS immediately in `/api/alerts/active/` when `False`; set `True` to hold SOS alerts in `pending` until coordinator approval via `/api/disasters/events/<uuid>/approve/`.

---

## 🌐 Deployment

The backend is configured for **Render** deployment:
- `Procfile` — defines the web process (`gunicorn`)
- `render.yaml` — service configuration
- `SYSTEM_ARCHITECTURE.md` — full system design reference

---

<div align="center">

**Built with ❤️ for campus safety**  
*Every second counts. RESQ makes sure help is already on the way.*

</div>
