"""Turn a PostHog session recording (web, rrweb events) into an InfiniteBuild YAML test.

    infinitebuild posthog replay recording.json            # a recording exported from PostHog
    infinitebuild posthog replay 0190a1b2-... --project 12345   # fetched with POSTHOG_PERSONAL_API_KEY

What the user did becomes steps: the first page is `launch`, later pages are `goto`, clicks are `tap`
(by element id, data-testid, aria-label or visible text, in that order of preference) and typing is
`type`. Passwords and masked fields are never copied: they become ${account.replay.FIELD}
placeholders that you fill with `infinitebuild account set`. The test ends with a reminder to add
the assertion that proves the bug (or the fix).
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import urllib.parse
import urllib.request
import zlib
from pathlib import Path

FULL, INCREMENTAL, META = 2, 3, 4
MUTATION, MOUSE, INPUT = 0, 2, 5
CLICK = 2
MAX_EVENTS = 200_000
MAX_BYTES = 64 * 1024 * 1024


# ---------- reading events ----------

def _decompress(data: str) -> object:
    """Newer PostHog recordings compress event data (gzip, as a latin-1 or base64 string)."""
    for raw in (lambda: data.encode("latin-1"), lambda: base64.b64decode(data, validate=True)):
        try:
            return json.loads(gzip.decompress(raw()) if raw()[:2] == b"\x1f\x8b" else zlib.decompress(raw()))
        except Exception:  # noqa: BLE001 - try the next encoding
            continue
    return data


def _event(e: object) -> dict | None:
    if isinstance(e, list) and len(e) == 2 and isinstance(e[1], dict):  # [window_id, event]
        e = e[1]
    if not isinstance(e, dict) or "type" not in e:
        return None
    if isinstance(e.get("data"), str) and e.get("cv"):
        e = {**e, "data": _decompress(e["data"])}
    return e


def events_from(obj: object) -> list[dict]:
    """Accepts every shape PostHog hands out: an export file, a list, JSONL lines, {"data": [...]}."""
    out: list[dict] = []

    def walk(o):
        if len(out) >= MAX_EVENTS:
            return
        if isinstance(o, dict) and "type" in o and ("data" in o or "timestamp" in o):
            ev = _event(o)
            if ev:
                out.append(ev)
            return
        if isinstance(o, list) and len(o) == 2 and isinstance(o[0], str) and isinstance(o[1], dict):
            ev = _event(o)
            if ev:
                out.append(ev)
            return
        if isinstance(o, dict):
            for k in ("data", "snapshots", "snapshot_data_by_window_id", "events", "sources"):
                if k in o:
                    v = o[k]
                    walk(list(v.values()) if isinstance(v, dict) and k == "snapshot_data_by_window_id" else v)
            return
        if isinstance(o, list):
            for x in o:
                walk(x)

    walk(obj)
    out.sort(key=lambda e: e.get("timestamp", 0))
    return out


def parse_text(text: str) -> list[dict]:
    text = text.strip()
    try:
        return events_from(json.loads(text))
    except json.JSONDecodeError:
        return events_from([json.loads(line) for line in text.splitlines() if line.strip()])


def load_file(path: str | Path) -> list[dict]:
    p = Path(path)
    if p.stat().st_size > MAX_BYTES:
        raise ValueError(f"{p.name} is larger than {MAX_BYTES // 1024 // 1024} MB")
    return parse_text(p.read_text(encoding="utf-8", errors="replace"))


def fetch(recording_id: str, project: str, host: str = "https://eu.posthog.com", key: str | None = None) -> list[dict]:
    """Download a recording's snapshots with a personal API key (scope: session_recording:read)."""
    key = key or os.environ.get("POSTHOG_PERSONAL_API_KEY", "")
    if not key:
        raise RuntimeError("set POSTHOG_PERSONAL_API_KEY (PostHog → Settings → Personal API keys, "
                           "scope session_recording:read), or export the recording and pass the file")
    if not re.fullmatch(r"[0-9a-fA-F-]{8,64}", recording_id) or not re.fullmatch(r"\d{1,12}", str(project)):
        raise ValueError("recording id and project must look like PostHog's (uuid, number)")
    u = urllib.parse.urlparse(host)
    if u.scheme != "https" or not u.hostname or not (u.hostname == "posthog.com" or u.hostname.endswith(".posthog.com")
                                                     or os.environ.get("INFINITEBUILD_POSTHOG_API_HOST") == host):
        raise ValueError("the PostHog host must be https://*.posthog.com (or set INFINITEBUILD_POSTHOG_API_HOST)")
    base = f"{host.rstrip('/')}/api/projects/{project}/session_recordings/{recording_id}/snapshots"

    def get(url: str) -> bytes:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
        with urllib.request.urlopen(req, timeout=60) as r:  # nosec B310 - https PostHog host checked above
            return r.read(MAX_BYTES + 1)[:MAX_BYTES]

    listing = json.loads(get(base))
    events: list[dict] = []
    for src in listing.get("sources", []):
        q = {"source": src.get("source", "blob")}
        for k in ("blob_key", "start_timestamp", "end_timestamp"):
            if src.get(k) is not None:
                q[k] = src[k]
        if "blob_key" in src and src.get("source") == "blob_v2":
            q.update(start_blob_key=src["blob_key"], end_blob_key=src["blob_key"])
        events += parse_text(get(base + "?" + urllib.parse.urlencode(q)).decode("utf-8", "replace"))
    return sorted(events, key=lambda e: e.get("timestamp", 0))


# ---------- turning events into steps ----------

def _index(node: dict, nodes: dict, parent: int | None = None) -> None:
    if not isinstance(node, dict) or "id" not in node:
        return
    nodes[node["id"]] = {**{k: v for k, v in node.items() if k != "childNodes"}, "parent": parent,
                         "children": [c.get("id") for c in node.get("childNodes", []) if isinstance(c, dict)]}
    for c in node.get("childNodes", []):
        _index(c, nodes, node["id"])


def _text(nid: int, nodes: dict, depth: int = 0) -> str:
    n = nodes.get(nid)
    if not n or depth > 6:
        return ""
    if n.get("type") == 3:  # text node
        return n.get("textContent") or ""
    return " ".join(t for t in (_text(c, nodes, depth + 1) for c in n.get("children", [])) if t.strip())


def _clickable(nid: int, nodes: dict) -> int:
    """Clicks often land on an icon or span inside the button: use the nearest button/link."""
    cur, hops = nid, 0
    while cur in nodes and hops < 5:
        n = nodes[cur]
        tag = (n.get("tagName") or "").lower()
        attrs = n.get("attributes") or {}
        if tag in ("button", "a", "input", "select", "textarea", "label") or attrs.get("role") in ("button", "link", "tab", "menuitem") \
                or attrs.get("data-testid") or attrs.get("id"):
            return cur
        cur, hops = n.get("parent"), hops + 1
    return nid


SAFE_ID = re.compile(r"^[A-Za-z][\w-]{0,79}$")


def selector(nid: int, nodes: dict) -> object | None:
    n = nodes.get(_clickable(nid, nodes))
    if not n:
        return None
    a = n.get("attributes") or {}
    if isinstance(a.get("id"), str) and SAFE_ID.match(a["id"]) and not re.search(r"\d{4,}|[0-9a-f]{8,}", a["id"]):
        return {"id": f"#{a['id']}"}                       # stable ids, not generated ones
    for attr in ("data-testid", "data-test", "data-cy", "data-qa", "name", "aria-label"):
        v = a.get(attr)
        if isinstance(v, str) and 0 < len(v) <= 80 and '"' not in v and "\\" not in v:
            tag = (n.get("tagName") or "").lower()
            return {"id": f'{tag if attr == "name" else ""}[{attr}="{v}"]'}
    text = re.sub(r"\s+", " ", _text(n["id"], nodes)).strip()
    if 0 < len(text) <= 40:
        return text
    return None


def _sensitive(n: dict | None) -> str | None:
    a = (n or {}).get("attributes") or {}
    t = str(a.get("type", "")).lower()
    name = " ".join(str(a.get(k, "")) for k in ("name", "id", "autocomplete", "placeholder")).lower()
    if t == "password" or "password" in name:
        return "password"
    if re.search(r"card|cc-|cvc|cvv|iban|ssn|otp|one-time", name):
        return "secret"
    return None


def to_steps(events: list[dict]) -> tuple[str | None, list]:
    nodes: dict = {}
    steps: list = []
    url, page = None, None
    pending_input: dict = {}   # node id -> latest text (typing is merged per field)
    placeholders = 0

    def flush():
        nonlocal placeholders
        for nid, text in list(pending_input.items()):
            n = nodes.get(nid)
            kind = _sensitive(n)
            if kind or (text and set(text) <= {"*"}):
                placeholders += 1
                text = "${account.replay.%s}" % (kind or f"field{placeholders}")
            sel = selector(nid, nodes)
            if sel is not None and (not steps or steps[-1] != {"tap": sel}):
                steps.append({"tap": sel})
            steps.append({"type": text})
        pending_input.clear()

    for e in events:
        e = _event(e) or {}
        t, d = e.get("type"), e.get("data") or {}
        if t == META and isinstance(d, dict) and d.get("href"):
            href = str(d["href"]).split("#")[0]
            if url is None:
                url = page = href
            elif href != page:
                flush()
                page = href
                steps.append({"goto": href})
        elif t == FULL and isinstance(d, dict):
            nodes.clear()
            _index(d.get("node") or {}, nodes)
        elif t == INCREMENTAL and isinstance(d, dict):
            src = d.get("source")
            if src == MUTATION:
                for add in d.get("adds", []) or []:
                    if isinstance(add, dict):
                        _index(add.get("node") or {}, nodes, add.get("parentId"))
                for tx in d.get("texts", []) or []:
                    if isinstance(tx, dict) and tx.get("id") in nodes:
                        nodes[tx["id"]]["textContent"] = tx.get("value")
            elif src == MOUSE and d.get("type") == CLICK:
                flush()
                sel = selector(d.get("id"), nodes)
                if sel is None and "x" in d and "y" in d:
                    sel = {"xy": [round(d["x"]), round(d["y"])]}
                n = nodes.get(_clickable(d.get("id"), nodes)) or {}
                if (n.get("tagName") or "").lower() in ("input", "textarea"):
                    continue  # focusing a field; the typing below taps it
                if sel is not None:
                    steps.append({"tap": sel})
            elif src == INPUT and "text" in d and d.get("id") in nodes:
                pending_input[d["id"]] = str(d["text"])
    flush()
    return url, steps


def to_yaml(events: list[dict], name: str = "Replayed session", source: str = "") -> str:
    import yaml
    url, steps = to_steps(events)
    if url is None and not steps:
        raise ValueError("no web recording events found (mobile recordings aren't supported yet)")
    spec = {"name": name, "platform": "web"}
    if url:
        spec["url"] = url
    spec["steps"] = ["launch", *steps]
    head = (f"# Made from a PostHog session recording{f' ({source})' if source else ''}.\n"
            "# Check the selectors, then add the assertion that proves the bug or the fix, e.g.\n"
            "#   - assert_text: \"Order placed\"\n"
            "#   - assert_event: {name: checkout_completed}\n")
    if "${account.replay." in json.dumps(steps):
        head += "# Typed secrets were not copied. Set them with: infinitebuild account set replay <field> <value>\n"
    return head + yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=120)
