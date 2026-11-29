# nimbus-backend

On-premise server for **Nimbus Pro – Smart Sky-Watcher & Auto-Laundry** (2110575 IoT term project).
One `docker compose` brings up the whole server side:

| Service | Image | Role |
|---------|-------|------|
| `mosquitto` | eclipse-mosquitto 2 | MQTT broker (port 1883, username/password) |
| `timescaledb` | timescale/timescaledb pg16 | time-series database (hypertables) |
| `backend` | this repo (FastAPI) | MQTT ingest, Decision Engine, REST API (port 8000), LINE |
| `ml` | `../nimbus-ml` | OpenCV cloud analyzer + Gemini AI service |

```
nimbus-gateway (Pi 5) ──MQTT──► mosquitto ◄──MQTT── nimbus-ml
        │ HTTP photo upload          │
        └──────────────► backend ◄───┘ ──► TimescaleDB
                            ▲
              nimbus-dashboard (REST polling)
```

See [docs/CONTRACT.md](docs/CONTRACT.md) for every MQTT topic and API.

## Run

```bash
git clone https://github.com/maipai01/nimbus-backend
git clone https://github.com/maipai01/nimbus-ml        # must sit next to nimbus-backend
cd nimbus-backend
cp .env.example .env   # fill in passwords + GEMINI_API_KEY
docker compose up -d --build
curl localhost:8000/api/health
```

## Decision Engine (`app/decision.py`)

Every 10 s and on every rain reading the backend computes a **Rain Risk Score (0–100)**:

| Component | Condition | Points |
|-----------|-----------|--------|
| MH-RD rain sensor | wet 3 readings in a row | = 100 (override) |
| Dark cloud (CV) | `dark_cloud_pct` > 40 | +20 |
| Cloud classifier (CV) | `rain_probability` × 20 | 0–20 |
| Light drop (BH1750) | lux −50 % in 10 min (daytime) | +15 |
| Humidity | RH ≥ 85 % and +5 % in 30 min | +15 |
| Pressure (BME280) | change ≥ 1 hPa in 1 h | +10 |
| Gust (MPU6050) | gust index ≥ 3 with roof open | +10 |
| AI (Gemini) | `final = 0.7 × rule + 0.3 × AI` | |

Risk ≥ 60 → LED warn + LINE warning (15-min cooldown) · Risk ≥ 75 or rain → `safe_close`
(manual mode: notify only) · reopen when risk < 30 three rounds in a row, only if the system closed it.
Every evaluation is stored in `decision_log` so the dashboard can explain *why*.

**Laundry dryness estimator:** `DryScore += VPD(T, RH) × Δt[min] × (1 + k_wind × g)`; dry when ≥ `DRY_K`.

## Tables
`sensor_data` (hypertable: time, gateway_id, source, metric, value) · `decision_log` · `inference` ·
`gateway_events` · `images` · `gateways`
