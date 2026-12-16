"""CI mode: run every test in a folder on the fleet, write JUnit XML + a markdown
summary (for PR comments), exit non-zero on failure."""
from __future__ import annotations

import json
import time
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from .testrunner import run_test


async def run_suite(tests_dir: str, devs: list, out_dir: str = "ci-results") -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(Path(tests_dir).glob("**/*.y*ml"))
    t0 = time.monotonic()
    summaries = [await run_test(f, devs, runs_root=out / "runs") for f in files]
    total = sum(s["devices"] for s in summaries)
    failed = sum(s["failed"] for s in summaries)

    xml = [f'<?xml version="1.0" encoding="UTF-8"?>',
           f'<testsuites tests="{total}" failures="{failed}" time="{time.monotonic() - t0:.1f}">']
    for s in summaries:
        xml.append(f'<testsuite name={quoteattr(s["test"])} tests="{s["devices"]}" failures="{s["failed"]}">')
        for r in s["results"]:
            xml.append(f'<testcase classname={quoteattr(s["test"])} name={quoteattr(r["serial"])} time="{r["seconds"]}">')
            if not r["passed"]:
                detail = "\n".join([str(r.get("step")), *(r.get("crashes") or [])[-1:], *r.get("api_errors", [])])
                xml.append(f'<failure message={quoteattr(r.get("error") or "failed")}>{escape(detail)}</failure>')
            xml.append("</testcase>")
        xml.append("</testsuite>")
    xml.append("</testsuites>")
    (out / "junit.xml").write_text("\n".join(xml))

    icon = "✅" if failed == 0 else "❌"
    md = [f"## {icon} InfiniteBuild: {total - failed}/{total} passed", "",
          "| Test | Passed | Failed | Crashes | API errors | Time |", "|---|---|---|---|---|---|"]
    for s in summaries:
        md.append(f"| {s['test']} | {s['passed']} | {s['failed']} | {s['crashed_devices']} | "
                  f"{s['api']['errors']} | {s['wall_seconds']}s |")
    fails = [(s, r) for s in summaries for r in s["results"] if not r["passed"]]
    if fails:
        md += ["", "<details><summary>Failures</summary>", ""]
        for s, r in fails[:30]:
            md.append(f"- **{s['test']}** on `{r['serial']}`: step {r['failed_step']} `{r['step']}`: {r['error']}")
        md += ["", "</details>"]
    (out / "summary.md").write_text("\n".join(md))
    result = {"total": total, "failed": failed, "suites": len(summaries), "out_dir": str(out)}
    (out / "result.json").write_text(json.dumps(result))
    return result
