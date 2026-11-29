import os


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


DATABASE_URL = _env("DATABASE_URL", "postgresql://nimbus:nimbus@localhost:5432/nimbus")

MQTT_HOST = _env("MQTT_HOST", "localhost")
MQTT_PORT = int(_env("MQTT_PORT", "1883"))
MQTT_USERNAME = _env("MQTT_USERNAME", "")
MQTT_PASSWORD = _env("MQTT_PASSWORD", "")

# Shared secret for device -> backend HTTP calls (gateway image upload, ML annotated upload)
DEVICE_API_KEY = _env("DEVICE_API_KEY", "change-me")
# Password for dashboard control buttons (mode / cover / capture / laundry). Empty = no password.
DASHBOARD_KEY = _env("DASHBOARD_KEY", "")
# Built dashboard (nimbus-dashboard/build) served at "/" so one URL serves web + API
DASHBOARD_DIR = _env("DASHBOARD_DIR", "")

IMAGE_DIR = _env("IMAGE_DIR", "./data/images")
# URL the ML service uses to download images (inside docker: http://backend:8000)
INTERNAL_BASE_URL = _env("INTERNAL_BASE_URL", "http://backend:8000")
# Public HTTPS URL of this backend (needed for LINE image messages). Leave empty if none.
PUBLIC_BASE_URL = _env("PUBLIC_BASE_URL", "")

# LINE Messaging API (optional, P1)
LINE_CHANNEL_TOKEN = _env("LINE_CHANNEL_TOKEN", "")
LINE_TO = _env("LINE_TO", "")  # user id / group id to push to

# Decision engine tuning
RISK_WARN = float(_env("RISK_WARN", "60"))
RISK_CLOSE = float(_env("RISK_CLOSE", "75"))
RISK_REOPEN = float(_env("RISK_REOPEN", "30"))
REOPEN_ROUNDS = int(_env("REOPEN_ROUNDS", "3"))
RAIN_WET_ROUNDS = int(_env("RAIN_WET_ROUNDS", "3"))
AI_WEIGHT = float(_env("AI_WEIGHT", "0.3"))
# AI (Gemini) call budget — keeps the free tier alive all day:
#   never more than AI_DAILY_LIMIT calls/day, never closer than AI_MIN_INTERVAL_SEC apart;
#   call when rule risk >= AI_MIN_RULE_RISK, when rule risk moved >= AI_CHANGE_RISK since the last call,
#   or at least every AI_PERIOD_SEC while calm.  Worst case 288/day, calm day ~48/day.
AI_MIN_RULE_RISK = float(_env("AI_MIN_RULE_RISK", "40"))
AI_PERIOD_SEC = int(_env("AI_PERIOD_SEC", "1800"))
AI_MIN_INTERVAL_SEC = int(_env("AI_MIN_INTERVAL_SEC", "300"))
AI_CHANGE_RISK = float(_env("AI_CHANGE_RISK", "15"))
AI_DAILY_LIMIT = int(_env("AI_DAILY_LIMIT", "300"))
WARN_COOLDOWN_SEC = int(_env("WARN_COOLDOWN_SEC", "900"))
EVAL_INTERVAL_SEC = int(_env("EVAL_INTERVAL_SEC", "10"))
INFERENCE_MAX_AGE_SEC = int(_env("INFERENCE_MAX_AGE_SEC", "900"))

# Laundry dryness estimator: DryScore += VPD[kPa] * dt[min] * (1 + K_WIND * g)
DRY_K = float(_env("DRY_K", "120"))
DRY_K_WIND = float(_env("DRY_K_WIND", "0"))
DRY_G_HIGH = float(_env("DRY_G_HIGH", "4"))
