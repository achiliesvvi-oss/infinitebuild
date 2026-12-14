"""Push notification testing over Firebase Cloud Messaging (HTTP v1).

Needs your Firebase service-account JSON (Firebase console -> Project settings ->
Service accounts). Each device's FCM token comes from your app: log it in debug
builds, or expose it, then pass it here. After sending, we check the device's
notification shade to confirm it actually showed up."""
from __future__ import annotations

import asyncio
import json
import time
import urllib.request


def _access_token(service_account_file: str) -> tuple[str, str]:
    try:
        from google.oauth2 import service_account
        from google.auth.transport.requests import Request
    except ImportError as e:
        raise RuntimeError("pip install google-auth requests  (needed for FCM)") from e
    creds = service_account.Credentials.from_service_account_file(
        service_account_file, scopes=["https://www.googleapis.com/auth/firebase.messaging"])
    creds.refresh(Request())
    project = json.load(open(service_account_file))["project_id"]
    return creds.token, project


def send_fcm(service_account_file: str, token: str, title: str, body: str,
             data: dict | None = None) -> dict:
    access, project = _access_token(service_account_file)
    msg = {"message": {"token": token, "notification": {"title": title, "body": body},
                       "data": {k: str(v) for k, v in (data or {}).items()},
                       "android": {"priority": "high"}}}
    req = urllib.request.Request(
        f"https://fcm.googleapis.com/v1/projects/{project}/messages:send",
        data=json.dumps(msg).encode(), method="POST",
        headers={"Authorization": f"Bearer {access}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:  # nosec B310 - fixed https FCM URL
        return json.loads(r.read())


async def push_and_verify(dev, package: str, service_account_file: str, token: str,
                          title: str, body: str, timeout: float = 20) -> dict:
    t0 = time.monotonic()
    result = await asyncio.to_thread(send_fcm, service_account_file, token, title, body)
    while time.monotonic() - t0 < timeout:
        for n in await dev.notifications(package):
            if title in n["title"] or body in n["text"]:
                return {"device": dev.serial, "delivered": True,
                        "seconds": round(time.monotonic() - t0, 2), "fcm": result}
        await asyncio.sleep(1)
    return {"device": dev.serial, "delivered": False, "fcm": result,
            "note": "FCM accepted it, but no notification appeared (check channel, permissions, Play services)"}
