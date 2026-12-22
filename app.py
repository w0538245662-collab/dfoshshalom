import hashlib
import hmac
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

API_BASE = "https://messengeragent.dev/api/v1"
ALLOWED_SENDERS = {"+972508885806", "+972538245662", "+972509968991"}
REPLY_TEXT = "استلمت جاهز"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def direct_sender(message):
    sender = message.get("sender")
    chat_id = message.get("conversationId")
    if not isinstance(sender, dict) or not isinstance(chat_id, str):
        return None

    # Only reply to direct WhatsApp chats whose sender matches the chat.
    match = re.fullmatch(r"(9725[0-9]{8})@c\.us", chat_id)
    if not match or sender.get("id") != chat_id:
        return None

    phone = "+" + match[1]
    if "phone" in sender and sender["phone"] != phone:
        return None
    return phone


def send_reply(api_key, account_id, chat_id, message_id):
    identity = json.dumps([account_id, chat_id, message_id], separators=(",", ":"))
    key = "print-reply-" + hashlib.sha256(identity.encode()).hexdigest()
    account = quote(account_id, safe="")
    chat = quote(chat_id, safe="")
    request = Request(
        f"{API_BASE}/accounts/{account}/conversations/{chat}/messages",
        data=json.dumps({"text": REPLY_TEXT}, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Idempotency-Key": key,
        },
        method="POST",
    )
    with build_opener(NoRedirect).open(request, timeout=8) as response:
        return response.status == 201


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
        expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        signature = self.headers.get("X-AgentMessenger-Signature", "")
        if not signature.isascii() or not hmac.compare_digest(signature, expected):
            self.send_error(403)
            return

        try:
            event = json.loads(body)
        except (ValueError, RecursionError):
            self.send_error(400)
            return
        if not isinstance(event, dict):
            self.send_error(400)
            return
        if event.get("type") == "ping":
            self.send_response(200)
            self.end_headers()
            return

        account_id = os.environ.get("PRINT_WHATSAPP_ACCOUNT_ID")
        api_key = os.environ.get("MESSENGER_AGENT_API_KEY")
        if not account_id or not api_key:
            self.send_error(503)
            return

        message = event.get("message")
        if (
            event.get("type") != "message.received"
            or event.get("channel") != "whatsapp"
            or event.get("accountId") != account_id
            or not isinstance(message, dict)
            or message.get("direction") != "inbound"
            or message.get("fromMe") is not False
            or direct_sender(message) not in ALLOWED_SENDERS
        ):
            self.send_response(204)
            self.end_headers()
            return

        message_id = message.get("id")
        if not isinstance(message_id, str) or not message_id.strip():
            self.send_error(400)
            return

        try:
            sent = send_reply(api_key, account_id, message["conversationId"], message_id)
        except (URLError, OSError) as error:
            self.log_error("Reply failed (upstream status %s)", getattr(error, "code", "unavailable"))
            sent = False
        if not sent:
            self.send_error(503)
            return

        self.send_response(200)
        self.end_headers()


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), Handler).serve_forever()
