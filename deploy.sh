#!/usr/bin/env bash
set -euo pipefail

# Deploy Immo Lab El Mourouj Agent as a Google Cloud Run Job + Cloud Scheduler.
#
# Required env vars:
#   PROJECT_ID      Your Google Cloud project ID
# Optional env vars:
#   REGION          Cloud Run region (default: europe-west1)
#   JOB_NAME        Cloud Run job name (default: immo-lab-mourouj-agent)
#   SCHEDULE        Cron schedule (default: "0 9,13,21 * * *" = daily at 9:00 AM, 1:00 PM and 9:00 PM)
#   TIME_ZONE       Scheduler timezone (default: "Africa/Tunis")
#   MAX_AGE_DAYS    Max listing age in days (default: 30)
#   RESIDENTIAL_ONLY "true" or "false" (default: false)

PROJECT_ID="${PROJECT_ID:?Set PROJECT_ID first, e.g. export PROJECT_ID=my-gcp-project}"
REGION="${REGION:-europe-west1}"
JOB_NAME="${JOB_NAME:-immo-lab-mourouj-agent}"
SCHEDULER_NAME="${SCHEDULER_NAME:-${JOB_NAME}-schedule}"
SCHEDULE="${SCHEDULE:-0 9,13,21 * * *}"
TIME_ZONE="${TIME_ZONE:-Africa/Tunis}"
MAX_AGE_DAYS="${MAX_AGE_DAYS:-30}"
RESIDENTIAL_ONLY="${RESIDENTIAL_ONLY:-false}"

SA_NAME="${JOB_NAME}-sa"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "==> 1. Enabling required Google Cloud APIs..."
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  cloudscheduler.googleapis.com \
  secretmanager.googleapis.com \
  --project="${PROJECT_ID}"

echo "==> 2. Checking Secret Manager secret 'immo-lab-mcp-token'..."
if ! gcloud secrets describe immo-lab-mcp-token --project="${PROJECT_ID}" >/dev/null 2>&1; then
  echo "Create the secret first with your rotated token:"
  echo "  printf 'YOUR_NEW_TOKEN' | gcloud secrets create immo-lab-mcp-token --data-file=- --project=${PROJECT_ID}"
  exit 1
fi

echo "==> 3. Creating service account (if missing)..."
if ! gcloud iam service-accounts describe "${SA_EMAIL}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud iam service-accounts create "${SA_NAME}" \
    --display-name="Immo Lab Mourouj Agent" \
    --project="${PROJECT_ID}"
fi

echo "==> 4. Granting Secret Manager & Cloud Run Invoker roles..."
gcloud secrets add-iam-policy-binding immo-lab-mcp-token \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor" \
  --project="${PROJECT_ID}" >/dev/null

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/run.invoker" >/dev/null

# Optional notification secrets (attached automatically if they exist)
SECRET_FLAGS="IMMO_LAB_MCP_TOKEN=immo-lab-mcp-token:latest"
for pair in \
  "TELEGRAM_BOT_TOKEN=telegram-bot-token" \
  "TELEGRAM_CHAT_ID=telegram-chat-id" \
  "WEBHOOK_URL=immo-lab-webhook-url" \
  "SMTP_PASSWORD=immo-lab-smtp-password"
do
  ENV_NAME="${pair%%=*}"
  SEC_NAME="${pair##*=}"
  if gcloud secrets describe "${SEC_NAME}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
    gcloud secrets add-iam-policy-binding "${SEC_NAME}" \
      --member="serviceAccount:${SA_EMAIL}" \
      --role="roles/secretmanager.secretAccessor" \
      --project="${PROJECT_ID}" >/dev/null
    SECRET_FLAGS="${SECRET_FLAGS},${ENV_NAME}=${SEC_NAME}:latest"
  fi
done

echo "==> 5. Deploying Cloud Run Job from source..."
gcloud run jobs deploy "${JOB_NAME}" \
  --source="." \
  --region="${REGION}" \
  --project="${PROJECT_ID}" \
  --service-account="${SA_EMAIL}" \
  --set-env-vars="IMMO_LAB_MCP_URL=https://immo-lab-crm.ai.studio/mcp,MAX_AGE_DAYS=${MAX_AGE_DAYS},RESIDENTIAL_ONLY=${RESIDENTIAL_ONLY}" \
  --set-secrets="${SECRET_FLAGS}" \
  --task-timeout="300" \
  --max-retries="1"

echo "==> 6. Creating/updating Cloud Scheduler trigger (${SCHEDULE} ${TIME_ZONE})..."
JOB_URI="https://${REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/${PROJECT_ID}/jobs/${JOB_NAME}:run"

if gcloud scheduler jobs describe "${SCHEDULER_NAME}" --location="${REGION}" --project="${PROJECT_ID}" >/dev/null 2>&1; then
  gcloud scheduler jobs update http "${SCHEDULER_NAME}" \
    --location="${REGION}" \
    --project="${PROJECT_ID}" \
    --schedule="${SCHEDULE}" \
    --time-zone="${TIME_ZONE}" \
    --uri="${JOB_URI}" \
    --http-method="POST" \
    --oauth-service-account-email="${SA_EMAIL}"
else
  gcloud scheduler jobs create http "${SCHEDULER_NAME}" \
    --location="${REGION}" \
    --project="${PROJECT_ID}" \
    --schedule="${SCHEDULE}" \
    --time-zone="${TIME_ZONE}" \
    --uri="${JOB_URI}" \
    --http-method="POST" \
    --oauth-service-account-email="${SA_EMAIL}"
fi

echo "==> Done! Test run now with:"
echo "  gcloud run jobs execute ${JOB_NAME} --region=${REGION} --project=${PROJECT_ID}"
