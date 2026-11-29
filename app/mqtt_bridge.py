"""MQTT side of the backend: subscribes to every device/ML topic and publishes commands."""
import itertools
import json
import logging
import time

import paho.mqtt.client as mqtt

from . import config, db

log = logging.getLogger("mqtt")

_client: mqtt.Client | None = None
_cmd_seq = itertools.count(1)
_on_change = []  # callbacks(gw, reason) -> used by the decision engine


def on_change(cb):
    _on_change.append(cb)


def _notify(gw: str, reason: str):
    for cb in _on_change:
        try:
            cb(gw, reason)
        except Exception:
            log.exception("on_change callback failed")


# ---------------- handlers ----------------

def _h_telemetry(parts, msg):
    # nimbus/node/{node}/telemetry
    node = parts[2]
    gw = msg.get("gateway_id")
    if not gw:
        return
    db.ensure_gateway(gw)
    n = db.insert_metrics(gw, node, db.ts(msg.get("ts")), msg.get("metrics") or {})
    db.touch_gateway(gw, last_seen=db.ts(None), online=True)
    log.debug("telemetry %s/%s: %d metrics", gw, node, n)


def _h_sensors(parts, msg):
    gw = parts[2]
    metrics = msg.get("metrics") or {}
    db.insert_metrics(gw, "gateway", db.ts(msg.get("ts")), metrics)
    fields = {"last_seen": db.ts(None), "online": True}
    cover = (msg.get("state") or {}).get("cover")
    if cover:
        fields["cover_state"] = cover
    db.touch_gateway(gw, **fields)
    if "rain" in metrics:
        _notify(gw, "sensors")


def _h_status(parts, msg):
    gw = parts[2]
    online = bool(msg.get("online"))
    db.touch_gateway(gw, online=online, ip=msg.get("ip"), last_seen=db.ts(None))
    db.insert_event(gw, db.ts(msg.get("ts")), "online" if online else "offline", msg)


def _h_event(parts, msg):
    gw = parts[2]
    etype = msg.get("type", "unknown")
    db.ensure_gateway(gw)
    db.insert_event(gw, db.ts(msg.get("ts")), etype, msg.get("detail"))
    if etype == "laundry_start":
        db.touch_gateway(gw, laundry_started_at=db.ts(None), dry_score=0, dry_notified=False)
    elif etype == "laundry_stop":
        db.touch_gateway(gw, laundry_started_at=None)
    elif etype == "offline_close":
        db.touch_gateway(gw, cover_state="closed", closed_by_system=True)
    _notify(gw, f"event:{etype}")


def _h_ack(parts, msg):
    gw = parts[2]
    db.insert_event(gw, db.ts(msg.get("ts")), "ack", msg)
    if msg.get("target") == "cover":
        if msg.get("success"):
            state = "closed" if msg.get("action") == "safe_close" else "open"
        else:
            state = "unknown"
        db.touch_gateway(gw, cover_state=state)


def _h_inference(parts, msg):
    gw = parts[2]
    db.insert_inference(gw, msg)
    _notify(gw, "inference")


ROUTES = {
    ("nimbus", "node", "telemetry"): _h_telemetry,
    ("nimbus", "gateway", "sensors"): _h_sensors,
    ("nimbus", "gateway", "status"): _h_status,
    ("nimbus", "gateway", "event"): _h_event,
    ("nimbus", "gateway", "ack"): _h_ack,
    ("nimbus", "ai", "inference"): _h_inference,
}


def _on_connect(client, userdata, flags, reason_code, properties=None):
    log.info("connected to broker (%s)", reason_code)
    for topic in ("nimbus/node/+/telemetry", "nimbus/gateway/+/sensors", "nimbus/gateway/+/status",
                  "nimbus/gateway/+/event", "nimbus/gateway/+/ack", "nimbus/ai/+/inference"):
        client.subscribe(topic, qos=1)


def _on_message(client, userdata, m):
    parts = m.topic.split("/")
    if len(parts) != 4:
        return
    handler = ROUTES.get((parts[0], parts[1], parts[3]))
    if not handler:
        return
    try:
        payload = json.loads(m.payload.decode("utf-8") or "{}")
        if m.retain and parts[3] == "status":
            # replayed retained presence after a backend restart: update state, don't log a new event
            db.touch_gateway(parts[2], online=bool(payload.get("online")), ip=payload.get("ip"))
            return
        handler(parts, payload)
    except Exception:
        log.exception("failed to handle %s", m.topic)


def start():
    global _client
    _client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"nimbus-backend-{int(time.time())}")
    if config.MQTT_USERNAME:
        _client.username_pw_set(config.MQTT_USERNAME, config.MQTT_PASSWORD)
    _client.on_connect = _on_connect
    _client.on_message = _on_message
    _client.reconnect_delay_set(1, 30)
    _client.connect_async(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
    _client.loop_start()


def stop():
    if _client:
        _client.loop_stop()
        _client.disconnect()


def publish(topic: str, payload: dict, qos: int = 1, retain: bool = False):
    if not _client:
        raise RuntimeError("mqtt not started")
    _client.publish(topic, json.dumps(payload), qos=qos, retain=retain)
    log.info("-> %s %s", topic, payload)


def send_actuator(gw: str, target: str, action: str, reason: str = "") -> str:
    cmd_id = f"c-{int(time.time())}-{next(_cmd_seq)}"
    publish(f"nimbus/gateway/{gw}/actuator",
            {"cmd_id": cmd_id, "target": target, "action": action, "reason": reason, "ts": time.time()})
    return cmd_id


def request_ml(gw: str, payload: dict):
    publish(f"nimbus/ml/{gw}/request", payload)
