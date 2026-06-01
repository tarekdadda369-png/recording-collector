"""
Recording Collector — the one piece that goes ONLINE.

The employee recorder runs locally on each employee's PC (it must, because it opens a
real browser they drive). When the employee presses FINISH, the recorder POSTs the finished
recording JSON to THIS service. That gives the team a single online inbox of every recording
from every employee — independent of the big automation platform, which isn't deployed yet.

Deploy on Render (see collector/README_DEPLOY.md). Two secrets via env:
    COLLECTOR_TOKEN  — shared upload password; recorder must send the same token.
    DATA_DIR         — where recordings are stored (default /var/data → a Render Disk).

Endpoints:
    POST /upload              — recorder sends a recording (needs X-Token header)
    GET  /                    — team dashboard listing every recording (needs ?token=)
    GET  /download?path=...   — download one recording JSON (needs token)
    GET  /healthz             — uptime check (no auth)
"""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response

DATA_DIR = Path(os.environ.get("DATA_DIR", "/var/data")).resolve()
TOKEN = os.environ.get("COLLECTOR_TOKEN", "")
MAX_BYTES = 5 * 1024 * 1024  # 5 MB — recordings are small JSON; reject anything huge

try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    # Fall back to a local ./data dir if /var/data isn't mounted (e.g. running locally).
    DATA_DIR = (Path(__file__).parent / "data").resolve()
    DATA_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Recording Collector")


def _slug(s: str) -> str:
    # Keep Unicode letters/digits (so Arabic names like "ناما" stay readable in folders),
    # collapse only filesystem-unsafe characters. \w is Unicode-aware in Python 3.
    return re.sub(r"[^\w]+", "_", (s or ""), flags=re.UNICODE).strip("_").lower() or "x"


def _check(token: str | None) -> bool:
    """Constant-time token check. If no TOKEN is configured, refuse everything (fail safe)."""
    if not TOKEN:
        return False
    return secrets.compare_digest(token or "", TOKEN)


def _safe_under_data(p: Path) -> bool:
    try:
        p.resolve().relative_to(DATA_DIR)
        return True
    except Exception:
        return False


@app.get("/healthz")
async def healthz():
    return {"ok": True, "configured": bool(TOKEN), "store": str(DATA_DIR)}


@app.post("/upload")
async def upload(request: Request, x_token: str | None = Header(default=None)):
    if not _check(x_token):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    raw = await request.body()
    if len(raw) > MAX_BYTES:
        return JSONResponse({"error": "recording too large"}, status_code=413)
    try:
        rec = json.loads(raw.decode("utf-8"))
    except Exception as e:
        return JSONResponse({"error": f"invalid json: {e}"}, status_code=400)

    # Privacy guard (defense in depth): blank any value an employee might have typed, so even
    # a recording from an older/other client can never store client PII on the server.
    for st in rec.get("steps", []):
        if isinstance(st, dict) and st.get("action_type") == "fill":
            for k in ("value", "text", "input_value", "filled_value"):
                if st.get(k):
                    st[k] = ""
    rec["pii_redacted"] = True

    site = _slug(rec.get("site") or rec.get("domain") or "unknown")
    service = _slug(rec.get("service") or rec.get("flow_type") or "service")
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    uid = secrets.token_hex(3)
    dest_dir = DATA_DIR / site / service
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{ts}_{uid}.json"

    # Stamp server-side receipt info so we always know when/where it landed.
    rec.setdefault("_collector", {})
    rec["_collector"] = {
        "received_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "remote": request.client.host if request.client else "",
    }
    dest.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    rel = dest.relative_to(DATA_DIR).as_posix()
    return {"ok": True, "stored": rel}


def _list_recordings() -> list[dict]:
    out = []
    for p in sorted(DATA_DIR.rglob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:500]:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({
                "site": d.get("site"), "service": d.get("service"),
                "flow_type": d.get("flow_type"), "employee": d.get("employee"),
                "valid": d.get("valid"), "steps": len(d.get("steps", [])),
                "created_at": d.get("created_at") or d.get("_collector", {}).get("received_at"),
                "path": p.relative_to(DATA_DIR).as_posix(),
            })
        except Exception:
            continue
    return out


@app.get("/api/list")
async def api_list(token: str | None = None):
    if not _check(token):
        return JSONResponse({"error": "unauthorized"}, status_code=401)
    return {"recordings": _list_recordings()}


@app.get("/download")
async def download(path: str, token: str | None = None):
    if not _check(token):
        return PlainTextResponse("unauthorized", status_code=401)
    target = (DATA_DIR / path)
    if not _safe_under_data(target) or not target.is_file():
        return PlainTextResponse("not found", status_code=404)
    return Response(target.read_bytes(), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="{target.name}"'})


@app.get("/", response_class=HTMLResponse)
async def index(token: str | None = None):
    if not _check(token):
        return HTMLResponse(_LOGIN_HTML, status_code=200)
    recs = _list_recordings()
    rows = "".join(
        f"<tr><td>{(r.get('site') or '')}</td><td>{(r.get('service') or '')}</td>"
        f"<td>{(r.get('flow_type') or '')}</td><td>{r.get('steps') or 0}</td>"
        f"<td>{'✅' if r.get('valid') else '⚠️'}</td>"
        f"<td>{(r.get('employee') or '')}</td>"
        f"<td style='color:#6b8299'>{(r.get('created_at') or '').replace('T',' ')}</td>"
        f"<td><a href='/download?path={r['path']}&token={token}'>تحميل</a></td></tr>"
        for r in recs)
    html = _DASH_HTML.replace("{{ROWS}}", rows or
                              "<tr><td colspan=8 style='text-align:center;color:#6b8299;padding:24px'>لا توجد تسجيلات بعد</td></tr>")
    html = html.replace("{{COUNT}}", str(len(recs)))
    return HTMLResponse(html)


_LOGIN_HTML = r"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>صندوق التسجيلات</title>
<style>*{font-family:'Segoe UI',Tahoma,sans-serif;box-sizing:border-box}
body{margin:0;background:#0f1720;color:#e8eef5;display:flex;min-height:100vh;align-items:center;justify-content:center}
.box{background:#16212e;border:1px solid #243343;border-radius:12px;padding:28px;width:340px}
h1{font-size:18px;margin:0 0 16px}input{width:100%;padding:11px;border-radius:8px;border:1px solid #2c3e52;background:#0d141d;color:#fff;font-size:15px}
button{width:100%;margin-top:14px;padding:12px;border:0;border-radius:8px;background:#16a34a;color:#fff;font-weight:700;font-size:15px;cursor:pointer}</style></head>
<body><div class="box"><h1>🔒 صندوق تسجيلات الموظفين</h1>
<input id="t" type="password" placeholder="كلمة المرور / Token">
<button onclick="location='/?token='+encodeURIComponent(document.getElementById('t').value)">دخول / Enter</button>
</div></body></html>"""

_DASH_HTML = r"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>صندوق التسجيلات</title>
<style>*{font-family:'Segoe UI',Tahoma,sans-serif;box-sizing:border-box}
body{margin:0;background:#0f1720;color:#e8eef5}.wrap{max-width:1000px;margin:0 auto;padding:24px}
h1{font-size:22px;margin:4px 0}.sub{color:#8aa0b6;font-size:13px;margin-bottom:18px}
.card{background:#16212e;border:1px solid #243343;border-radius:12px;padding:16px}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:right;padding:8px 6px;border-bottom:1px solid #223040}
th{color:#7c93a8}a{color:#7fd4ff}</style></head>
<body><div class="wrap"><h1>📥 صندوق تسجيلات الموظفين</h1>
<div class="sub">Employee Recordings Inbox — كل التسجيلات من جميع الموظفين في مكان واحد · المجموع: {{COUNT}}</div>
<div class="card"><table><thead><tr><th>الموقع</th><th>الخدمة</th><th>النوع</th><th>خطوات</th><th>صالح</th><th>الموظف</th><th>التاريخ (UTC)</th><th></th></tr></thead>
<tbody>{{ROWS}}</tbody></table></div></div></body></html>"""
