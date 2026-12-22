import os
import hmac
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer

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

        size = int(self.headers.get("Content-Length", "0"))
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

        self.send_error(503, "Storage not configured")

HTTPServer(
    ("0.0.0.0", int(os.environ.get("PORT", "10000"))),
    Handler
).serve_forever()
