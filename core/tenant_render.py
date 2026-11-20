"""Tenant-aware template choice: non-first tenants get neutral public pages."""
from django.shortcuts import render as django_render
from django.template import TemplateDoesNotExist
from django.template.loader import get_template

from .tenancy import current_tenant

FIRST_TENANT_SLUG = "bestallies"


def render(request, template_name, context=None, *args, **kwargs):
    tenant = current_tenant(request)
    if (
        tenant is not None
        and tenant.slug != FIRST_TENANT_SLUG
        and template_name.startswith("public/")
        and not template_name.startswith("public/tenant/")
    ):
        candidate = "public/tenant/" + template_name[len("public/"):]
        try:
            get_template(candidate)
            template_name = candidate
        except TemplateDoesNotExist:
            pass
    return django_render(request, template_name, context, *args, **kwargs)
