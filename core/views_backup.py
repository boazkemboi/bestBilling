import json

from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from .audit_services import record_audit_event
from .backup_services import (
    BackupRestoreError,
    build_tenant_backup,
    restore_tenant_backup,
)
from .permissions import tenant_member_required

MAX_UPLOAD_BYTES = 5 * 1024 * 1024


@tenant_member_required("owner", "admin")
@require_GET
def download_tenant_backup(request):
    backup = build_tenant_backup(request.tenant)
    content = json.dumps(backup, indent=2, ensure_ascii=False).encode("utf-8")
    response = HttpResponse(content, content_type="application/json; charset=utf-8")
    timestamp = timezone.localtime().strftime("%Y%m%d-%H%M%S")
    response["Content-Disposition"] = (
        f'attachment; filename="{request.tenant.slug}-backup-{timestamp}.json"'
    )
    response["Cache-Control"] = "no-store"
    record_audit_event(
        tenant=request.tenant,
        actor=request.user,
        action="backup.exported",
        object_type="Tenant backup",
        summary=f"A secret-free tenant backup was downloaded ({len(content)} bytes).",
    )
    return response


@tenant_member_required("owner", "admin")
@require_http_methods(["GET", "POST"])
def backup_restore(request):
    error = ""
    if request.method == "POST":
        uploaded = request.FILES.get("backup_file")
        if uploaded is None:
            error = "Choose a backup file to restore."
        elif uploaded.size > MAX_UPLOAD_BYTES:
            error = "Backup files must be 5 MB or smaller."
        else:
            try:
                data = json.loads(uploaded.read().decode("utf-8"))
                restored = restore_tenant_backup(request.tenant, data)
            except (UnicodeDecodeError, json.JSONDecodeError):
                error = "The selected file is not valid UTF-8 JSON."
            except BackupRestoreError as exc:
                error = str(exc)
            else:
                record_audit_event(
                    tenant=request.tenant,
                    actor=request.user,
                    action="backup.restored",
                    object_type="Tenant backup",
                    summary="A tenant backup was merged; restored router/customer/provider secrets were not enabled.",
                )
                restored_count = sum(restored.values())
                messages.success(
                    request,
                    f"Restore completed. {restored_count} missing record(s) were added; existing records were left unchanged.",
                )
                messages.warning(
                    request,
                    "Router credentials and provider secrets were excluded. Restored routers are disabled and restored subscribers are inactive until credentials are re-entered and accounts are reviewed.",
                )
                return redirect("site:backup_restore")

    return render(request, "tenant_app/system/backup_restore.html", {
        "tenant": request.tenant,
        "page_heading": "Backup and restore",
        "page_subtitle": "Download or safely merge a tenant-only JSON backup",
        "error": error,
        "max_upload_mb": MAX_UPLOAD_BYTES // (1024 * 1024),
    })
