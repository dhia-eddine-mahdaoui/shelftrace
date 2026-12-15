import csv
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import store
from .triage import ACTIONS

ROOT = Path(__file__).parent
password = os.environ["SHELF_PASSWORD"]
secret = os.environ["SHELF_SECRET"]
if len(password) < 14 or len(secret) < 40:
    raise RuntimeError("Generate long, unique installation secrets.")


@asynccontextmanager
async def lifespan(app):
    store.initialize()
    yield


app = FastAPI(
    title="Shelftrace",
    version="1.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.add_middleware(
    SessionMiddleware,
    secret_key=secret,
    session_cookie="shelf",
    max_age=28800,
    same_site="strict",
    https_only=os.getenv("SHELF_TLS") == "1",
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=os.getenv("SHELF_HOSTS", "127.0.0.1,localhost").split(","),
)
templates = Jinja2Templates(directory=ROOT / "views")


def cad(n, signed=False):
    if n is None:
        return "—"
    return (
        "−" if n < 0 else "+" if signed and n else ""
    ) + f"${abs(n) // 100:,}.{abs(n) % 100:02}"


templates.env.filters["cad"] = cad
lock = threading.Lock()
failed = []


@app.middleware("http")
async def limits(request: Request, call_next):
    if request.method == "POST":
        size = request.headers.get("content-length", "")
        if (
            not size.isdigit()
            or len(size) > 8
            or int(size) > 2100000
            or "transfer-encoding" in request.headers
        ):
            return PlainTextResponse("Expected a bounded request up to 2.1 MB", 413)
    response = await call_next(request)
    response.headers.update(
        {
            "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; object-src 'none'",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
    )
    return response


def auth(request: Request):
    if not request.session.get("staff"):
        raise HTTPException(401, "Sign in to continue.")


def csrf(request: Request, token: str = Form()):
    if not request.session.get("token") or not secrets.compare_digest(
        request.session["token"], token
    ):
        raise HTTPException(403, "Refresh and retry.")


def view(req, name, **params):
    return templates.TemplateResponse(
        request=req,
        name=name + ".html",
        context={
            "token": req.session.setdefault("token", secrets.token_urlsafe()),
            "notice": req.session.pop("notice", None),
            **params,
        },
    )


def go(path="/"):
    return RedirectResponse(path, status_code=303)


@app.get("/health")
def health():
    with store.db() as c:
        c.execute("SELECT id FROM batches LIMIT 1")
    return {"ready": True}


@app.post("/login", dependencies=[Depends(csrf)])
def sign(request: Request, key: str = Form()):
    with lock:
        failed[:] = [x for x in failed if time.time() - x < 300]
        if len(failed) >= 8:
            raise HTTPException(429, "Retry in five minutes.")
        if not secrets.compare_digest(key.encode(), password.encode()):
            failed.append(time.time())
            request.session["notice"] = "Incorrect passphrase."
            return go()
        failed.clear()
    request.session.clear()
    request.session["staff"] = True
    return go()


@app.post("/logout", dependencies=[Depends(csrf)])
def out(request: Request):
    request.session.clear()
    return go()


@app.get("/")
def desk(
    request: Request,
    batch: int = 0,
    case: int = 0,
    group: str = "Active",
    q: str = "",
    page: int = 1,
):
    if not request.session.get("staff"):
        return view(request, "login")
    batches = store.batches()
    active = next(
        (x for x in batches if x["id"] == batch), batches[0] if batches else None
    )
    rows = store.queue(active["id"]) if active else []
    local = [r for r in rows if r["state"] in ("Open", "Investigating")]
    groups = {
        "Active": local,
        "Reviewed": [r for r in rows if r["state"] in ("Dismissed", "Resolved")],
        "All": rows,
    }
    if group not in groups:
        group = "Active"
    q = q.strip()[:60]
    filtered = [
        r
        for r in groups[group]
        if q.casefold() in " ".join(str(x) for x in r.values()).casefold()
    ]
    pages = max(1, (len(filtered) + 14) // 15)
    page = min(pages, max(1, page))
    items = filtered[(page - 1) * 15 : page * 15]
    selected = next((r for r in items if r["id"] == case), items[0] if items else None)
    record = store.case(selected["id"]) if selected else None
    return view(
        request,
        "desk",
        batches=batches,
        b=active,
        record=record,
        items=items,
        counts={k: len(v) for k, v in groups.items()},
        page=page,
        pages=pages,
        q=q,
        group=group,
        total=len(rows),
        matched=sum(r["state"] == "Clear" for r in rows),
        over=sum(max(0, r["delta"] or 0) for r in local),
        under=sum(max(0, -(r["delta"] or 0)) for r in local),
        locations=len({r["store"] for r in rows}),
        actions=ACTIONS,
    )


protected = [Depends(auth), Depends(csrf)]


@app.post("/import", dependencies=protected)
def upload(
    request: Request,
    title: str = Form(),
    prices: UploadFile = Form(),
    receipts: UploadFile = Form(),
):
    try:
        batch, created = store.ingest(
            title, prices.file.read(1000001), receipts.file.read(1000001)
        )
    except (ValueError, csv.Error) as e:
        request.session["notice"] = f"Import cancelled. {str(e)[:180]}"
        return go()
    request.session["notice"] = (
        "Batch imported."
        if created
        else "Files already loaded. Showing original batch."
    )
    return go(f"/?batch={batch}")


@app.post("/decision/{identifier}", dependencies=protected)
def decision(
    request: Request,
    identifier: int,
    version: int = Form(),
    state: str = Form(),
    label: str = Form(),
    reason: str = Form(),
):
    try:
        batch = store.decide(identifier, version, state, reason, label)
    except LookupError:
        raise HTTPException(404)
    except store.Conflict as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    request.session["notice"] = f"Review saved · {state}"
    group = "Reviewed" if state in ("Resolved", "Dismissed") else "Active"
    rows = [
        r
        for r in store.queue(batch)
        if (
            r["state"] in ("Resolved", "Dismissed")
            if group == "Reviewed"
            else r["state"] in ("Open", "Investigating")
        )
    ]
    page = next((i // 15 + 1 for i, r in enumerate(rows) if r["id"] == identifier), 1)
    return go(f"/?batch={batch}&group={group}&case={identifier}&page={page}")


@app.get("/api/batches", dependencies=[Depends(auth)])
def batches():
    return store.batches()


@app.get("/api/batches/{batch}", dependencies=[Depends(auth)])
def cases(batch: int):
    return store.queue(batch)


@app.get("/api/cases/{identifier}", dependencies=[Depends(auth)])
def packet(identifier: int):
    try:
        r = store.case(identifier)
    except LookupError:
        raise HTTPException(404)
    b = next(x for x in store.batches() if x["id"] == r["batch"])
    return JSONResponse(
        {"batch": b, "evidence": r},
        headers={
            "Content-Disposition": f'attachment; filename="case-{identifier}.json"'
        },
    )


@app.get("/file/{kind}", dependencies=[Depends(auth)])
def file(kind: str):
    if kind not in ("prices", "receipts"):
        raise HTTPException(404)
    return FileResponse(f"samples/{kind}.csv", filename=f"{kind}.csv")
