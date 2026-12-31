# Immo Lab — El Mourouj Automated Prospecting Agent (Google Cloud)

Zero-dependency Python 3.12 **Cloud Run Job** triggered by **Cloud Scheduler** that automatically:
1. Scrapes **Tayara** El Mourouj 1, 3–6 listings (Mourouj 2 excluded) published in the last **30 days** (`MAX_AGE_DAYS`).
2. Filters out **agencies, boutiques, promoters, non-El Mourouj cities**, and placeholder noise.
3. Connects to **Immo Lab CRM MCP** (`https://immo-lab-crm.ai.studio/mcp`) and deduplicates against existing prospects (by phone & link).
4. Adds new direct-owner prospects (`RENT` and `SALE`) with photo CDN URLs stored in `notes`.
5. Sends you a notification summarizing the new prospects to check (**Telegram**, **Webhook**, or **SMTP Email**).

## Quick Test (Local Dry Run)

```bash
python3 main.py --dry-run
```

## Deploy to Google Cloud

1. **Rotate** your MCP token at `https://immo-lab-crm.ai.studio/#/mcp`.
2. Store it in **Secret Manager**:
   ```bash
   export PROJECT_ID="your-gcp-project-id"
   printf 'YOUR_NEW_MCP_TOKEN' | gcloud secrets create immo-lab-mcp-token --data-file=- --project="$PROJECT_ID"
   ```
3. *(Optional)* Add **Telegram** notifications (recommended):
   ```bash
   printf 'YOUR_BOT_TOKEN' | gcloud secrets create telegram-bot-token --data-file=- --project="$PROJECT_ID"
   printf 'YOUR_CHAT_ID' | gcloud secrets create telegram-chat-id --data-file=- --project="$PROJECT_ID"
   ```
4. Deploy the Cloud Run Job + Cloud Scheduler (daily at 9:00 AM, 1:00 PM, and 9:00 PM in `Africa/Tunis`):
   ```bash
   chmod +x deploy.sh
   ./deploy.sh
   ```
5. Trigger a manual test run:
   ```bash
   gcloud run jobs execute immo-lab-mourouj-agent --region=europe-west1 --project="$PROJECT_ID"
   ```

## Environment Variables
| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `IMMO_LAB_MCP_URL` | `https://immo-lab-crm.ai.studio/mcp` | Immo Lab CRM MCP endpoint |
| `IMMO_LAB_MCP_TOKEN` | *(Secret Manager)* | Bearer token for MCP |
| `MAX_AGE_DAYS` | `30` | Max listing age in days |
| `RESIDENTIAL_ONLY` | `false` | Set `true` to skip commercial & land |
| `MAX_NEW_PER_RUN` | `25` | Safety cap per run |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | *(optional)* | Telegram alerts |
| `WEBHOOK_URL` | *(optional)* | Generic JSON webhook (Zapier/Make/n8n/Slack) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `NOTIFY_EMAIL_TO` | *(optional)* | Email alerts |
