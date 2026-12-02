import hashlib
import tempfile
from pathlib import Path
from urllib.parse import quote

from django.apps import apps
from django.conf import settings
from django.core.management import BaseCommand, CommandError, call_command
from django.db import connections, transaction
from django.db.migrations.executor import MigrationExecutor


SOURCE_ALIAS = "sqlite_migration_source"
SYSTEM_SEEDED_MODELS = {
    ("auth", "permission"),
    ("contenttypes", "contenttype"),
}
MIGRATION_SEEDED_TENANT_SLUG = "bestallies"
MIGRATION_SEEDED_DOMAIN = "bestallies.top"


class Command(BaseCommand):
    help = (
        "Import a read-only SQLite backup into a migrated, empty PostgreSQL "
        "database and verify that the serialized data is identical."
    )

    def add_arguments(self, parser):
        parser.add_argument("--source", required=True, help="SQLite backup path")
        parser.add_argument(
            "--expected-database",
            required=True,
            help="PostgreSQL database name; must exactly match DATABASE_URL",
        )

    def handle(self, *args, **options):
        target = connections["default"]
        if target.vendor != "postgresql":
            raise CommandError("The destination must be PostgreSQL.")

        database_name = target.settings_dict["NAME"]
        if options["expected_database"] != database_name:
            raise CommandError(
                "The connected database name does not match --expected-database."
            )

        source_path = Path(options["source"]).resolve()
        if not source_path.is_file():
            raise CommandError("The SQLite backup file does not exist.")

        self._configure_source(source_path)
        try:
            self._check_migrations(SOURCE_ALIAS, "SQLite source")
            self._check_migrations("default", "PostgreSQL destination")
            self._check_source_integrity()
            self._check_destination_empty()
            self._check_seeded_auth_rows()

            with tempfile.TemporaryDirectory(prefix="bestbilling-migration-") as tmp:
                source_fixture = Path(tmp) / "source.json"
                target_fixture = Path(tmp) / "destination.json"
                call_command(
                    "dumpdata",
                    database=SOURCE_ALIAS,
                    output=str(source_fixture),
                    all=True,
                    natural_foreign=True,
                    verbosity=0,
                )
                source_digest = self._digest(source_fixture)

                with transaction.atomic(using="default"):
                    self._remove_migration_seed()
                    self._remove_generated_auth_rows()
                    call_command(
                        "loaddata",
                        str(source_fixture),
                        database="default",
                        verbosity=0,
                    )
                    target.check_constraints()
                    counts = self._assert_model_counts()
                    call_command(
                        "dumpdata",
                        database="default",
                        output=str(target_fixture),
                        all=True,
                        natural_foreign=True,
                        verbosity=0,
                    )
                    if self._digest(target_fixture) != source_digest:
                        raise CommandError(
                            "Post-import data differs from the SQLite source; "
                            "the PostgreSQL import was rolled back."
                        )

            total_rows = sum(count for _, count in counts)
            self.stdout.write(self.style.SUCCESS(
                f"Import verified: {total_rows} rows across {len(counts)} "
                "models match the read-only SQLite source; serialized records "
                "and PostgreSQL constraints are valid."
            ))
            for label, count in counts:
                self.stdout.write(f"  {label}: {count}")
        finally:
            connections[SOURCE_ALIAS].close()
            connections.databases.pop(SOURCE_ALIAS, None)

    def _configure_source(self, source_path):
        source_uri = "file:" + quote(source_path.as_posix(), safe="/:") + "?mode=ro"
        databases = connections.configure_settings({
            "default": settings.DATABASES["default"],
            SOURCE_ALIAS: {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": source_uri,
                "OPTIONS": {"uri": True, "timeout": 30},
            },
        })
        connections.databases[SOURCE_ALIAS] = databases[SOURCE_ALIAS]

    def _check_migrations(self, alias, label):
        connection = connections[alias]
        executor = MigrationExecutor(connection)
        pending = executor.migration_plan(executor.loader.graph.leaf_nodes())
        if pending:
            raise CommandError(
                f"{label} has unapplied Django migrations; apply migrations "
                "before importing."
            )

    def _check_source_integrity(self):
        with connections[SOURCE_ALIAS].cursor() as cursor:
            cursor.execute("PRAGMA integrity_check")
            result = cursor.fetchone()[0]
            if result != "ok":
                raise CommandError(f"SQLite integrity check failed: {result}")
            cursor.execute("PRAGMA foreign_key_check")
            if cursor.fetchone() is not None:
                raise CommandError("SQLite backup contains foreign-key violations.")

    def _check_destination_empty(self):
        tenant_model = apps.get_model("tenants", "Tenant")
        domain_model = apps.get_model("tenants", "TenantDomain")
        seeded_tenants = list(
            tenant_model._base_manager.using("default").filter(
                slug=MIGRATION_SEEDED_TENANT_SLUG
            )
        )
        if len(seeded_tenants) != 1:
            raise CommandError(
                "The PostgreSQL destination must contain exactly the tenant "
                "seeded by core.0012 before importing."
            )
        seeded_tenant = seeded_tenants[0]
        if (
            seeded_tenant.name != "BestAllies Technologies"
            or seeded_tenant.legal_name != "BestAllies Technologies"
            or seeded_tenant.contact_email != "bestallies254@gmail.com"
            or seeded_tenant.contact_phone != "0726096491"
            or seeded_tenant.status != "active"
        ):
            raise CommandError(
                "The PostgreSQL bootstrap tenant differs from the exact "
                "core.0012 migration seed; refusing to alter it."
            )

        seeded_domains = list(
            domain_model._base_manager.using("default").filter(
                tenant_id=seeded_tenant.pk,
                domain=MIGRATION_SEEDED_DOMAIN,
                is_primary=True,
                is_verified=True,
            )
        )
        if len(seeded_domains) != 1:
            raise CommandError(
                "The PostgreSQL destination does not contain exactly the "
                "domain seeded by core.0012."
            )
        if not tenant_model._base_manager.using(SOURCE_ALIAS).filter(
            slug=MIGRATION_SEEDED_TENANT_SLUG
        ).exists() or not domain_model._base_manager.using(SOURCE_ALIAS).filter(
            tenant__slug=MIGRATION_SEEDED_TENANT_SLUG,
            domain=MIGRATION_SEEDED_DOMAIN,
        ).exists():
            raise CommandError(
                "The authoritative SQLite source is missing the bootstrap "
                "tenant/domain; refusing to remove the PostgreSQL seed."
            )

        for model in apps.get_models():
            if (model._meta.app_label, model._meta.model_name) in SYSTEM_SEEDED_MODELS:
                continue
            queryset = model._base_manager.using("default").all()
            if model == tenant_model:
                queryset = queryset.exclude(pk=seeded_tenant.pk)
            elif model == domain_model:
                queryset = queryset.exclude(pk=seeded_domains[0].pk)
            if queryset.exists():
                raise CommandError(
                    "The PostgreSQL destination already contains application data; "
                    "refusing to overwrite it."
                )
        self._migration_seed_ids = (
            seeded_tenant.pk,
            seeded_domains[0].pk,
        )

    def _remove_migration_seed(self):
        tenant_id, domain_id = self._migration_seed_ids
        apps.get_model("tenants", "TenantDomain")._base_manager.using(
            "default"
        ).filter(pk=domain_id).delete()
        apps.get_model("tenants", "Tenant")._base_manager.using(
            "default"
        ).filter(pk=tenant_id).delete()

    def _check_seeded_auth_rows(self):
        content_type = apps.get_model("contenttypes", "ContentType")
        permission = apps.get_model("auth", "Permission")
        source_content_types = set(
            content_type._base_manager.using(SOURCE_ALIAS).values_list(
                "app_label", "model"
            )
        )
        target_content_types = set(
            content_type._base_manager.using("default").values_list(
                "app_label", "model"
            )
        )
        if source_content_types != target_content_types:
            raise CommandError(
                "Source and destination content-type schemas differ; refusing "
                "to import incompatible authorization data."
            )

        source_permissions = set(
            permission._base_manager.using(SOURCE_ALIAS).values_list(
                "codename", "content_type__app_label", "content_type__model"
            )
        )
        target_permissions = set(
            permission._base_manager.using("default").values_list(
                "codename", "content_type__app_label", "content_type__model"
            )
        )
        if source_permissions != target_permissions:
            raise CommandError(
                "Source and destination permission schemas differ; refusing "
                "to import incompatible authorization data."
            )

    def _remove_generated_auth_rows(self):
        apps.get_model("auth", "Permission")._base_manager.using(
            "default"
        ).all().delete()
        apps.get_model("contenttypes", "ContentType")._base_manager.using(
            "default"
        ).all().delete()

    def _assert_model_counts(self):
        counts = []
        for model in apps.get_models():
            source_count = model._base_manager.using(SOURCE_ALIAS).count()
            target_count = model._base_manager.using("default").count()
            if source_count != target_count:
                raise CommandError(
                    f"Row-count mismatch for {model._meta.label}: "
                    f"source={source_count}, destination={target_count}."
                )
            counts.append((model._meta.label, source_count))
        return counts

    @staticmethod
    def _digest(path):
        digest = hashlib.sha256()
        with path.open("rb") as fixture:
            for chunk in iter(lambda: fixture.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
