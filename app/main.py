"""Kramkiste web application: the app, its start, logging and the routes of every area (app/routes)."""
from __future__ import annotations

import logging
import logging.handlers
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db, sources, version
from .routes import ROUTERS
from .web import APP_NAME, HERE, LOG, ApiError, Redirect, _remove_stale_photos


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    sources.load_plugins(db.DATA_DIR / "sources")          # own fact sources, see docs/SOURCES.md
    _remove_stale_photos()
    if not LOG.handlers:        # errors and every change are written to data/kramkiste.log
        handler = logging.handlers.RotatingFileHandler(db.DATA_DIR / "kramkiste.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        LOG.addHandler(handler)
        LOG.setLevel(logging.INFO)
    LOG.info("started, version %s", version.VERSION)
    threading.Thread(target=_backup_loop, daemon=True).start()
    yield


def _backup_loop() -> None:
    while True:
        try:
            made = db.backup_database()
            if made:
                LOG.info("backup written: %s", made.name)
        except Exception:                       # a failed backup must never stop the app
            LOG.exception("backup failed")
        time.sleep(6 * 3600)


app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


@app.middleware("http")
async def log_requests(request: Request, call_next):
    """Changes and failures go to the log file, so a problem on the server can be traced afterwards."""
    try:
        response = await call_next(request)
    except Exception:
        LOG.exception("%s %s failed", request.method, request.url.path)
        return Response("Internal error. It was written to the log (data/kramkiste.log).", status_code=500, media_type="text/plain")
    if request.method != "GET" or response.status_code >= 400:
        LOG.info("%s %s -> %s %s", request.method, request.url.path, response.status_code, response.headers.get("location", ""))
    return response


@app.exception_handler(Redirect)
async def _redirect_handler(_: Request, exc: Redirect):
    return RedirectResponse(exc.url, status_code=303)


@app.exception_handler(ApiError)
async def _api_error_handler(_: Request, exc: ApiError):
    return JSONResponse({"error": exc.message}, status_code=exc.status)


for router in ROUTERS:
    app.include_router(router)
