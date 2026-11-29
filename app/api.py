import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config, db, decision, mqtt_bridge

router = APIRouter(prefix="/api")

RANGES = {  # range -> (lookback, bucket)
    "15m": ("15 minutes", "10 seconds"),
    "1h": ("1 hour", "1 minute"),
    "6h": ("6 hours", "5 minutes"),
    "24h": ("24 hours", "15 minutes"),
    "7d": ("7 days", "1 hour"),
}


def _epoch(v):
    return v.timestamp() if isinstance(v, datetime) else v


def _clean(row: dict | None) -> dict | None:
    if row is None:
        return None
    return {k: _epoch(v) for k, v in row.items()}


def _check_key(key: str | None):
    if key != config.DEVICE_API_KEY:
        raise HTTPException(401, "invalid api key")


def _check_dashboard(key: str | None):
    if config.DASHBOARD_KEY and key != config.DASHBOARD_KEY:
        raise HTTPException(401, "dashboard password required")


@router.get("/auth/check")
def auth_check(x_dashboard_key: str | None = Header(None)):
    _check_dashboard(x_dashboard_key)
    return {"ok": True, "required": bool(config.DASHBOARD_KEY)}


def _gateway_or_404(gw: str) -> dict:
    row = db.get_gateway(gw)
    if not row:
        raise HTTPException(404, "gateway not found")
    return row


def _image_urls(image_id: int | None, has_annotated: bool) -> dict | None:
    if not image_id:
        return None
    return {"id": image_id, "url": f"/api/images/{image_id}",
            "annotated_url": f"/api/images/{image_id}?annotated=1" if has_annotated else None}


@router.get("/health")
def health():
    db.q1("SELECT 1 AS ok")
    return {"ok": True, "time": time.time()}


@router.get("/gateways")
def gateways():
    rows = db.q("SELECT * FROM gateways ORDER BY last_seen DESC NULLS LAST")
    now = time.time()
    out = []
    for r in rows:
        c = _clean(r)
        c["online"] = bool(r["online"] and r["last_seen"] and now - r["last_seen"].timestamp() < 90)
        out.append(c)
    return out


@router.get("/gateways/{gw}/overview")
def overview(gw: str):
    row = _gateway_or_404(gw)
    metrics = db.latest_metrics(gw, max_age_sec=86400)
    inf = db.q1("SELECT * FROM inference WHERE gateway_id = %s ORDER BY time DESC LIMIT 1", (gw,))
    img = db.q1("SELECT * FROM images WHERE gateway_id = %s ORDER BY time DESC LIMIT 1", (gw,))
    last_dec = db.q1("SELECT * FROM decision_log WHERE gateway_id = %s ORDER BY time DESC LIMIT 1", (gw,))
    st = decision.state(gw)
    now = time.time()
    g = _clean(row)
    g["online"] = bool(row["online"] and row["last_seen"] and now - row["last_seen"].timestamp() < 90)
    return {
        "gateway": g,
        "metrics": {k: {"value": v["value"], "time": v["time"].timestamp(), "source": v["source"]}
                    for k, v in metrics.items()},
        "decision": _clean(last_dec),
        "led_level": st.led_level or None,
        "inference": _clean(inf),
        "image": (_image_urls(img["id"], bool(img["annotated_path"])) | {"time": img["time"].timestamp()}) if img else None,
        "laundry": decision.laundry_status(row),
        "ai_usage": decision.ai_usage_today(gw),
        "thresholds": {"warn": config.RISK_WARN, "close": config.RISK_CLOSE, "reopen": config.RISK_REOPEN},
    }


def _window(range_: str, start: float | None, end: float | None):
    lookback, bucket = RANGES.get(range_, RANGES["6h"])
    if start:
        t0 = datetime.fromtimestamp(start, tz=timezone.utc)
        t1 = datetime.fromtimestamp(end, tz=timezone.utc) if end else datetime.now(timezone.utc)
        span = (t1 - t0).total_seconds()
        bucket = "10 seconds" if span <= 1800 else "1 minute" if span <= 7200 else "5 minutes" if span <= 43200 \
            else "15 minutes" if span <= 172800 else "1 hour"
        return t0, t1, bucket
    r = db.q1(f"SELECT now() - interval '{lookback}' AS t0, now() AS t1")
    return r["t0"], r["t1"], bucket


@router.get("/gateways/{gw}/history")
def history(gw: str, metrics: str = Query("temperature,humidity,pressure,lux"), range: str = "6h",
            start: float | None = None, end: float | None = None):
    names = [m.strip() for m in metrics.split(",") if m.strip()]
    t0, t1, bucket = _window(range, start, end)
    rows = db.q("""SELECT time_bucket(%s::interval, time) AS t, metric,
                          avg(value) AS avg, min(value) AS min, max(value) AS max
                   FROM sensor_data WHERE gateway_id = %s AND metric = ANY(%s) AND time BETWEEN %s AND %s
                   GROUP BY t, metric ORDER BY t""", (bucket, gw, names, t0, t1))
    series = {n: [] for n in names}
    for r in rows:
        series[r["metric"]].append({"t": r["t"].timestamp(), "avg": r["avg"], "min": r["min"], "max": r["max"]})
    return {"bucket": bucket, "start": t0.timestamp(), "end": t1.timestamp(), "series": series}


@router.get("/gateways/{gw}/risk-history")
def risk_history(gw: str, range: str = "6h", start: float | None = None, end: float | None = None):
    t0, t1, bucket = _window(range, start, end)
    risk = db.q("""SELECT time_bucket(%s::interval, time) AS t, avg(risk_score) AS risk, max(risk_score) AS risk_max,
                          avg(rule_risk) AS rule_risk, avg(ai_risk) AS ai_risk
                   FROM decision_log WHERE gateway_id = %s AND time BETWEEN %s AND %s GROUP BY t ORDER BY t""",
                (bucket, gw, t0, t1))
    rain = db.q("""SELECT time_bucket(%s::interval, time) AS t, max(value) AS rain FROM sensor_data
                   WHERE gateway_id = %s AND metric = 'rain' AND time BETWEEN %s AND %s GROUP BY t ORDER BY t""",
                (bucket, gw, t0, t1))
    actions = db.q("""SELECT time, action, risk_score, reason FROM decision_log
                      WHERE gateway_id = %s AND action <> 'none' AND time BETWEEN %s AND %s ORDER BY time""",
                   (gw, t0, t1))
    return {"bucket": bucket, "risk": [_clean(r) for r in risk], "rain": [_clean(r) for r in rain],
            "actions": [_clean(r) for r in actions]}


@router.get("/gateways/{gw}/timeline")
def timeline(gw: str, limit: int = 50):
    rows = db.q("""
        (SELECT time, 'decision' AS kind, action AS type, jsonb_build_object('risk', risk_score, 'reason', reason,
                'source', source, 'components', components) AS detail
         FROM decision_log WHERE gateway_id = %s AND action <> 'none' ORDER BY time DESC LIMIT %s)
        UNION ALL
        (SELECT time, 'event' AS kind, event_type AS type, detail FROM gateway_events
         WHERE gateway_id = %s ORDER BY time DESC LIMIT %s)
        ORDER BY time DESC LIMIT %s""", (gw, limit, gw, limit, limit))
    return [_clean(r) for r in rows]


@router.get("/gateways/{gw}/images/latest")
def latest_image(gw: str):
    img = db.q1("SELECT * FROM images WHERE gateway_id = %s ORDER BY time DESC LIMIT 1", (gw,))
    if not img:
        raise HTTPException(404, "no image yet")
    return _image_urls(img["id"], bool(img["annotated_path"])) | {"time": img["time"].timestamp()}


@router.get("/images/{image_id}")
def get_image(image_id: int, annotated: bool = False):
    img = db.q1("SELECT * FROM images WHERE id = %s", (image_id,))
    if not img:
        raise HTTPException(404, "image not found")
    path = img["annotated_path"] if annotated and img["annotated_path"] else img["path"]
    if not Path(path).exists():
        raise HTTPException(404, "file missing")
    return FileResponse(path, media_type="image/jpeg")


@router.post("/images/upload")
def upload_image(file: UploadFile = File(...), gateway_id: str = Form(...),
                 x_api_key: str | None = Header(None)):
    _check_key(x_api_key)
    db.ensure_gateway(gateway_id)
    folder = Path(config.IMAGE_DIR) / gateway_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{int(time.time() * 1000)}.jpg"
    path.write_bytes(file.file.read())
    img = db.q1("INSERT INTO images (gateway_id, path) VALUES (%s, %s) RETURNING id", (gateway_id, str(path)))
    req = decision.build_ml_request(gateway_id, img["id"], f"{config.INTERNAL_BASE_URL}/api/images/{img['id']}")
    mqtt_bridge.request_ml(gateway_id, req)
    return {"image_id": img["id"], "call_ai": req["call_ai"], "rule_risk": req["rule_risk"]}


@router.post("/images/{image_id}/annotated")
def upload_annotated(image_id: int, file: UploadFile = File(...), x_api_key: str | None = Header(None)):
    _check_key(x_api_key)
    img = db.q1("SELECT * FROM images WHERE id = %s", (image_id,))
    if not img:
        raise HTTPException(404, "image not found")
    p = Path(img["path"])
    ann = p.with_name(p.stem + "_annotated.jpg")
    ann.write_bytes(file.file.read())
    db.q("UPDATE images SET annotated_path = %s WHERE id = %s", (str(ann), image_id))
    return {"ok": True}


class ModeBody(BaseModel):
    mode: str


class CoverBody(BaseModel):
    action: str


@router.post("/gateways/{gw}/mode")
def set_mode(gw: str, body: ModeBody, x_dashboard_key: str | None = Header(None)):
    _check_dashboard(x_dashboard_key)
    _gateway_or_404(gw)
    if body.mode not in ("auto", "manual"):
        raise HTTPException(400, "mode must be auto or manual")
    db.touch_gateway(gw, mode=body.mode)
    db.insert_event(gw, db.ts(None), "mode", {"mode": body.mode, "by": "dashboard"})
    decision.state(gw).led_level = ""  # force LED refresh on next evaluation
    return {"mode": body.mode}


@router.post("/gateways/{gw}/cover")
def control_cover(gw: str, body: CoverBody, x_dashboard_key: str | None = Header(None)):
    _check_dashboard(x_dashboard_key)
    _gateway_or_404(gw)
    if body.action not in ("open", "close"):
        raise HTTPException(400, "action must be open or close")
    action = "safe_close" if body.action == "close" else "open"
    cmd_id = mqtt_bridge.send_actuator(gw, "cover", action, "manual from dashboard")
    db.touch_gateway(gw, closed_by_system=False)
    db.insert_decision(gw, {"risk": 0, "rule_risk": 0, "ai_risk": None, "components": {},
                            "action": body.action, "source": "manual", "reason": "ผู้ใช้สั่งจาก Dashboard"})
    return {"cmd_id": cmd_id}


@router.post("/gateways/{gw}/capture")
def capture(gw: str, x_dashboard_key: str | None = Header(None)):
    _check_dashboard(x_dashboard_key)
    _gateway_or_404(gw)
    return {"cmd_id": mqtt_bridge.send_actuator(gw, "camera", "capture", "dashboard")}


@router.post("/gateways/{gw}/laundry/start")
def laundry_start(gw: str, x_dashboard_key: str | None = Header(None)):
    _check_dashboard(x_dashboard_key)
    _gateway_or_404(gw)
    db.touch_gateway(gw, laundry_started_at=db.ts(None), dry_score=0, dry_notified=False)
    db.insert_event(gw, db.ts(None), "laundry_start", {"by": "dashboard"})
    return {"ok": True}


@router.post("/gateways/{gw}/laundry/stop")
def laundry_stop(gw: str, x_dashboard_key: str | None = Header(None)):
    _check_dashboard(x_dashboard_key)
    _gateway_or_404(gw)
    db.touch_gateway(gw, laundry_started_at=None)
    db.insert_event(gw, db.ts(None), "laundry_stop", {"by": "dashboard"})
    return {"ok": True}
