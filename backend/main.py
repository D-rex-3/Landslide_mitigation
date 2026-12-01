import copy, datetime as dt, hashlib, inspect, io, json, os, re, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types
from PIL import ExifTags, Image, ImageOps
from pydantic import BaseModel

load_dotenv()

from fields import AI_FIELDS, RAIN_FIELDS, FIXED_FIELDS
from larimit_filler import fill_larimit

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
app = FastAPI()
from pathlib import Path
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
# Tunable without editing code (set as environment variables or in .env).
GEMINI_TIMEOUT_S = float(os.getenv("GEMINI_TIMEOUT_S", "45"))   # one Gemini request may take at most this long
GEMINI_BUDGET_S = float(os.getenv("GEMINI_BUDGET_S", "75"))     # stop retrying a busy Gemini after this long in total
MAX_UPLOAD_MB = float(os.getenv("MAX_UPLOAD_MB", "40"))         # largest photo accepted
LARIMIT_MAX_PARALLEL = int(os.getenv("LARIMIT_MAX_PARALLEL", "1"))     # LaRiMiT runs at the same time (each is a Chrome window)
LARIMIT_QUEUE_WAIT_S = float(os.getenv("LARIMIT_QUEUE_WAIT_S", "30"))  # how long a request waits for a free slot
LARIMIT_CACHE_TTL_S = float(os.getenv("LARIMIT_CACHE_TTL_S", "3600"))  # reuse the ranking for an identical case this long
AI_CACHE_TTL_S = float(os.getenv("AI_CACHE_TTL_S", "86400"))           # reuse the AI's reading of an identical photo this long

try:
    # Without a timeout one stalled Gemini request would hang the page forever.
    _http_options = types.HttpOptions(timeout=int(GEMINI_TIMEOUT_S * 1000))   # milliseconds
except Exception:
    _http_options = None
client = genai.Client(api_key=os.getenv("GEMINI_API_KEY"), http_options=_http_options)

# Models are tried in this order. Every Gemini model has its OWN usage limit, so a longer list means more capacity.
# Change the list without editing code, in .env:   GEMINI_MODELS=gemini-flash-latest,gemini-flash-lite-latest
# (run list_models.py to see the names your key can use)
PREFERRED = "gemini-3.8-flash"
# "-latest" aliases always point at a current model, so they make good backups
MODELS = ([m.strip() for m in os.getenv("GEMINI_MODELS", "").split(",") if m.strip()]
          or [PREFERRED, "gemini-flash-latest", "gemini-flash-lite-latest"])
print("Models to try:", MODELS)

# Models Gemini answered "not found" for. Remembered for as long as the server runs, so a wrong or retired name
# costs one failed call in total, not one on every upload.
_DEAD_MODELS: set = set()
# Models that said "usage limit reached" (HTTP 429): model -> time.time() before which it must not be called again.
# Retrying a limited model only wastes more of the quota, so it is skipped until the limit has cleared.
_MODEL_COOLDOWN: dict = {}
_cooldown_lock = threading.Lock()


class GeminiQuotaError(Exception):
    """Every usable model is over its usage limit right now. The message is written for the user."""


def _is_quota(e: Exception) -> bool:
    msg = str(e)
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "quota" in msg.lower()


def _quota_wait(e: Exception):
    """(seconds to leave the model alone, is it a daily limit?) from a Gemini 429 message."""
    msg = str(e)
    daily = bool(re.search(r"PerDay|per day|daily", msg, re.I))
    m = re.search(r"retry(?:Delay)?\W{1,6}(?:in\s+)?(\d+(?:\.\d+)?)\s*s", msg, re.I)   # "retry in 38.2s" / 'retryDelay': '38s'
    secs = float(m.group(1)) if m else 30.0
    if daily:
        secs = max(secs, 3600.0)          # a daily limit will not clear in a minute: leave the model alone for an hour
    return secs, daily


def _quota_message(secs: float) -> str:
    if secs > 600:
        return ("The AI service's daily usage limit has been reached for now. Please try again later (the limit resets "
                "once a day), or the site owner can enable billing for the Gemini key to raise it.")
    return f"The AI service is getting too many requests right now. Please wait about {int(secs) + 1} seconds and try again."


def _is_busy(e: Exception) -> bool:
    msg = str(e)
    return (any(c in msg for c in ("503", "UNAVAILABLE", "DEADLINE_EXCEEDED", "timed out"))
            or "Timeout" in type(e).__name__)


# ---------- Gemini call with automatic retry ----------
def ask_gemini(contents):
    deadline = time.monotonic() + GEMINI_BUDGET_S
    busy_error = None
    for attempt in range(6):
        now = time.time()
        with _cooldown_lock:
            cool = {m: t for m, t in _MODEL_COOLDOWN.items() if t > now}
        alive = [m for m in MODELS if m not in _DEAD_MODELS]
        models = [m for m in alive if m not in cool]
        if not alive:
            break
        if not models:                        # every working model is over its limit
            wait = min(cool[m] for m in alive) - now
            if wait <= 60 and wait <= deadline - time.monotonic() - 1:
                time.sleep(wait + 0.2)        # a short per-minute limit: wait it out once and try again
                continue
            raise GeminiQuotaError(_quota_message(wait))
        busy_this_round = False
        for model in models:
            if time.monotonic() >= deadline:
                break
            try:
                return client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=types.GenerateContentConfig(response_mime_type="application/json"),
                )
            except Exception as e:
                msg = str(e)
                if "404" in msg or "NOT_FOUND" in msg:
                    _DEAD_MODELS.add(model)   # retired or unknown: never try it again
                    print("Dropped model:", model)
                elif _is_quota(e):
                    secs, daily = _quota_wait(e)
                    with _cooldown_lock:
                        _MODEL_COOLDOWN[model] = time.time() + secs
                    print(f"Gemini usage limit hit on {model} ({'daily' if daily else 'per-minute'}); skipping it for {int(secs)} s")
                    # the next model has its own limit: try it straight away
                elif _is_busy(e):
                    busy_error = e            # temporarily overloaded or too slow: try again later
                    busy_this_round = True
                else:
                    raise                     # a real error such as a bad key
        if busy_this_round:
            pause = attempt + 1               # wait 1s, 2s, 3s... between rounds
            if time.monotonic() + pause >= deadline:
                break
            time.sleep(pause)
    if busy_error is not None:
        raise busy_error
    with _cooldown_lock:
        left = [t - time.time() for m, t in _MODEL_COOLDOWN.items() if m in MODELS and t > time.time()]
    if left:
        raise GeminiQuotaError(_quota_message(min(left)))
    raise RuntimeError("No Gemini model is available for this key")


# ---------- 1. photo -> fields (zero-shot, no dataset) ----------
# The AI's reading of a photo is remembered (in memory only) by the photo's fingerprint: uploading the same photo again,
# or retrying after a failure further on, costs no Gemini request, which matters when the usage limit is tight.
_ai_cache: dict = {}                      # sha256 of the photo -> (time stored, fields)
_ai_cache_lock = threading.Lock()


def classify(raw: bytes) -> dict:
    key = hashlib.sha256(raw).hexdigest()
    with _ai_cache_lock:
        hit = _ai_cache.get(key)
        if hit and time.time() - hit[0] < AI_CACHE_TTL_S:
            return copy.deepcopy(hit[1])
    out = _classify_uncached(raw)
    with _ai_cache_lock:
        if len(_ai_cache) >= 200:         # keep memory bounded: drop the oldest entry
            _ai_cache.pop(min(_ai_cache, key=lambda k: _ai_cache[k][0]), None)
        _ai_cache[key] = (time.time(), copy.deepcopy(out))
    return out


def _classify_uncached(raw: bytes) -> dict:
    src = Image.open(io.BytesIO(raw))
    src.draft("RGB", (1600, 1600))        # JPEG only: decode at reduced size, about twice as fast for phone photos
    img = ImageOps.exif_transpose(src).convert("RGB")
    img.thumbnail((1600, 1600))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)

    spec = {k: {"options": v["options"], "hint": v["hint"]} for k, v in AI_FIELDS.items()}
    prompt = (
        "You are a landslide geologist. Look at the photo and choose exactly ONE option "
        "per field, only from the given options. If unsure, still pick the best option "
        "and give a low confidence.\n\n"
        f"{json.dumps(spec, indent=2)}\n\n"
        'Reply with ONLY JSON: {"<field>": {"value": "<option>", "confidence": 0.0-1.0}, ...}'
    )
    r = ask_gemini([types.Part.from_bytes(data=buf.getvalue(), mime_type="image/jpeg"), prompt])
    text = re.sub(r"```(?:json)?", "", r.text).strip()
    out = json.loads(text)
    # safety: drop anything not in the allowed options
    for k, v in list(out.items()):
        if k not in AI_FIELDS or v.get("value") not in AI_FIELDS[k]["options"]:
            out.pop(k)
    return out


# ---------- 2. EXIF: GPS + date ----------
def read_exif(raw: bytes) -> dict:
    try:
        exif = Image.open(io.BytesIO(raw)).getexif()
        date = (exif.get_ifd(0x8769).get(36867) or exif.get(306) or "")[:10].replace(":", "-")
        gps = {ExifTags.GPSTAGS.get(k): v for k, v in exif.get_ifd(0x8825).items()}

        def dec(c, ref):
            v = float(c[0]) + float(c[1]) / 60 + float(c[2]) / 3600
            return -v if ref in ("S", "W") else v

        lat = dec(gps["GPSLatitude"], gps["GPSLatitudeRef"])
        lon = dec(gps["GPSLongitude"], gps["GPSLongitudeRef"])
        return {"lat": lat, "lon": lon, "date": date or None}
    except Exception:
        return {"lat": None, "lon": None, "date": None}


# ---------- 3. rainfall -> groundwater ----------
def rainfall_mm(lat, lon, date, days=30) -> float:
    end = dt.date.fromisoformat(date)
    start = end - dt.timedelta(days=days)
    resp = requests.get(
        "https://archive-api.open-meteo.com/v1/archive",
        params={"latitude": lat, "longitude": lon, "start_date": start, "end_date": end,
                "daily": "precipitation_sum"},
        timeout=(5, 12),                  # 5 s to connect, 12 s to answer: rainfall is optional, never worth a long wait
    )
    resp.raise_for_status()
    return sum(x or 0 for x in resp.json()["daily"]["precipitation_sum"])


def water_class(mm: float) -> str:  # rough proxy; tune for your region
    return "High" if mm > 300 else "Low" if mm > 100 else "Not relevant/Not sure"


# ---------- API ----------
@app.get("/api/config")
def config():
    return {
        "fields": {k: {"label": v["label"], "options": v["options"]}
                   for k, v in {**AI_FIELDS, **RAIN_FIELDS}.items()},
        "fixed": {k: {"label": v["label"], "value": v["value"]} for k, v in FIXED_FIELDS.items()},
    }


@app.post("/api/analyze")
def analyze(photo: UploadFile = File(...)):
    limit = int(MAX_UPLOAD_MB * 1024 * 1024)
    raw = photo.file.read(limit + 1)      # read one byte more than allowed, to notice an oversize file without loading all of it
    if len(raw) > limit:
        raise HTTPException(status_code=413, detail=f"That photo is larger than {MAX_UPLOAD_MB:.0f} MB. Please choose a smaller file.")
    meta = read_exif(raw)
    meta["rain_mm"] = None

    # The AI read of the photo and the rainfall lookup are independent network calls: run them side by side, so the wait
    # is the slower of the two instead of their sum.
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        f_ai = pool.submit(classify, raw)
        f_rain = None
        if meta["lat"] is not None and meta["date"]:
            f_rain = pool.submit(rainfall_mm, meta["lat"], meta["lon"], meta["date"])
        try:
            result = {k: {**v, "source": "photo"} for k, v in f_ai.result().items()}
        except GeminiQuotaError as e:         # usage limit: a clear sentence, and HTTP 429 so browsers/tools know it is temporary
            raise HTTPException(status_code=429, detail=str(e), headers={"Retry-After": "60"})
        except Exception as e:
            raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}")
        if f_rain is not None:
            try:
                meta["rain_mm"] = round(f_rain.result(), 1)
                wc = water_class(meta["rain_mm"])
                for k in RAIN_FIELDS:
                    result[k] = {"value": wc, "confidence": None, "source": "rainfall"}
            except Exception:
                pass                      # rainfall is optional: the user can still choose groundwater by hand
    finally:
        pool.shutdown(wait=False)         # do not make the user wait for a lookup we no longer need
    return {"fields": result, "meta": meta}


class Submission(BaseModel):
    values: dict
    priorities: dict = {}
    submit: bool = True


# Each LaRiMiT run opens a real Chrome window (200-400 MB, up to a minute), so runs are limited and results are reused.
_larimit_slots = threading.BoundedSemaphore(max(1, LARIMIT_MAX_PARALLEL))
_larimit_cache: dict = {}                 # case key -> (time stored, ranked rows)
_larimit_cache_lock = threading.Lock()


def _cache_get(key):
    with _larimit_cache_lock:
        hit = _larimit_cache.get(key)
        if hit and time.time() - hit[0] < LARIMIT_CACHE_TTL_S:
            return hit[1]
        _larimit_cache.pop(key, None)
        return None


def _cache_put(key, rows):
    with _larimit_cache_lock:
        if len(_larimit_cache) >= 200:    # keep memory bounded: drop the oldest entry
            _larimit_cache.pop(min(_larimit_cache, key=lambda k: _larimit_cache[k][0]), None)
        _larimit_cache[key] = (time.time(), rows)


@app.post("/api/submit")
def submit(body: Submission):
    key = None
    if body.submit:
        key = json.dumps({"v": body.values, "p": body.priorities}, sort_keys=True, default=str)
        rows = _cache_get(key)
        if rows is not None:              # same case as a recent run: no need to drive Chrome again
            return {"ok": True, "output": rows, "cached": True}

    if not _larimit_slots.acquire(timeout=LARIMIT_QUEUE_WAIT_S):
        raise HTTPException(status_code=503, detail="The ranking service is busy with another request. Please try again in a minute.")
    try:
        rows = _cache_get(key) if key else None   # another request may have just finished the identical case
        if rows is not None:
            return {"ok": True, "output": rows, "cached": True}
        # fill_larimit should return the ranked table as a list of
        # {"id": "1.7", "measure": "Live stakes (Live poles)", "score": 0.42}
        kwargs = {"submit": body.submit}
        if "priorities" in inspect.signature(fill_larimit).parameters:
            kwargs["priorities"] = body.priorities
        output = fill_larimit(body.values, **kwargs)
    except Exception as e:
        name = type(e).__name__
        if "Timeout" in name:
            raise HTTPException(status_code=504, detail="LaRiMiT took too long to answer. Please try again in a minute.")
        raise HTTPException(status_code=500, detail=f"{name}: {e}")
    finally:
        _larimit_slots.release()
    if key and output:
        _cache_put(key, output)
    return {"ok": True, "output": output}


# ---------- Pages ----------
@app.get("/")
@app.get("/splash.html")
def splash():
    return FileResponse(FRONTEND / "splash.html")


@app.get("/home.html")
def home():
    return FileResponse(FRONTEND / "home.html")


@app.get("/index.html")
def index():
    return FileResponse(FRONTEND / "index.html")


@app.get("/manual.html")
def manual():
    return FileResponse(FRONTEND / "manual.html")


@app.get("/form.html")
def form():
    return FileResponse(FRONTEND / "form.html")


@app.get("/game.html")
def game():
    return FileResponse(FRONTEND / "game.html")


@app.get("/simulation.html")
def simulation():
    return FileResponse(FRONTEND / "simulation.html")


@app.get("/results.html")
def results():
    return FileResponse(FRONTEND / "results.html")


# ---------- 3D landslide simulator (WebAssembly build of the C++ / OpenGL simulation) ----------
# landslide3d.html is the page; /sim3d/ serves the compiled files it embeds (index.html, .js, .wasm, .data).
import mimetypes
mimetypes.add_type("application/wasm", ".wasm")   # browsers refuse to stream-compile .wasm served with another type


@app.get("/landslide3d.html")
def landslide3d():
    return FileResponse(FRONTEND / "landslide3d.html")


# The documentation page (landslide problems, mitigation, how the software works, the physics, setup).
# Named documentation.html because FastAPI already uses /docs for its own API explorer.
@app.get("/documentation.html")
def documentation():
    return FileResponse(FRONTEND / "documentation.html")


class NoCacheStatic(StaticFiles):
    """Static files that browsers must revalidate on every visit (cheap: an unchanged file answers 304).
    Without this a browser can pair a new index.js with an old, cached index.wasm after the simulator is updated."""
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/sim3d", NoCacheStatic(directory=FRONTEND / "sim3d", html=True), name="sim3d")


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")