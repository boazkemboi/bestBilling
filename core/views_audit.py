from django.core.paginator import Paginator
from django.shortcuts import render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET

from .models import TenantAuditEvent
from .permissions import tenant_member_required


@tenant_member_required("owner", "admin")
@require_GET
def system_logs(request):
    events = TenantAuditEvent.objects.filter(
        tenant=request.tenant,
    ).select_related("actor")
    action = request.GET.get("action", "").strip()[:80]
    actor = request.GET.get("actor", "").strip()[:100]
    date_value = request.GET.get("date", "").strip()
    parsed_date = parse_date(date_value) if date_value else None
    if action:
        events = events.filter(action__icontains=action)
    if actor:
        events = events.filter(actor__username__icontains=actor)
    if parsed_date:
        events = events.filter(created_at__date=parsed_date)
    page_obj = Paginator(events, 50).get_page(request.GET.get("page"))
    return render(request, "tenant_app/system/logs.html", {
        "tenant": request.tenant,
        "page_heading": "System logs",
        "page_subtitle": "Tenant-scoped administrative activity",
        "page_obj": page_obj,
        "action_filter": action,
        "actor_filter": actor,
        "date_filter": date_value,
    })
