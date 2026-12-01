import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from . import config, db, decision, mqtt_bridge
from .api import router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    Path(config.IMAGE_DIR).mkdir(parents=True, exist_ok=True)
    db.init()
    mqtt_bridge.start()
    decision.start()
    yield
    decision.stop()
    mqtt_bridge.stop()
    db.pool.close()


app = FastAPI(title="Nimbus Backend", version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(router)


@app.middleware("http")
async def no_stale_dashboard(request, call_next):
    # The dashboard's index.html must never be cached, or browsers keep showing an old build after a
    # rebuild. Hashed files under /_app/immutable/ are safe to cache forever.
    resp = await call_next(request)
    path = request.url.path
    if path.startswith("/_app/immutable/"):
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    elif not path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp

# Serve the built dashboard at "/" (same origin as the API -> one public URL for everything)
if config.DASHBOARD_DIR and Path(config.DASHBOARD_DIR, "index.html").exists():
    app.mount("/", StaticFiles(directory=config.DASHBOARD_DIR, html=True), name="dashboard")
