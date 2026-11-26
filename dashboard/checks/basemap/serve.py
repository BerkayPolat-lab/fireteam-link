"""Serves the built check page and the sample basemap the way the Pi's api does (plan P6).

The archive is served by Starlette's FileResponse, which answers HTTP range requests with 206.
Usage: uv run --project ../commandpost python checks/basemap/serve.py <port>
"""

import sys
from pathlib import Path

import uvicorn
from starlette.applications import Starlette
from starlette.responses import FileResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

HERE = Path(__file__).resolve().parent
SAMPLE = HERE.parents[2] / "deploy" / "basemap" / "sample" / "sample.pmtiles"


async def tiles(_: object) -> FileResponse:
    return FileResponse(SAMPLE, media_type="application/octet-stream")


app = Starlette(
    routes=[
        Route("/api/v1/tiles/basemap.pmtiles", tiles),
        Mount("/", StaticFiles(directory=HERE / "dist", html=True)),
    ]
)

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
