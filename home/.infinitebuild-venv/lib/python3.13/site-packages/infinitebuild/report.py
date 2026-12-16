"""One self-contained HTML report per test run: every result, screenshot, crash, failed API
call and healed selector in a single file you can open, attach to a bug or send to someone."""
from __future__ import annotations

import base64
import html
import io
import time
from pathlib import Path

from .accounts import mask

CSS = """
*{box-sizing:border-box}body{margin:0;background:#f6f7f9;color:#1d2433;font:14px/1.5 Inter,-apple-system,system-ui,sans-serif}
.wrap{max-width:1100px;margin:0 auto;padding:32px 24px}h1{font-size:22px;margin:0 0 4px;letter-spacing:-.02em}
.sub{color:#6b7280;margin-bottom:22px}.card{background:#fff;border:1px solid #e4e6eb;border-radius:12px;margin-bottom:18px;overflow:hidden}
.cells{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr))}.c{padding:14px 18px;border-right:1px solid #e4e6eb}
.c:last-child{border-right:0}.c span{color:#6b7280;font-size:12.5px}.c b{display:block;font-size:24px;font-weight:650;margin-top:2px}
.ok{color:#16a34a}.bad{color:#e11d48}.warn{color:#d97706}
.hd{display:flex;align-items:center;gap:10px;padding:12px 18px;border-bottom:1px solid #e4e6eb;font-weight:600}
.pill{font-size:12px;font-weight:600;border-radius:999px;padding:2px 9px}.p-ok{background:#ecfdf3;color:#16a34a}.p-bad{background:#fff1f3;color:#e11d48}
.p-warn{background:#fffaeb;color:#d97706}.dev{padding:14px 18px;border-bottom:1px solid #f0f1f4;display:grid;grid-template-columns:200px 1fr;gap:16px}
.dev:last-child{border-bottom:0}.shots{display:flex;gap:8px;flex-wrap:wrap}.shots img{height:220px;border-radius:8px;border:1px solid #e4e6eb}
pre{background:#f8f9fb;border:1px solid #eef0f3;border-radius:8px;padding:10px;font-size:12px;white-space:pre-wrap;max-height:260px;overflow:auto;margin:8px 0 0}
.muted{color:#6b7280;font-size:12.5px}code{background:#f3f4f6;border-radius:5px;padding:1px 5px;font-size:12.5px}
"""


def _img(path: str, width: int = 360) -> str:
    try:
        from PIL import Image
        im = Image.open(path).convert("RGB")
        if im.width > width:
            im = im.resize((width, round(im.height * width / im.width)))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=72)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:  # noqa: BLE001
        return ""


def _e(s) -> str:
    return html.escape(mask(str(s)) if s is not None else "")


def build(suite: dict, out_dir: str | Path, title: str = "InfiniteBuild test report", commit: dict | None = None) -> str:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ok = suite["runs"] - suite["failed"]
    flaky = sum(1 for s in suite["summaries"] for r in s["results"] if r.get("flaky"))
    when = time.strftime("%Y-%m-%d %H:%M:%S")
    c = commit or {}
    sub = f"{when} · {suite['mode']} on {len({r['serial'] for s in suite['summaries'] for r in s['results']})} device(s)"
    if c.get("commit"):
        sub += f" · commit <code>{_e(c['commit'])}</code>{' + uncommitted changes' if c.get('dirty') else ''} {_e(c.get('subject', ''))}"
    parts = [f"<!doctype html><html><head><meta charset=utf-8><title>{_e(title)}</title><style>{CSS}</style></head><body><div class=wrap>",
             f"<h1>{'✅' if not suite['failed'] else '❌'} {_e(title)}</h1><div class=sub>{sub}</div>",
             "<div class=card><div class=cells>"
             f"<div class=c><span>Test runs</span><b>{suite['runs']}</b></div>"
             f"<div class=c><span>Passed</span><b class=ok>{ok}</b></div>"
             f"<div class=c><span>Failed</span><b class={'bad' if suite['failed'] else ''}>{suite['failed']}</b></div>"
             f"<div class=c><span>Flaky</span><b class={'warn' if flaky else ''}>{flaky}</b></div>"
             f"<div class=c><span>Healed</span><b>{suite['healed']}</b></div>"
             f"<div class=c><span>Time</span><b>{suite['seconds']}s</b></div></div></div>"]
    for s in sorted(suite["summaries"], key=lambda s: (s["failed"] == 0, s["test"])):
        status = "p-bad" if s["failed"] else ("p-warn" if any(r.get("flaky") for r in s["results"]) else "p-ok")
        label = "failed" if s["failed"] else ("flaky" if status == "p-warn" else "passed")
        tags = " ".join(f"<code>{_e(t)}</code>" for t in s.get("tags", []))
        parts.append(f"<div class=card><div class=hd><span class='pill {status}'>{label}</span>{_e(s['test'])}"
                     f"<span class=muted>{_e(Path(s.get('file', '')).name)}</span>{tags}</div>")
        for r in s["results"]:
            st = "✅ passed" if r["passed"] else "❌ failed"
            if r.get("flaky"):
                st = "⚠️ flaky (passed on retry)"
            body = [f"<div><b>{_e(r['serial'])}</b><div class=muted>{st} · {r['seconds']}s · {r.get('api_calls', 0)} API calls</div></div><div>"]
            if not r["passed"] or r.get("flaky"):
                body.append(f"<div><b>Step {r.get('failed_step')}</b> <code>{_e(r.get('step'))}</code></div>"
                            f"<div class=bad>{_e(r.get('error') or r.get('first_error'))}</div>")
            for h in r.get("healed", []):
                body.append(f"<div class=warn>🩹 '{_e(h['was'])}' matched '{_e(h['now'])}' ({round(h['score'] * 100)}%)</div>")
            if r.get("api_errors"):
                body.append("<pre>" + _e("\n".join(r["api_errors"][:10])) + "</pre>")
            if r.get("crashes"):
                body.append("<pre>" + _e(r["crashes"][-1][:3000]) + "</pre>")
            shots = [p for p in r.get("screenshots", []) if Path(p).exists()][-4:]
            if shots:
                body.append("<div class=shots>" + "".join(f"<img src='{_img(p)}'>" for p in shots) + "</div>")
            body.append("</div>")
            parts.append("<div class=dev>" + "".join(body) + "</div>")
        parts.append("</div>")
    if suite.get("skipped"):
        parts.append("<div class=card><div class=hd>Skipped</div><pre>" + _e("\n".join(suite["skipped"])) + "</pre></div>")
    parts.append("<div class=muted>Made by InfiniteBuild</div></div></body></html>")
    path = out_dir / f"report-{time.strftime('%Y%m%d-%H%M%S')}.html"
    path.write_text("".join(parts))
    (out_dir / "latest-report.html").write_text(path.read_text())
    return str(path)
