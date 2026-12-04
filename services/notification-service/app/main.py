"""notification-service: consumes events (transfer.completed, user.login) from RabbitMQ and records
notifications in its own database (notification-db) plus an append-only file log.

* Durable queue: if this service is down, RabbitMQ keeps the events and they are processed on restart.
* Idempotent consumer: (event_id, user_id) is unique, so a redelivered event is not recorded twice.
* Manual ack only after the DB commit (at-least-once delivery)."""
import json
import os
import threading
import time
import uuid
from typing import Optional

from fastapi import Depends, Query
from sqlalchemy import Column, DateTime, MetaData, String, Table, Text, UniqueConstraint, insert, select
from sqlalchemy.exc import IntegrityError

from app.common import (
    EVENTS_EXCHANGE, RABBITMQ_URL, CurrentUser, correlation_id_var, create_app, db_ping,
    get_current_user, health_response, init_db, log_event, make_engine, require_admin, utcnow,
)

DATABASE_URL = os.environ["DATABASE_URL"]
QUEUE = os.getenv("NOTIFICATION_QUEUE", "notification-service.events")
BINDINGS = ["transfer.completed", "user.login"]
FILE_LOG = os.getenv("NOTIFICATION_FILE_LOG", "/data/notifications.log")

engine = make_engine(DATABASE_URL)
metadata = MetaData()
notifications = Table(
    "notifications", metadata,
    Column("id", String(36), primary_key=True),
    Column("event_id", String(64), nullable=False),
    Column("event_type", String(40), nullable=False, index=True),
    Column("user_id", String(36), nullable=False, index=True),
    Column("channel", String(20), nullable=False),
    Column("message", String(500), nullable=False),
    Column("payload", Text, nullable=False),
    Column("correlation_id", String(80)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("event_id", "user_id", name="uq_event_user"),
)

app = create_app("notification-service", "Event-driven notifications")
consumer_state = {"connected": False, "last_error": None, "processed": 0}


def _messages_for(event: dict) -> list[tuple[str, str]]:
    et = event.get("event_type")
    if et == "transfer.completed":
        amt = f"{event['amount']} {event.get('currency', 'INR')}"
        return [
            (event["from_user_id"], f"Debit alert: {amt} transferred from {event['from_account']} to {event['to_account']} (ref {event['request_id']})."),
            (event["to_user_id"], f"Credit alert: {amt} received in {event['to_account']} from {event['from_account']} (ref {event['request_id']})."),
        ]
    if et == "user.login":
        return [(event["user_id"], f"New login to your account at {event.get('occurred_at')}. If this was not you, contact the bank.")]
    return []


def handle_event(event: dict, correlation_id: Optional[str]) -> int:
    stored = 0
    for user_id, message in _messages_for(event):
        if not user_id:
            continue
        try:
            with engine.begin() as conn:
                conn.execute(insert(notifications).values(
                    id=str(uuid.uuid4()), event_id=str(event["event_id"]), event_type=event["event_type"], user_id=user_id,
                    channel="IN_APP", message=message, payload=json.dumps(event), correlation_id=correlation_id, created_at=utcnow()))
            stored += 1
            try:
                with open(FILE_LOG, "a", encoding="utf-8") as fh:  # simulated "send" channel
                    fh.write(json.dumps({"ts": utcnow().isoformat(), "user_id": user_id, "event_type": event["event_type"],
                                         "message": message, "correlation_id": correlation_id}) + "\n")
            except OSError:
                pass
        except IntegrityError:
            log_event("duplicate_event_ignored", event_id=event.get("event_id"), user_id=user_id)
    return stored


def _consume_forever() -> None:
    import pika

    while True:
        try:
            params = pika.URLParameters(RABBITMQ_URL)
            params.heartbeat = 30
            conn = pika.BlockingConnection(params)
            ch = conn.channel()
            ch.exchange_declare(exchange=EVENTS_EXCHANGE, exchange_type="topic", durable=True)
            ch.queue_declare(queue=QUEUE, durable=True)
            for key in BINDINGS:
                ch.queue_bind(queue=QUEUE, exchange=EVENTS_EXCHANGE, routing_key=key)
            ch.basic_qos(prefetch_count=10)
            consumer_state.update(connected=True, last_error=None)
            log_event("consumer_connected", queue=QUEUE, bindings=BINDINGS)

            def on_message(channel, method, properties, body):
                cid = (properties.headers or {}).get("x-correlation-id") or properties.correlation_id or "-"
                token = correlation_id_var.set(cid)
                try:
                    event = json.loads(body)
                    n = handle_event(event, cid)
                    consumer_state["processed"] += 1
                    log_event("event_consumed", routing_key=method.routing_key, event_id=event.get("event_id"), notifications=n)
                    channel.basic_ack(delivery_tag=method.delivery_tag)
                except json.JSONDecodeError:
                    log_event("poison_message_dropped", routing_key=method.routing_key)
                    channel.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
                except Exception as exc:
                    log_event("event_processing_failed", error=str(exc)[:200])
                    channel.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
                    time.sleep(1)
                finally:
                    correlation_id_var.reset(token)

            ch.basic_consume(queue=QUEUE, on_message_callback=on_message)
            ch.start_consuming()
        except Exception as exc:
            consumer_state.update(connected=False, last_error=str(exc)[:120])
            log_event("consumer_disconnected", error=str(exc)[:200])
            time.sleep(5)


@app.on_event("startup")
def startup() -> None:
    os.makedirs(os.path.dirname(FILE_LOG), exist_ok=True)
    init_db(metadata, engine)
    threading.Thread(target=_consume_forever, daemon=True, name="event-consumer").start()


@app.get("/health")
def health():
    return health_response({"database": db_ping(engine),
                            "broker_consumer": "ok" if consumer_state["connected"] else f"error: {consumer_state['last_error']}"})


def _public(r) -> dict:
    return {"id": r["id"], "event_id": r["event_id"], "event_type": r["event_type"], "channel": r["channel"],
            "message": r["message"], "correlation_id": r["correlation_id"], "created_at": r["created_at"]}


@app.get("/notifications/me")
def my_notifications(user: CurrentUser = Depends(get_current_user), event_type: Optional[str] = None,
                     limit: int = Query(default=50, ge=1, le=200)):
    stmt = select(notifications).where(notifications.c.user_id == user.user_id)
    if event_type:
        stmt = stmt.where(notifications.c.event_type == event_type)
    with engine.connect() as conn:
        rows = conn.execute(stmt.order_by(notifications.c.created_at.desc()).limit(limit)).mappings().all()
    return {"items": [_public(r) for r in rows], "count": len(rows)}


@app.get("/notifications")
def all_notifications(_: CurrentUser = Depends(require_admin), event_type: Optional[str] = None,
                      limit: int = Query(default=100, ge=1, le=500)):
    stmt = select(notifications)
    if event_type:
        stmt = stmt.where(notifications.c.event_type == event_type)
    with engine.connect() as conn:
        rows = conn.execute(stmt.order_by(notifications.c.created_at.desc()).limit(limit)).mappings().all()
    return {"items": [{**_public(r), "user_id": r["user_id"]} for r in rows], "count": len(rows)}
