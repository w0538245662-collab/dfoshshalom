import os
import hmac
import hashlib
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from google.oauth2 import service_account
from googleapiclient.discovery import build

def save_event(body):
    credentials = service_account.Credentials.from_service_account_file(
        "/etc/secrets/google-credentials.json",
        scopes=["https://www.googleapis.com/auth/spreadsheets"]
    )

    sheets = build(
        "sheets", "v4",
        credentials=credentials,
        cache_discovery=False
    ).spreadsheets().values()

    spreadsheet_id = "1ts9JZeW1RsQOXP9vvTNDTLv0mG7vdlEZxebr80-zddo"
    event_id = hashlib.sha256(body).hexdigest()

    existing = sheets.get(
        spreadsheetId=spreadsheet_id,
        range="Inbox!A:A"
    ).execute().get("values", [])

    if any(row and row[0] == event_id for row in existing):
        return

    payload = json.loads(body)
    data = json.dumps(payload, ensure_ascii=False)

    sheets.append(
        spreadsheetId=spreadsheet_id,
        range="Inbox!A:D",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": [[
            event_id,
            datetime.now(timezone.utc).isoformat(),
            data,
            "Pending review"
        ]]}
    ).execute()


class Handler(BaseHTTPRequestHandler):

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Alsalam Webhook Online")

    def do_POST(self):
        if self.path != "/webhook":
            self.send_error(404)
            return

        secret = os.environ.get("WEBHOOK_SECRET")
        if not secret:
            self.send_error(503)
            return

        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error(400)
            return

        if not 0 < size <= 1048576:
            self.send_error(400)
            return

        body = self.rfile.read(size)

        signature = self.headers.get(
            "X-AgentMessenger-Signature", ""
        )

        expected = "sha256=" + hmac.new(
            secret.encode(), body, hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(signature, expected):
            self.send_error(403)
            return

        try:
            save_event(body)
        except Exception as error:
            print("Storage error:", type(error).__name__, flush=True)
            self.send_error(503, "Storage failed")
            return

        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")


HTTPServer(
    ("0.0.0.0", int(os.environ.get("PORT", "10000"))),
    Handler
).serve_forever()
