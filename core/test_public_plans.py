from django.test import TestCase, override_settings

from tenants.models import SaaSPlan


@override_settings(
    ALLOWED_HOSTS=["*"],
    TENANT_MIDDLEWARE_ENABLED=True,
    TENANT_BASE_DOMAIN="bestallies.top",
)
class PublicPlanDisplayTests(TestCase):
    def test_homepage_shows_active_platform_plans_and_highlights_popular(self):
        SaaSPlan.objects.create(
            name="Starter",
            code="starter",
            price=500,
            description="For a growing ISP",
        )
        SaaSPlan.objects.create(
            name="Growth",
            code="growth",
            price=1500,
            billing_cycle="annual",
            is_popular=True,
        )
        SaaSPlan.objects.create(
            name="Retired",
            code="retired",
            price=100,
            is_active=False,
        )

        response = self.client.get("/", HTTP_HOST="bestallies.top")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'href="/#pricing">Plans</a>')
        self.assertNotContains(response, ">Packages</a>")
        self.assertContains(response, "Starter")
        self.assertContains(response, "Growth")
        self.assertNotContains(response, "Retired")
        self.assertContains(response, "Up to 100 customers")
        self.assertContains(response, "1500")
        self.assertContains(response, 'class="ba-plan-popular" aria-label="Popular plan"')
        self.assertEqual(response.content.count(b"<span>Popular</span>"), 1)
        self.assertNotContains(response, "Hotspot packages")
        self.assertNotContains(response, "PPPoE packages")
        self.assertNotIn("hotspot_packages", response.context)
