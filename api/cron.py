"""Vercel Serverless Function entrypoint for scheduled El Mourouj prospecting."""

from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

# Ensure repo root is importable when Vercel runs /api/cron.py
ROOT_DIR = str(Path(__file__).resolve().parent.parent)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from main import run_agent  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        cron_secret = os.environ.get("CRON_SECRET", "").strip()
        if cron_secret:
            auth = self.headers.get("Authorization", "")
            if auth != f"Bearer {cron_secret}":
                self._send_json(401, {"ok": False, "error": "Unauthorized"})
                return

        max_age_days = int(os.environ.get("MAX_AGE_DAYS", "30"))
        residential_only = os.environ.get("RESIDENTIAL_ONLY", "false").lower() == "true"
        max_new_per_run = int(os.environ.get("MAX_NEW_PER_RUN", "25"))

        try:
            code = run_agent(
                dry_run=False,
                max_age_days=max_age_days,
                residential_only=residential_only,
                max_new_per_run=max_new_per_run,
            )
            self._send_json(200 if code == 0 else 500, {"ok": code == 0, "exitCode": code})
        except Exception as exc:
            self._send_json(500, {"ok": False, "error": str(exc)})

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
