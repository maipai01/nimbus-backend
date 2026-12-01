"""Decision Engine: fuses sensors + CV + AI advice into a Rain Risk Score and drives the cover.

Rain Risk Score (0-100), see blueprint section 4.7:
  MH-RD wet N rounds in a row        -> 100 (override, close now)
  dark_cloud_pct > 40 (CV)           -> +20
  rain_probability x 20 (CV)         -> +0..20
  lux drop > 50% in 10 min (day)     -> +15
  RH >= 85% and +5% in 30 min        -> +15
  |pressure change| >= 1 hPa in 1 h  -> +10
  gust_index >= 3 (cover open)       -> +10
  final = 0.7 * rule + 0.3 * AI rain_risk (when fresh AI advice exists)
"""
import logging
import math
import threading
import time
from dataclasses import dataclass, field

from . import config, db, line, mqtt_bridge

log = logging.getLogger("decision")


@dataclass
class GwState:
    wet_rounds: int = 0
    low_rounds: int = 0
    last_warn_at: float = 0
    last_urgent_at: float = 0
    last_close_cmd_at: float = 0
    last_open_cmd_at: float = 0
    last_ai_request_at: float = 0
    last_ai_rule_risk: float = 0
    led_level: str = ""
    last_dry_ts: float = 0
    last: dict = field(default_factory=dict)  # last evaluation result (for the dashboard)


_states: dict[str, GwState] = {}
_lock = threading.RLock()


def state(gw: str) -> GwState:
    with _lock:
        return _states.setdefault(gw, GwState())


def _val(metrics: dict, *names):
    for n in names:
        if n in metrics and metrics[n]["value"] is not None:
            return float(metrics[n]["value"])
    return None


def compute(gw: str) -> dict:
    """Pure scoring step (no side effects except reading the DB)."""
    m = db.latest_metrics(gw, max_age_sec=600)
    st = state(gw)
    comps: dict[str, float] = {}

    temp = _val(m, "temperature", "dht22_temperature")
    rh = _val(m, "humidity", "dht22_humidity")
    pres = _val(m, "pressure")
    lux = _val(m, "lux")
    rain = _val(m, "rain")
    gust = _val(m, "gust_index")

    wet = st.wet_rounds >= config.RAIN_WET_ROUNDS

    inf = db.latest_inference(gw, config.INFERENCE_MAX_AGE_SEC)
    if inf:
        if (inf.get("dark_cloud_pct") or 0) > 40:
            comps["dark_cloud"] = 20
        if inf.get("rain_probability") is not None:
            comps["classifier"] = round(20 * float(inf["rain_probability"]), 1)

    lux_change_pct = None
    if lux is not None:
        lux_then = db.metric_avg(gw, "lux", 11 * 60, 9 * 60)
        if lux_then and lux_then > 100:
            lux_change_pct = (lux - lux_then) / lux_then * 100
            if lux_change_pct <= -50:
                comps["lux_drop"] = 15

    rh_change = None
    if rh is not None:
        rh_then = db.metric_avg(gw, "humidity", 31 * 60, 29 * 60) or db.metric_avg(gw, "dht22_humidity", 31 * 60, 29 * 60)
        if rh_then is not None:
            rh_change = rh - rh_then
            if rh >= 85 and rh_change >= 5:
                comps["humidity"] = 15

    p_change = None
    if pres is not None:
        p_then = db.metric_avg(gw, "pressure", 65 * 60, 55 * 60)
        if p_then is not None:
            p_change = pres - p_then
            if abs(p_change) >= 1.0:
                comps["pressure"] = 10

    gw_row = db.get_gateway(gw) or {}
    if gust is not None and gust >= 3 and gw_row.get("cover_state") == "open":
        comps["gust"] = 10

    rule_risk = min(100.0, sum(comps.values()))
    ai_risk = None
    ai = (inf or {}).get("ai") or None
    if ai and ai.get("rain_risk") is not None:
        ai_risk = float(ai["rain_risk"])
    risk = rule_risk if ai_risk is None else (1 - config.AI_WEIGHT) * rule_risk + config.AI_WEIGHT * ai_risk
    if wet:
        comps["rain_sensor"] = 100
        risk = 100.0

    summary = {
        "temperature": temp, "humidity": rh, "pressure": pres, "lux": lux,
        "rain": rain, "gust_index": gust,
        "humidity_change_30m": None if rh_change is None else round(rh_change, 1),
        "lux_change_10m_pct": None if lux_change_pct is None else round(lux_change_pct, 1),
        "pressure_change_1h": None if p_change is None else round(p_change, 2),
        "laundry_active": bool(gw_row.get("laundry_started_at")),
        "cover": gw_row.get("cover_state"),
    }
    return {"risk": round(risk, 1), "rule_risk": round(rule_risk, 1), "ai_risk": ai_risk,
            "components": comps, "wet": wet, "summary": summary, "inference": inf, "gateway": gw_row}


def _laundry_text(res: dict) -> str:
    inf = res.get("inference") or {}
    n = inf.get("laundry_count")
    if n:
        return f"มีผ้าตากอยู่ {n} ชิ้น"
    if res["summary"].get("laundry_active") or ((inf.get("ai") or {}).get("laundry_visible")):
        return "มีผ้าตากอยู่"
    return ""


def _ai_message(res: dict) -> str | None:
    ai = (res.get("inference") or {}).get("ai") or {}
    return ai.get("line_message_th")


def evaluate(gw: str, reason: str = "tick") -> dict:
    with _lock:
        st = state(gw)
        if reason == "sensors":
            m = db.latest_metrics(gw, max_age_sec=60)
            if _val(m, "rain") == 1:
                st.wet_rounds += 1
            else:
                st.wet_rounds = 0

        res = compute(gw)
        gw_row = res["gateway"]
        mode = gw_row.get("mode", "auto")
        cover = gw_row.get("cover_state", "unknown")
        risk, wet = res["risk"], res["wet"]
        now = time.time()
        action, source, why = "none", ("rain" if wet else ("ai" if res["ai_risk"] is not None else "rule")), ""
        image_id = (res.get("inference") or {}).get("image_id")
        laundry = _laundry_text(res)

        # ---- LED level ----
        if wet or risk >= config.RISK_CLOSE:
            level = "danger"
        elif risk >= config.RISK_WARN:
            level = "warn"
        else:
            level = "manual" if mode == "manual" else "safe"
        if level != st.led_level:
            st.led_level = level
            mqtt_bridge.send_actuator(gw, "led", level, f"risk={risk}")

        # ---- close / warn ----
        if wet or risk >= config.RISK_CLOSE:
            st.low_rounds = 0
            why = "ฝนตกแล้ว (เซนเซอร์ฝนเปียก)" if wet else f"Rain risk {risk:.0f} ≥ {config.RISK_CLOSE:.0f}"
            if mode == "auto":
                if cover not in ("closed", "moving") and now - st.last_close_cmd_at > 60:
                    st.last_close_cmd_at = now
                    mqtt_bridge.send_actuator(gw, "cover", "safe_close", why)
                    db.touch_gateway(gw, closed_by_system=True)
                    action = "close"
                    msg = _ai_message(res) or f"☔ {why} — ระบบกำลังหุบราวตากผ้าให้"
                    line.push(f"{msg}\n{laundry}".strip(), image_id)
            elif now - st.last_urgent_at > config.WARN_COOLDOWN_SEC:
                st.last_urgent_at = now
                action = "notify"
                line.push(f"⚠️ โหมด Manual: {why} {laundry} — กรุณาเก็บผ้า หรือหุบราว".strip(), image_id)
        elif risk >= config.RISK_WARN:
            st.low_rounds = 0
            if now - st.last_warn_at > config.WARN_COOLDOWN_SEC:
                st.last_warn_at = now
                action = "warn"
                why = f"Rain risk {risk:.0f} ≥ {config.RISK_WARN:.0f}"
                msg = _ai_message(res) or f"🌥️ ฝนอาจจะตกเร็ว ๆ นี้ (risk {risk:.0f})"
                line.push(f"{msg}\n{laundry}".strip(), image_id)
        else:
            st.low_rounds = st.low_rounds + 1 if risk < config.RISK_REOPEN else 0
            if (st.low_rounds >= config.REOPEN_ROUNDS and mode == "auto" and cover == "closed"
                    and gw_row.get("closed_by_system") and now - st.last_open_cmd_at > 60):
                st.last_open_cmd_at = now
                mqtt_bridge.send_actuator(gw, "cover", "open", f"risk={risk} < {config.RISK_REOPEN}")
                db.touch_gateway(gw, closed_by_system=False)
                action, why = "open", f"ปลอดภัยแล้ว: risk < {config.RISK_REOPEN:.0f} ติดกัน {st.low_rounds} รอบ"
                line.push("☀️ ฝนหยุดแล้ว กางราวตากผ้าให้อีกครั้ง")

        decision = {"risk": risk, "rule_risk": res["rule_risk"], "ai_risk": res["ai_risk"],
                    "components": res["components"], "action": action, "source": source, "reason": why}
        db.insert_decision(gw, decision)
        st.last = {**decision, "level": level, "summary": res["summary"], "time": now}
        return res


def ai_usage_today(gw: str) -> dict:
    r = db.q1("""SELECT count(*) AS calls, coalesce(sum((ai->'tokens'->>'total')::int), 0) AS tokens
                 FROM inference WHERE gateway_id = %s AND ai IS NOT NULL
                 AND time >= date_trunc('day', now() AT TIME ZONE 'Asia/Bangkok') AT TIME ZONE 'Asia/Bangkok'""",
              (gw,))
    return {"calls": int(r["calls"]), "tokens": int(r["tokens"]), "limit": config.AI_DAILY_LIMIT}


def should_call_ai(gw: str, rule_risk: float) -> tuple[bool, str]:
    st = state(gw)
    now = time.time()
    since = now - st.last_ai_request_at
    if ai_usage_today(gw)["calls"] >= config.AI_DAILY_LIMIT:
        return False, "daily_limit"
    if since < config.AI_MIN_INTERVAL_SEC:
        return False, "min_interval"
    if rule_risk >= config.AI_MIN_RULE_RISK:
        return True, "risky"
    if abs(rule_risk - st.last_ai_rule_risk) >= config.AI_CHANGE_RISK:
        return True, "risk_changed"
    if since >= config.AI_PERIOD_SEC:
        return True, "periodic"
    return False, "calm"


def build_ml_request(gw: str, image_id: int, image_url: str) -> dict:
    res = compute(gw)
    st = state(gw)
    call_ai, why = should_call_ai(gw, res["rule_risk"])
    if call_ai:
        st.last_ai_request_at = time.time()
        st.last_ai_rule_risk = res["rule_risk"]
    log.info("ML request image %s: call_ai=%s (%s)", image_id, call_ai, why)
    summary = {k: v for k, v in res["summary"].items() if v is not None}
    return {"image_id": image_id, "gateway_id": gw, "image_url": image_url, "rule_risk": res["rule_risk"],
            "call_ai": call_ai, "ai_reason": why, "sensor_summary": summary}


# ---------------- laundry dryness estimator ----------------

def vpd_kpa(t_c: float, rh: float) -> float:
    es = 0.6108 * math.exp(17.27 * t_c / (t_c + 237.3))
    return max(0.0, es * (1 - rh / 100))


def update_dryness(gw: str, gw_row: dict) -> None:
    st = state(gw)
    now = time.time()
    if not gw_row.get("laundry_started_at"):
        st.last_dry_ts = 0
        return
    if st.last_dry_ts == 0:
        st.last_dry_ts = now
        return
    dt_min = (now - st.last_dry_ts) / 60
    st.last_dry_ts = now
    if gw_row.get("cover_state") == "closed":
        return  # no drying progress while the roof is closed
    m = db.latest_metrics(gw, max_age_sec=600)
    t = _val(m, "temperature", "dht22_temperature")
    rh = _val(m, "humidity", "dht22_humidity")
    if t is None or rh is None:
        return
    gust = _val(m, "gust_index") or 1.0
    g = min(1.0, max(0.0, (gust - 1) / (config.DRY_G_HIGH - 1)))
    score = (gw_row.get("dry_score") or 0) + vpd_kpa(t, rh) * dt_min * (1 + config.DRY_K_WIND * g)
    db.touch_gateway(gw, dry_score=score)
    if score >= config.DRY_K and not gw_row.get("dry_notified"):
        db.touch_gateway(gw, dry_notified=True)
        db.insert_event(gw, db.ts(None), "laundry_dry", {"dry_score": round(score, 1)})
        line.push("👕 ผ้าน่าจะแห้งแล้ว เก็บได้เลย")


def laundry_status(gw_row: dict) -> dict | None:
    if not gw_row.get("laundry_started_at"):
        return None
    m = db.latest_metrics(gw_row["gateway_id"], max_age_sec=600)
    t = _val(m, "temperature", "dht22_temperature")
    rh = _val(m, "humidity", "dht22_humidity")
    score = gw_row.get("dry_score") or 0
    rate = vpd_kpa(t, rh) if t is not None and rh is not None else None
    eta = None
    if rate and rate > 0.01:
        eta = max(0.0, (config.DRY_K - score) / rate)
    return {"started_at": gw_row["laundry_started_at"].timestamp(), "dry_score": round(score, 1),
            "k": config.DRY_K, "progress": min(1.0, score / config.DRY_K), "vpd_kpa": rate,
            "eta_minutes": None if eta is None else round(eta), "dry": score >= config.DRY_K}


# ---------------- background loop ----------------

def _loop(stop: threading.Event):
    while not stop.wait(config.EVAL_INTERVAL_SEC):
        try:
            for gw_row in db.q("SELECT * FROM gateways WHERE last_seen > now() - interval '5 minutes'"):
                gw = gw_row["gateway_id"]
                update_dryness(gw, gw_row)
                evaluate(gw, "tick")
        except Exception:
            log.exception("decision loop error")


_stop = threading.Event()


def start():
    mqtt_bridge.on_change(lambda gw, reason: evaluate(gw, "sensors" if reason == "sensors" else reason))
    threading.Thread(target=_loop, args=(_stop,), daemon=True, name="decision").start()


def stop():
    _stop.set()
