import pathlib

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles


def mount_dashboard(app: FastAPI, static_dir: pathlib.Path) -> None:
    """Serve a pre-built dashboard from static_dir. Call it after the API routers are added.

    Hashed bundles come from /assets, real files in the folder (favicon, web manifest, logos)
    are served as themselves, and every other path gets index.html so client-side routes work.
    Unknown API paths get a JSON 404 instead of the HTML page.
    """
    root = static_dir.resolve()

    assets = root / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="vite-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> FileResponse:
        if full_path == "v1" or full_path.startswith("v1/"):
            raise HTTPException(status_code=404, detail="Not found")
        if full_path:
            candidate = (root / full_path).resolve()
            # resolve() collapses "..", so the parent check is what keeps requests inside root
            if candidate.is_file() and root in candidate.parents:
                return FileResponse(str(candidate))
        return FileResponse(str(root / "index.html"))
