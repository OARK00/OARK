"""Device logins on the EMQX broker, and messages sent to devices.

Each device connects with username = its device ID and password = its device
secret. The broker's access rules only let a username publish to
oark/devices/<username>/telemetry and subscribe to
oark/devices/<username>/commands, so a leaked login can only ever speak as,
and listen as, that one device.
"""

import json
import threading
import time

import httpx

from app.core.config import settings

USERS_PATH = "/authentication/password_based:built_in_database/users"
TIMEOUT_SECONDS = 10
# A command is worth little if it arrives late; better to fail fast and let
# the person press again than to hang the request.
PUBLISH_TIMEOUT_SECONDS = 5


class BrokerError(Exception):
    """The broker could not be updated; the caller must not pretend it was."""


def _client() -> httpx.Client:
    if not (settings.emqx_api_url and settings.emqx_api_key and settings.emqx_api_secret):
        raise BrokerError("Broker API is not configured")
    return httpx.Client(
        base_url=settings.emqx_api_url,
        auth=(settings.emqx_api_key, settings.emqx_api_secret),
        timeout=TIMEOUT_SECONDS,
    )


def _check(response: httpx.Response, allowed: tuple[int, ...]) -> None:
    if response.status_code not in allowed:
        raise BrokerError(f"Broker API returned {response.status_code}: {response.text[:200]}")


def open_broker_session() -> httpx.Client:
    """One connection for many login changes in a row (bulk import). A new
    TLS connection per login costs ~480 ms against ~70 ms reused, which for a
    batch of 25 is the difference between a few seconds and a timeout."""
    return _client()


# EMQX Serverless refuses bursts with 429 "too many requests" (measured
# 2026-10-24: about 19 quick calls in a row, then refusals). A 429 means
# nothing was done, so waiting and sending again is safe.
SLOW_DOWN_RETRIES = 8
SLOW_DOWN_WAIT_SECONDS = 1.0


def _send(client: httpx.Client, method: str, path: str, **kwargs) -> httpx.Response:
    for _ in range(SLOW_DOWN_RETRIES):
        response = client.request(method, path, **kwargs)
        if response.status_code != 429:
            return response
        time.sleep(SLOW_DOWN_WAIT_SECONDS)
    return response


def create_device_login(device_id: str, secret: str, client: httpx.Client | None = None) -> None:
    body = {"user_id": device_id, "password": secret, "is_superuser": False}
    try:
        if client is not None:
            _check(_send(client, "POST", USERS_PATH, json=body), (200, 201))
        else:
            with _client() as own:
                _check(_send(own, "POST", USERS_PATH, json=body), (200, 201))
    except httpx.HTTPError as exc:
        raise BrokerError(f"Broker API unreachable: {exc}") from exc


def replace_device_login(device_id: str, secret: str) -> None:
    """Set a new password, creating the login if the device never had one."""
    try:
        with _client() as client:
            response = client.put(f"{USERS_PATH}/{device_id}", json={"password": secret, "is_superuser": False})
            if response.status_code == 404:
                response = client.post(
                    USERS_PATH, json={"user_id": device_id, "password": secret, "is_superuser": False}
                )
            _check(response, (200, 201, 204))
    except httpx.HTTPError as exc:
        raise BrokerError(f"Broker API unreachable: {exc}") from exc


def commands_topic(device_id: str) -> str:
    return f"oark/devices/{device_id}/commands"


# One connection kept open for publishing. Opening a fresh TLS connection per
# command cost ~480 ms against ~70 ms reused (measured from the dev laptop),
# which a person holding a car's button feels as the car overshooting.
# The lock makes it safe across the API's worker threads, and also keeps
# commands leaving in the order they were decided.
_publish_client: httpx.Client | None = None
_publish_lock = threading.Lock()


def _new_publish_client() -> httpx.Client:
    client = _client()
    client.timeout = httpx.Timeout(PUBLISH_TIMEOUT_SECONDS)
    return client


def _post_publish(body: dict) -> httpx.Response:
    """Called with the lock held. A kept-open connection can be closed by the
    broker between commands; that one failure is retried on a new
    connection. A timeout is not retried: the message may already be out."""
    global _publish_client
    for attempt in (1, 2):
        if _publish_client is None:
            _publish_client = _new_publish_client()
        try:
            return _publish_client.post("/publish", json=body)
        except httpx.TimeoutException:
            raise
        except httpx.TransportError:
            _publish_client.close()
            _publish_client = None
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


def publish_to_device(device_id: str, message: dict) -> bool:
    """Send a message to one device through the broker's HTTP API.

    Returns True when the broker handed it to the connected device, False
    when nothing was subscribed (the device is offline, or its firmware does
    not listen for commands). Not retained: an old instruction must never be
    waiting on the topic for a device that reconnects hours later.
    """
    body = {
        "topic": commands_topic(device_id),
        "payload": json.dumps(message),
        "qos": 1,
        "retain": False,
    }
    try:
        with _publish_lock:
            response = _post_publish(body)
    except httpx.HTTPError as exc:
        raise BrokerError(f"Broker API unreachable: {exc}") from exc
    # 202 carries reason "no_matching_subscribers".
    _check(response, (200, 202))
    return response.status_code == 200


def delete_device_login(device_id: str) -> None:
    try:
        with _client() as client:
            response = _send(client, "DELETE", f"{USERS_PATH}/{device_id}")
            # 404: the device never had a login (created before per-device logins).
            _check(response, (200, 204, 404))
    except httpx.HTTPError as exc:
        raise BrokerError(f"Broker API unreachable: {exc}") from exc
