import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from . import config

log = logging.getLogger("db")

pool = ConnectionPool(config.DATABASE_URL, min_size=1, max_size=10, open=False,
                      kwargs={"autocommit": True, "row_factory": dict_row})


def init(retries: int = 30) -> None:
    pool.open()
    sql = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
    for attempt in range(retries):
        try:
            with pool.connection() as conn:
                conn.execute(sql)
            log.info("database schema ready")
            return
        except Exception as e:  # database still starting
            log.warning("db not ready (%s), retry %d", e, attempt + 1)
            time.sleep(2)
    raise RuntimeError("database not reachable")


def ts(value) -> datetime:
    """UNIX seconds (or None = now) -> aware datetime."""
    if value is None:
        return datetime.now(timezone.utc)
    return datetime.fromtimestamp(float(value), tz=timezone.utc)


def q(sql: str, params=None) -> list[dict]:
    with pool.connection() as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


def q1(sql: str, params=None) -> dict | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def j(value) -> Jsonb:
    return Jsonb(json.loads(json.dumps(value, default=str)))


# ---------- writes ----------

def ensure_gateway(gw: str) -> None:
    q("INSERT INTO gateways (gateway_id, name) VALUES (%s, %s) ON CONFLICT DO NOTHING", (gw, f"Gateway {gw[-4:]}"))


def insert_metrics(gw: str, source: str, t: datetime, metrics: dict) -> int:
    rows = [(t, gw, source, k, float(v)) for k, v in metrics.items()
            if isinstance(v, (int, float, bool)) and v is not None]
    if not rows:
        return 0
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO sensor_data (time, gateway_id, source, metric, value) VALUES (%s,%s,%s,%s,%s)", rows)
    return len(rows)


def touch_gateway(gw: str, **fields) -> None:
    ensure_gateway(gw)
    if not fields:
        return
    cols = ", ".join(f"{k} = %s" for k in fields)
    q(f"UPDATE gateways SET {cols} WHERE gateway_id = %s", (*fields.values(), gw))


def insert_event(gw: str, t: datetime, event_type: str, detail) -> None:
    q("INSERT INTO gateway_events (time, gateway_id, event_type, detail) VALUES (%s,%s,%s,%s)",
      (t, gw, event_type, j(detail or {})))


def insert_decision(gw: str, d: dict) -> None:
    q("""INSERT INTO decision_log (time, gateway_id, risk_score, rule_risk, ai_risk, components, action, source, reason)
         VALUES (now(), %s, %s, %s, %s, %s, %s, %s, %s)""",
      (gw, d["risk"], d["rule_risk"], d.get("ai_risk"), j(d["components"]), d["action"], d["source"], d.get("reason")))


def insert_inference(gw: str, msg: dict) -> None:
    cv = msg.get("cv") or {}
    q("""INSERT INTO inference (time, gateway_id, image_id, weather_label, rain_probability, cloud_cover_pct,
                                dark_cloud_pct, sky_brightness, darkening_rate, laundry_count, latency_ms, ai)
         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
      (ts(msg.get("ts")), gw, msg.get("image_id"), cv.get("weather_label"), cv.get("rain_probability"),
       cv.get("cloud_cover_pct"), cv.get("dark_cloud_pct"), cv.get("sky_brightness"), cv.get("darkening_rate"),
       cv.get("laundry_count"), j(msg.get("latency_ms") or {}),
       j(msg["ai"]) if msg.get("ai") else None))


# ---------- reads used by the decision engine ----------

def latest_metrics(gw: str, max_age_sec: int = 600) -> dict:
    rows = q("""SELECT DISTINCT ON (metric) metric, value, source, time FROM sensor_data
                WHERE gateway_id = %s AND time > now() - make_interval(secs => %s)
                ORDER BY metric, time DESC""", (gw, max_age_sec))
    return {r["metric"]: r for r in rows}


def metric_avg(gw: str, metric: str, ago_from_sec: int, ago_to_sec: int) -> float | None:
    """Average of a metric in the window [now-ago_from, now-ago_to]."""
    r = q1("""SELECT avg(value) AS v FROM sensor_data WHERE gateway_id = %s AND metric = %s
              AND time BETWEEN now() - make_interval(secs => %s) AND now() - make_interval(secs => %s)""",
           (gw, metric, ago_from_sec, ago_to_sec))
    return r["v"] if r else None


def latest_inference(gw: str, max_age_sec: int) -> dict | None:
    return q1("""SELECT * FROM inference WHERE gateway_id = %s AND time > now() - make_interval(secs => %s)
                 ORDER BY time DESC LIMIT 1""", (gw, max_age_sec))


def get_gateway(gw: str) -> dict | None:
    return q1("SELECT * FROM gateways WHERE gateway_id = %s", (gw,))
