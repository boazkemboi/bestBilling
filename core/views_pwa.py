from pathlib import Path

from django.http import FileResponse
from django.views.decorators.http import require_GET


PWA_DIR = Path(__file__).resolve().parent / "static" / "core" / "pwa"
SERVICE_WORKER_PATH = Path(__file__).resolve().parent / "static" / "core" / "js" / "sw.js"


def _asset_response(path, content_type):
    response = FileResponse(path.open("rb"), content_type=content_type)
    response["Cache-Control"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_GET
def manifest(request):
    return _asset_response(
        PWA_DIR / "manifest.json",
        "application/manifest+json; charset=utf-8",
    )


@require_GET
def service_worker(request):
    response = _asset_response(
        SERVICE_WORKER_PATH,
        "application/javascript; charset=utf-8",
    )
    response["Cache-Control"] = "no-cache, no-store, max-age=0, must-revalidate"
    response["CDN-Cache-Control"] = "no-store"
    response["Cloudflare-CDN-Cache-Control"] = "no-store"
    response["Service-Worker-Allowed"] = "/"
    return response
