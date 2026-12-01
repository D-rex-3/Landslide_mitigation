"""
depth_api.py  ->  put this file in your backend/ folder (next to main.py)

What it does:
  POST /api/depth  (a photo)  ->  returns a grey-scale PNG "depth map".
  Brighter pixel = closer to the camera, darker pixel = farther away.
  The numbers are RELATIVE (no real metres), so the 3D shape is an illustration.

Install once:
  pip install torch transformers pillow numpy python-multipart
"""
import io

import numpy as np
from fastapi import APIRouter, File, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image

router = APIRouter()
_pipe = None  # the AI model is loaded on the first request, then reused


def _get_pipe():
    global _pipe
    if _pipe is None:
        from transformers import pipeline

        # Small model (~100 MB). Downloads automatically the first time.
        _pipe = pipeline(
            "depth-estimation",
            model="depth-anything/Depth-Anything-V2-Small-hf",
        )
    return _pipe


@router.post("/api/depth")
async def depth(file: UploadFile = File(...)):
    try:
        img = Image.open(io.BytesIO(await file.read())).convert("RGB")
    except Exception:
        raise HTTPException(status_code=400, detail="Could not read that image.")

    img.thumbnail((768, 768))  # keeps it fast on a normal laptop
    result = _get_pipe()(img)
    d = np.array(result["depth"], dtype=np.float32)

    # scale to 0..1 so the browser always gets the same range
    d = (d - d.min()) / (d.max() - d.min() + 1e-6)

    buf = io.BytesIO()
    Image.fromarray((d * 255).astype("uint8")).save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png")