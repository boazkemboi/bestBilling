# ISP operations

## ISP onboarding and SaaS billing

- ISPs can submit a registration from the BestAllies home page. New tenants remain pending and cannot use the ISP dashboard until a platform administrator approves them.
- Review registrations under **Platform → ISPs → Pending**. Approve an ISP, then assign a trial/subscription, or have the approved ISP choose a plan and pay from **Subscription & billing**. Rejecting a registration marks it rejected without deleting its record.
- After approval, an ISP owner/admin can initiate SaaS subscription payment from **Subscription & billing**. A confirmed M-Pesa callback activates or extends the subscription; when the subscription had suspended the tenant, successful payment restores dashboard access. Failed payments do not restore access.
- Suspended tenants can submit a reactivation request for the platform dashboard queue. Record a manual payment or confirm an eligible active subscription before using the platform **Reactivate** action. A deliberate administrator suspension cannot be bypassed by tenant payment.
- SaaS M-Pesa uses the existing `MPESA_*` environment credentials until custom credentials are saved under **Platform → SaaS M-Pesa**. Custom credentials are encrypted at rest and require a persistent `BA_ENCRYPTION_KEYS` deployment secret. Custom settings replace the environment fallback when enabled.
- Keep `MPESA_CALLBACK_URL` pointed at the public HTTPS `/api/mpesa/callback/` endpoint. This callback handles both ISP subscriber payments and BestBilling subscription payments.

## Initial deployment

1. Configure a persistent `BA_ENCRYPTION_KEYS` value before saving router, M-Pesa, SMS, or WhatsApp credentials. Generate a Fernet key once and store it in the deployment's secret manager; do not commit it or regenerate it when the application restarts. For key rotation, put the new key first and retain old keys after it until encrypted values have been re-encrypted.
2. Set `MPESA_CALLBACK_URL` to the public HTTPS callback endpoint and keep `MPESA_ALLOW_SHARED_CREDENTIALS=False`. Each ISP must configure its own Daraja credentials under **Settings → Payment setup**.
3. Configure the Django email backend and `DEFAULT_FROM_EMAIL` if payment, router-failure, or expiry notices should be delivered.
4. Configure a PostgreSQL `DATABASE_URL`, apply schema migrations, and check the deployment:

   ```powershell
   .\venv\Scripts\python.exe manage.py migrate
   .\venv\Scripts\python.exe manage.py check
   ```

5. In each tenant, configure Africa's Talking and/or Meta WhatsApp credentials under **Messaging → SMS / WhatsApp setup**. The account must have messaging consent before subscriber messages can be sent.

Public checkout verification and M-Pesa receipt redemption confirm payment but do not disclose subscriber credentials. Ensure support staff can securely reset credentials for customers who cannot sign in; do not send passwords through unverified channels.

## PostgreSQL configuration

The application requires PostgreSQL. It will refuse to start if `DATABASE_URL` is
missing or uses a non-PostgreSQL scheme. Local development and each production
environment must have their own database URL and credentials; never reuse a
production URL locally or commit `.env` files. `.env.example` contains a local
template only. Set `DATABASE_SSL_REQUIRE=False` only for a trusted local
PostgreSQL instance without TLS; production defaults to requiring TLS.

For local development on Windows, provision a dedicated least-privilege role and
database using the local PostgreSQL administrator:

```powershell
& 'C:\Program Files\PostgreSQL\19\bin\createuser.exe' --pwprompt bestbilling_local
& 'C:\Program Files\PostgreSQL\19\bin\createdb.exe' --owner=bestbilling_local bestbilling_local
Copy-Item .env.example .env
```

Edit `.env` to set a fresh `DJANGO_SECRET_KEY`, the prompted PostgreSQL role
password in `DATABASE_URL` (URL-encode special characters), a valid
`BA_ENCRYPTION_KEYS` value, and other local settings. Restrict access to `.env`.
Then install dependencies and initialize the local database:

```powershell
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py test
```

For the migration rehearsal, provision a separate local test role/database. The
test role needs `CREATEDB` because Django creates a disposable test database;
do not grant that privilege to the production runtime role:

```powershell
& 'C:\Program Files\PostgreSQL\19\bin\createuser.exe' --createdb --pwprompt bestbilling_test
& 'C:\Program Files\PostgreSQL\19\bin\createdb.exe' --owner=bestbilling_test bestbilling_migration_test
```

## SQLite production-data migration and cutover

This is a manual, approval-gated procedure. Do not change production application
environment variables, restart production services, or begin serving writes on
PostgreSQL until the separate-database rehearsal, application tests, and explicit
cutover approval are complete. Do not run `flush`, drop/recreate production
tables, or overwrite either SQLite file. The downloaded `db.sqlite3.backup` is
the authoritative import source; preserve it and the existing production
`db.sqlite3` unchanged until PostgreSQL operation has been fully verified.

### 1. Prepare and rehearse in a separate PostgreSQL database

Use a dedicated non-production PostgreSQL role/database and a `DATABASE_URL`
that points only to that database. Never put production credentials in a local
`.env`. The import command requires the exact target database name, refuses a
non-PostgreSQL or non-empty application database, opens the SQLite source
read-only, checks source integrity/foreign keys and migration state, checks
destination migration state, compares generated content-type/permission
schemas, then verifies every model count and serialized record and checks PostgreSQL
constraints. Because `core.0012` seeds one default tenant/domain when Django
migrations run, the importer replaces only those exact migration-created rows
inside its transaction and only after confirming equivalent rows exist in the
source and all other destination application tables are empty. It also replaces
only migration-generated content-type/permission rows within that transaction
so the source primary keys and permission relationships can be preserved. Any
failed verification rolls back the import.

From the project directory, after setting the local test database URL:

```powershell
$env:DATABASE_URL = 'postgresql://bestbilling_test:<URL-encoded-password>@127.0.0.1:5432/bestbilling_migration_test'
$env:DATABASE_SSL_REQUIRE = 'False'
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe manage.py migrate --noinput
.\venv\Scripts\python.exe manage.py import_sqlite_backup --source .\db.sqlite3.backup --expected-database bestbilling_migration_test
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py test
```

Run the import command only against a newly provisioned, empty test database.
Review its success output before continuing. Verify tenant isolation and payment
processing with the existing focused tests as well as the full suite. Exercise
the application against the test database and a payment-provider sandbox; do
not send real payment requests for this verification.

### 2. Provision production PostgreSQL without touching the application

On the production EC2 host, provision a dedicated database role and database
through the local PostgreSQL administrator. Use a unique generated password;
do not place it in shell history or source control. For example, on a host using
the `postgres` OS account:

```sh
sudo apt-get update
sudo apt-get install -y postgresql postgresql-contrib
pg_lsclusters
pg_isready -h 127.0.0.1 -p 5432
sudo -u postgres createuser --pwprompt bestbilling_app
sudo -u postgres createdb --owner=bestbilling_app bestbilling_prod
```

Store the production-only `DATABASE_URL`, `DATABASE_SSL_REQUIRE=True`,
`DJANGO_SECRET_KEY`, and `BA_ENCRYPTION_KEYS` in the deployment secret manager
or the existing `.env` file, which must be readable by the Gunicorn service user
and restricted to that user (for example, `chown ubuntu:ubuntu .env` and
`chmod 600 .env`). A root-only environment file will not work unless the service
is explicitly configured to read it. The URL must point only to
`bestbilling_prod`; use the deployment's actual hostname, role, and
URL-encoded password. Keep PostgreSQL bound to loopback when it shares the EC2
host, and verify that the application's connection uses TLS. Do not edit Nginx,
DNS, Gunicorn configuration, payment integrations, or production service state
as part of database preparation.

Transfer the authoritative backup to a restricted staging location on EC2 (do
not copy it over the deployed database):

```powershell
scp .\db.sqlite3.backup <ec2-user>@<ec2-host>:/tmp/bestbilling-authoritative.sqlite3
Get-FileHash .\db.sqlite3.backup -Algorithm SHA256
ssh <ec2-user>@<ec2-host> sha256sum /tmp/bestbilling-authoritative.sqlite3
ssh <ec2-user>@<ec2-host> chmod 600 /tmp/bestbilling-authoritative.sqlite3
```

Confirm the transferred file's SHA-256 matches the local backup before using
it. Preserve both SQLite files and the staged copy. Install the release's
requirements and apply Django migrations only to the new PostgreSQL database:

```sh
cd <release-directory>
set -a
. <production-environment-file>
set +a
python -m pip install -r requirements.txt
python manage.py migrate --noinput
python manage.py import_sqlite_backup \
  --source /tmp/bestbilling-authoritative.sqlite3 \
  --expected-database bestbilling_prod
python manage.py check
```

Review the import success output and record the backup hash, PostgreSQL backup,
test results from the separate rehearsal, and row-count/data-integrity
verification. Do not run the test suite against the production database.
Before cutover,
perform an application-level read-only smoke test of tenants, customer lists,
router associations, and historical payments. Use the existing tenant-isolation
and payment tests; production payment processing itself is not part of this
procedure. Stop here and obtain explicit approval before changing the
production application's environment or restarting any production service.

### 3. Approved cutover and rollback

After approval, use the deployment's existing process to set
`DATABASE_URL` to `bestbilling_prod` and restart the application. This migration
does not authorize changes to DNS, Nginx, Gunicorn definitions, scheduled jobs,
or payment integrations. Keep the prior application release, its original
environment, and both SQLite files intact. Verify health, tenant isolation,
read/write behavior, payment-record visibility, and payment-provider sandbox
behavior before declaring production complete.

Before PostgreSQL accepts application writes, rollback is to restore the prior
release and its prior SQLite environment; do not delete or overwrite PostgreSQL.
After PostgreSQL accepts writes, switching back to the SQLite snapshot would
lose those writes. In that case, keep PostgreSQL serving, take a PostgreSQL
backup, and require an explicitly approved reconciliation/rollback plan before
switching databases. Do not imply that changing `DATABASE_URL` alone is a
safe post-write rollback.

### 4. PostgreSQL backups and restore

Create encrypted, access-restricted PostgreSQL custom-format backups and store
them outside the application/web root. Run these on the database host with the
production environment loaded. Configure a root-owned libpq password file or
secret-managed `PGPASSFILE` with mode `0600`; keep the password out of command
arguments and shell history. Use GPG symmetric encryption; enter its backup
passphrase interactively for a manual backup, or use a protected passphrase file
for automation. Escrow the passphrase separately from the host and backup:

```sh
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=bestbilling_app
export PGPASSFILE=/etc/bestbilling/pgpass
export PGSSLMODE=require
umask 077
stamp=$(date -u +%Y%m%dT%H%M%SZ)
backup=/secure-backups/bestbilling-$stamp.dump.gpg
pg_dump --format=custom --no-owner --dbname=bestbilling_prod |
  gpg --symmetric --cipher-algo AES256 --output="$backup"
chmod 600 "$backup"
gpg --decrypt "$backup" | pg_restore --list
```

For unattended backups, use a root-owned passphrase file with mode `0600` and
the following GPG options; never put the passphrase in a command-line argument,
application `.env`, or the backup directory. Escrow the passphrase off-host.
Test restores into a separate, newly provisioned database; do not restore over
the live production database as a routine test:

```sh
pg_dump --format=custom --no-owner --dbname=bestbilling_prod |
  gpg --batch --pinentry-mode loopback \
    --passphrase-file /etc/bestbilling/backup.pass \
    --symmetric --cipher-algo AES256 --output="$backup"
chmod 600 "$backup"
```

```sh
sudo -u postgres createdb --owner=bestbilling_app bestbilling_restore_test
gpg --decrypt /secure-backups/<backup-file>.dump.gpg |
  pg_restore --no-owner --dbname=bestbilling_restore_test
```

After restoring, run `python manage.py check` with `DATABASE_URL` pointed at the
restore-test database and validate representative tenant/payment records. Keep
retention, encryption, access controls, off-host copies, and restore drills
under the normal production backup policy. SQLite source files should be
archived read-only until the production PostgreSQL system and its backups are
fully verified.

## Scheduled commands

Use the deployment's scheduler (for example, Windows Task Scheduler) to run:

```powershell
.\venv\Scripts\python.exe manage.py dispatch_isp_messages --limit 25
```

Run this frequently to deliver queued bulk messages. The command processes at most 100 records per invocation; increase the limit or schedule repeated runs when needed. A message is marked accepted only when the provider accepts it; this is not a delivery receipt.

Run expiry notices once daily:

```powershell
.\venv\Scripts\python.exe manage.py send_isp_notifications --days 5 --limit 500
```

Notices are deduplicated per subscriber and expiry date. Delivery attempts and failures appear under **Settings → User notifications**.

## Backups and router access

- Download tenant backups from **System → Backup / restore** and store them outside the web root with restricted access.
- Backups are tied to the originating tenant ID and restore only missing records; existing records are never overwritten.
- Router passwords, subscriber passwords, M-Pesa secrets, SMS API keys, and WhatsApp tokens are excluded. Restored routers are disabled. Restored subscribers are inactive and require new credentials before activation. Re-enter provider/router secrets after restore.
- Configure MikroTik API reachability only from trusted application hosts or a private tunnel; do not expose router management ports publicly.
- Router controls in the app use tenant-scoped RouterOS API resources. Unsupported RouterOS WiFi profile operations remain unavailable rather than falling back to arbitrary terminal commands.
