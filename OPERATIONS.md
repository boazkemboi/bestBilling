# ISP operations

## Initial deployment

1. Configure a persistent `BA_ENCRYPTION_KEYS` value before saving router, M-Pesa, SMS, or WhatsApp credentials. Generate a Fernet key once and store it in the deployment's secret manager; do not commit it or regenerate it when the application restarts. For key rotation, put the new key first and retain old keys after it until encrypted values have been re-encrypted.
2. Set `MPESA_CALLBACK_URL` to the public HTTPS callback endpoint and keep `MPESA_ALLOW_SHARED_CREDENTIALS=False`. Each ISP must configure its own Daraja credentials under **Settings → Payment setup**.
3. Configure the Django email backend and `DEFAULT_FROM_EMAIL` if payment, router-failure, or expiry notices should be delivered.
4. Apply schema migrations and check the deployment:

   ```powershell
   .\venv\Scripts\python.exe manage.py migrate
   .\venv\Scripts\python.exe manage.py check
   ```

5. In each tenant, configure Africa's Talking and/or Meta WhatsApp credentials under **Messaging → SMS / WhatsApp setup**. The account must have messaging consent before subscriber messages can be sent.

Public checkout verification and M-Pesa receipt redemption confirm payment but do not disclose subscriber credentials. Ensure support staff can securely reset credentials for customers who cannot sign in; do not send passwords through unverified channels.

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
