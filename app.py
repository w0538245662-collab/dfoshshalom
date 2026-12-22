import hashlib
import hmac
import json
import os
import re
import unicodedata
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

API_BASE = "https://messengeragent.dev/api/v1"
ALLOWED_SENDERS = {"+972508885806", "+972538245662", "+972509968991"}
DEBT_LIST_REQUESTS = {"قائمة المديونين", "قائمة المدينين", "ارسل قائمة المديونين", "ارسل قائمة المدينين"}
PAYABLE_REQUEST = re.compile(r"(?:^|\s)(?:شك|شيك|شكات|شيكات|دفعة|دفعات)\s+(.+)")
MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
          "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")
MONTHLY_PAYABLES = re.compile(
    r"(?=.*(?:هذا الشهر|هالشهر))(?=.*(?:ادفع|ندفع|مستحق|دفعات|شكات|شيكات)).+"
)
DEBT_TOTAL_REQUEST = re.compile(r"(?:كم\s+)?(?:اجمالي|مجموع|كل)\s+(?:الديون|الديونات|ديون المديونين)")


def normalize_name(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    text = text.translate(str.maketrans("أإآى", "اااي")).replace("ـ", "")
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    return " ".join(text.strip(" ؟?").split())


def one_typo(left, right):
    if min(len(left), len(right)) < 5 or abs(len(left) - len(right)) > 1:
        return False
    if len(left) > len(right):
        left, right = right, left
    for index, (first, second) in enumerate(zip(left, right)):
        if first != second:
            if len(left) != len(right):
                return left[index:] == right[index + 1:]
            return (
                left[index + 1:] == right[index + 1:]
                or left[index:index + 2] == right[index:index + 2][::-1]
                and left[index + 2:] == right[index + 2:]
            )
    return len(left) != len(right)


def name_matches(query, names, *, allow_suffix=False, partial_name=False, strip_article=False):
    exact = []
    near = []
    for original in names:
        name = normalize_name(original)
        candidate = query
        if allow_suffix:
            candidate = " ".join(query.split()[:len(name.split())])
        if strip_article:
            name = name.removeprefix("ال")
            candidate = candidate.removeprefix("ال")
        if partial_name and " " in candidate:
            name = " ".join(name.split()[-len(candidate.split()):])
        if name == candidate:
            exact.append(original)
        elif one_typo(name, candidate):
            near.append(original)
    return exact or near


def monthly_payables(payables, today):
    month = MONTHS[today.month - 1]
    month_row = re.compile(rf"(\d{{1,2}}) {month} {today.year} — ([\d,]+) ₪")
    rows = []
    for schedule in set(payables.values()):
        heading, *lines = schedule.splitlines()
        supplier = heading.split(" — ", 1)[0]
        for line in lines:
            match = month_row.fullmatch(line)
            if match:
                rows.append((int(match[1]), supplier, int(match[2].replace(",", ""))))
    if not rows:
        return f"لا توجد دفعات صادرة مسجّلة لشهر {month} {today.year}."
    result = [f"دفعات مطبعة السلام المستحقة — {month} {today.year}"]
    result.extend(f"{day} {month} — {supplier}: {amount:,} ₪"
                  for day, supplier, amount in sorted(rows))
    result.append(f"الإجمالي المسجّل: {sum(amount for _, _, amount in rows):,} ₪")
    return "\n".join(result)


def debt_answer(message):
    raw_text = message.get("text")
    if message.get("type") != "text" or not isinstance(raw_text, str):
        return None
    query = normalize_name(raw_text)
    monthly = MONTHLY_PAYABLES.fullmatch(query)
    payable_lookup = None if monthly else PAYABLE_REQUEST.search(query)
    payable_source = os.environ.get("PRINT_PAYABLES_JSON")
    if monthly or payable_lookup or payable_source:
        try:
            payables = json.loads(payable_source or "{}")
            if not isinstance(payables, dict) or not all(
                isinstance(schedule, str) and schedule.strip() for schedule in payables.values()
            ):
                raise ValueError("Invalid payable data")
        except (ValueError, RecursionError):
            payables = {}
            if monthly or payable_lookup:
                return "سجل الدفعات المستحقة غير متاح حاليًا."
        if monthly:
            if not payable_source:
                return "سجل الدفعات المستحقة غير متاح حاليًا."
            return monthly_payables(payables, datetime.now(ZoneInfo("Asia/Jerusalem")).date())
        name = payable_lookup[1] if payable_lookup else query
        suppliers = name_matches(name, payables, allow_suffix=bool(payable_lookup), strip_article=True)
        answers = {payables[supplier] for supplier in suppliers if isinstance(payables[supplier], str)}
        if len(answers) == 1:
            return answers.pop()
        if answers:
            return "وجدت أكثر من اسم قريب. أرسل اسم المستفيد الكامل."
        if payable_lookup:
            return "لم أجد دفعات مستحقة بهذا الاسم."
    is_list = query in DEBT_LIST_REQUESTS
    is_debt_total = DEBT_TOTAL_REQUEST.fullmatch(query)
    lookup = re.fullmatch(
        r"(?:رصيد|دين|كم دين|كم حساب|كم المبلغ على|(?:قديش|كم|ديش) (?:ظل|بقي|باقي) على)\s*[:：]?\s+(.+)",
        query,
    )
    source = os.environ.get("PRINT_DEBTS_JSON")
    if not source:
        return "سجل الديون غير متاح حاليًا." if is_list or is_debt_total or lookup else None
    try:
        debts = json.loads(source)
        if not isinstance(debts, dict) or not all(
            name.strip() and type(balance) is int and balance >= 0
            for name, balance in debts.items()
        ):
            raise ValueError("Invalid debt data")
    except (ValueError, RecursionError):
        return "سجل الديون غير متاح حاليًا." if is_list or is_debt_total or lookup else None

    if is_debt_total:
        return f"إجمالي ديون الزبائن المتبقية والمسجّلة: {sum(debts.values()):,} ₪."

    if is_list:
        open_debts = [(name, balance) for name, balance in debts.items() if balance > 0]
        lines = ["مطبعة السلام | قائمة المديونين"]
        lines.extend(f"{name} — {balance:,} ₪" for name, balance in open_debts)
        lines.append(f"الإجمالي — {sum(balance for _, balance in open_debts):,} ₪")
        response = "\n".join(lines)
        if len(response) > 4000:
            return "القائمة طويلة. اطلب رصيد زبون بالاسم."
        return response

    wanted = lookup[1] if lookup else query
    matches = name_matches(wanted, debts)
    if not matches and lookup:
        matches = name_matches(wanted, debts, partial_name=True)
    if len(matches) == 1:
        name = matches[0]
        return f"{name} — الرصيد المتبقي {debts[name]:,} ₪"
    if matches:
        return "وجدت أكثر من اسم قريب. أرسل اسم الزبون الكامل."
    return "لم أجد الاسم. أرسل اسم الزبون الكامل كما يظهر في القائمة." if lookup else None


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


def send_reply(api_key, account_id, chat_id, message_id, text):
    identity = json.dumps([account_id, chat_id, message_id], separators=(",", ":"))
    key = "print-reply-" + hashlib.sha256(identity.encode()).hexdigest()
    account = quote(account_id, safe="")
    chat = quote(chat_id, safe="")
    request = Request(
        f"{API_BASE}/accounts/{account}/conversations/{chat}/messages",
        data=json.dumps({"text": text}, ensure_ascii=False).encode("utf-8"),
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

        reply = debt_answer(message)
        if reply is None and message.get("type") == "text" and isinstance(message.get("text"), str):
            reply = ("لم أجد جوابًا لهذا الطلب في البيانات المسجّلة. "
                     "اكتب اسم الزبون أو المورد، أو حدّد نوع المعلومة المطلوبة.")
        if reply is None:
            self.send_response(204)
            self.end_headers()
            return

        try:
            sent = send_reply(
                api_key, account_id, message["conversationId"], message_id, reply
            )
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
