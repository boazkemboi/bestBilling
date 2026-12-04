import json
import struct
from pathlib import Path

from django.test import SimpleTestCase, override_settings


@override_settings(ALLOWED_HOSTS=["testserver"], TENANT_MIDDLEWARE_ENABLED=False)
class PwaEndpointTests(SimpleTestCase):
    def test_manifest_is_available_at_root_and_is_standalone(self):
        response = self.client.get("/manifest.json")
        manifest = json.loads(b"".join(response.streaming_content))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/manifest+json; charset=utf-8")
        self.assertEqual(response["Cache-Control"], "no-cache")
        self.assertEqual(manifest["name"], "Best ISP Billing System")
        self.assertEqual(manifest["short_name"], "BestBilling")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(manifest["start_url"], "/app/")
        self.assertEqual(manifest["scope"], "/")

    def test_service_worker_allows_root_scope_and_avoids_caching(self):
        response = self.client.get("/sw.js")
        body = b"".join(response.streaming_content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Service-Worker-Allowed"], "/")
        self.assertEqual(
            response["Cache-Control"],
            "no-cache, no-store, max-age=0, must-revalidate",
        )
        self.assertEqual(response["CDN-Cache-Control"], "no-store")
        self.assertEqual(response["Cloudflare-CDN-Cache-Control"], "no-store")
        self.assertIn(b"event.respondWith(fetch(event.request))", body)

    def test_manifest_icons_are_pngs_with_required_dimensions(self):
        icon_dir = Path(__file__).resolve().parent / "static" / "core" / "pwa" / "icons"
        for size in (192, 512):
            with self.subTest(size=size):
                icon = (icon_dir / f"icon-{size}.png").read_bytes()
                self.assertEqual(icon[:8], b"\x89PNG\r\n\x1a\n")
                width, height = struct.unpack(">II", icon[16:24])
                self.assertEqual((width, height), (size, size))
