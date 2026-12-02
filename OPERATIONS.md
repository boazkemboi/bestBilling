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

## PostgreSQL operations

Local development and EC2 production now use PostgreSQL exclusively through
`DATABASE_URL`; Django refuses to start with a missing or non-PostgreSQL URL.
The authoritative migration completed with 443 verified rows across 27 models,
including tenant, customer, router, user, and payment relationships. Both
SQLite database files have been retired from the local project and production
host. They are ignored by Git (`db.sqlite3*`) and must not be recreated for
normal development, deployment, backup, or rollback.

The one-time `import_sqlite_backup` management command is retained only for an
explicitly approved import from an external historical SQLite archive; it is
not part of normal application operation. Do not point the running application
at SQLite or switch back to a stale database snapshot after PostgreSQL writes.
Use PostgreSQL backups and a data-reconciliation plan for recovery.

### PostgreSQL backups and restore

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
under the normal production backup policy. Keep the GPG passphrase escrowed
separately from the database host and encrypted backup. Recovery uses PostgreSQL
dumps; do not recreate or depend on SQLite files.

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

## PWA and static files

Deployments must install `requirements.txt` and run `python manage.py collectstatic
--noinput`. WhiteNoise serves collected static assets with short cache lifetimes;
the root `/manifest.json` and `/sw.js` endpoints use revalidation headers. Confirm
these URLs and `/static/core/pwa/icons/icon-192.png` and
`/static/core/pwa/icons/icon-512.png` return successfully over the production
HTTPS hostname. The web server or reverse proxy must terminate TLS and provide
the forwarded HTTPS scheme configured in Django.

## Backups and router access

- Download tenant backups from **System → Backup / restore** and store them outside the web root with restricted access.
- Backups are tied to the originating tenant ID and restore only missing records; existing records are never overwritten.
- Router passwords, subscriber passwords, M-Pesa secrets, SMS API keys, and WhatsApp tokens are excluded. Restored routers are disabled. Restored subscribers are inactive and require new credentials before activation. Re-enter provider/router secrets after restore.
- Configure MikroTik API reachability only from trusted application hosts or a private tunnel; do not expose router management ports publicly.
- Router controls in the app use tenant-scoped RouterOS API resources. Unsupported RouterOS WiFi profile operations remain unavailable rather than falling back to arbitrary terminal commands.
