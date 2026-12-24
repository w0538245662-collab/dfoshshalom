import hashlib
import hmac
import json
import os
import re
import time
import unicodedata
from collections import OrderedDict
from datetime import datetime
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from assistant import AssistantUnavailable, claude_client, respond
from ledger import (Entry, LedgerUnavailable, SheetLedger, describe, parse_amount, parse_command,
                    parse_new_customer, project)

API_BASE = "https://messengeragent.dev/api/v1"
send_blocked_until = 0.0
# Messages are answered one at a time; a redelivery waits, then reuses the first reply.
message_lock = Lock()
recent_replies = OrderedDict()
ALLOWED_SENDERS = {"+972508885806", "+972538245662", "+972509968991"}
DEBT_LIST_REQUESTS = {"قائمة المديونين", "قائمة المدينين", "ارسل قائمة المديونين", "ارسل قائمة المدينين"}
PAYABLE_REQUEST = re.compile(r"(?:^|\s)(?:شك|شيك|شكات|شيكات|دفعة|دفعات)\s+(.+)")
MONTHS = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
          "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")
MONTHLY_PAYABLES = re.compile(
    r"(?=.*(?:هذا الشهر|هالشهر))(?=.*(?:ادفع|ندفع|مستحق|دفعات|شكات|شيكات)).+"
)
DEBT_TOTAL_REQUEST = re.compile(r"(?:كم\s+)?(?:اجمالي|مجموع|كل)\s+(?:الديون|الديونات|ديون المديونين)")
WORKERS_REQUEST = re.compile(
    r"(?:(?:ارسل|ارسلي|ابعث|ابعثلي|اعطيني|اعطني|هات|بدي|اريد|ما هي|شو|ايش)\s+(?:لي\s+)?)?"
    r"(?:(?:اسماء|اسامي|قائمة|مين|من|من هم|مين هم)\s+)?"
    r"(?:العمال|الموظفين|عمال المطبعة|موظفين المطبعة|عمال مطبعة السلام)"
)
LEDGER_HELP = (
    "للتسجيل، استخدم إحدى الصيغ:\n"
    "زبون جديد | الاسم\nدين جديد | الاسم | المبلغ\n"
    "مقبوض | الاسم | المبلغ\nشيك مستلم | الاسم | المبلغ\n"
    "شغل جديد | الاسم | التفاصيل | السعر | تاريخ التسليم (اختياري)\n"
    "تسجيل سعر | البند | المبلغ\nمنتج جديد | الاسم | الوحدة | السعر"
)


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


def debt_answer(message, balances=None):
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
        # normalize_name turns "على" into "علي", which is also a first name.
        r"(?:(?:رصيد|دين|كم دين|كم رصيد|كم حساب)\s*[:：]?"
        r"|(?:قديش|كم|ديش) (?:المبلغ|حساب|(?:ظل|بقي|باقي|الباقي)(?: حساب)?)(?= علي ))\s+(.+)",
        query,
    )
    try:
        debts = balances if balances is not None else json.loads(os.environ.get("PRINT_DEBTS_JSON", "{}"))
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
    matches = []
    if lookup and wanted.startswith("علي "):
        if "على" not in raw_text:
            matches = name_matches(wanted, debts)
        if not matches:
            wanted = wanted.removeprefix("علي ")
    matches = matches or name_matches(wanted, debts)
    if not matches and lookup:
        matches = name_matches(wanted, debts, partial_name=True)
    if len(matches) == 1:
        name = matches[0]
        return f"{name} — الرصيد المتبقي {debts[name]:,} ₪"
    if matches:
        return "وجدت أكثر من اسم قريب. أرسل اسم الزبون الكامل."
    return "لم أجد الاسم. أرسل اسم الزبون الكامل كما يظهر في القائمة." if lookup else None


@lru_cache(maxsize=1)
def sheet_ledger(spreadsheet_id):
    return SheetLedger(spreadsheet_id)


def ledger_reply(message, event_key, sender):
    text = message.get("text")
    if message.get("type") != "text" or not isinstance(text, str):
        return None, None
    query = normalize_name(text)
    if query == "طريقة التسجيل":
        return LEDGER_HELP, None
    try:
        opening = parse_new_customer(text)
        command = (*opening, "", "", False) if opening else parse_command(text, normalize_name)
    except ValueError as error:
        return str(error), None

    spreadsheet_id = os.environ.get("PRINT_LEDGER_SHEET_ID")
    parts = [field.strip() for field in text.split("|")]
    adding_product = normalize_name(parts[0]) == "منتج جديد"
    asking_workers = WORKERS_REQUEST.fullmatch(query)
    if not spreadsheet_id:
        if asking_workers:
            return "سجل العمال غير متاح حاليًا.", None
        return ("التسجيل الدائم غير متاح حاليًا." if command or adding_product else None), None
    ledger = sheet_ledger(spreadsheet_id)
    if asking_workers:
        workers = ledger.workers()
        if not workers:
            return "لا يوجد عمال مسجّلون.", None
        return "عمال مطبعة السلام:\n" + "\n".join(
            f"{name} — {role}" if role else name for name, role in workers
        ), None
    if adding_product:
        if len(parts) != 4 or not 2 <= len(parts[1]) <= 120 or not 1 <= len(parts[2]) <= 45:
            return "اكتب: منتج جديد | الاسم | الوحدة | السعر", None
        _, name, unit, raw_amount = parts
        try:
            amount = parse_amount(raw_amount)
        except ValueError as error:
            return str(error), None
        for row in ledger.menu():
            if len(row) >= 3 and isinstance(row[0], str) and normalize_name(row[0]) == normalize_name(name):
                if isinstance(row[1], str) and normalize_name(row[1]) == normalize_name(unit) and row[2] == amount:
                    return f"{row[0]} في المنيو بسعر {amount:,} ₪ لكل {row[1]}، بدون تركيب.", None
                return f"{row[0]} موجود في المنيو بتفاصيل مختلفة. راجع السعر والوحدة قبل التعديل.", None
        ledger.append_product(name, unit, amount)
        return f"{name} في المنيو بسعر {amount:,} ₪ لكل {unit}، بدون تركيب.", None

    ledger_entries = ledger.read()
    view = project(ledger_entries, normalize_name)
    if command:
        kind, name, amount, detail, due, natural_payment = command
        existing = view["balances"].get(normalize_name(name))
        if event_key not in view["results"]:
            if kind == "customer" and existing:
                return f"{existing[0]} مسجّل مسبقًا.", None
            if opening and existing:
                # A stated balance for a known customer is not an additional debt.
                return (f"{existing[0]} مسجّل مسبقًا، والرصيد المتبقي {existing[1]:,} ₪. "
                        "لإضافة دين آخر: دين جديد | الاسم | المبلغ"), None
            if not existing and (natural_payment or kind in {"customer", "debt", "receipt", "check"}):
                close = name_matches(normalize_name(name), [item[0] for item in view["balances"].values()])
                if opening and close:
                    return f"يوجد اسم قريب مسجّل: {close[0]}. أرسل اسم الزبون الكامل للتمييز بينهما.", None
                if close or natural_payment:
                    return ("أرسل اسم الزبون الكامل كما هو مسجّل، "
                            "أو استخدم «مقبوض | الاسم | المبلغ» لتسجيل قبض جديد."), None
            if existing:
                name = existing[0]
            day = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
            ledger.append(Entry(event_key, day, kind, name, amount, detail, due, sender))
            ledger_entries = ledger.read()
            view = project(ledger_entries, normalize_name)
        saved = next(entry for entry in ledger_entries if entry.key == event_key)
        return describe(saved, view["results"][event_key]), None

    if query in {"كم دخل", "المقبوضات", "اجمالي المقبوضات", "كم المقبوضات"}:
        return f"إجمالي المقبوضات المسجّلة: {sum(r.amount for r in view['receipts']):,} ₪.", None
    if query in {"الشيكات المستلمة", "الشكات المستلمة", "شيكات مستلمة"}:
        checks = view["checks"]
        if not checks:
            return "لا توجد شيكات مستلمة مسجّلة.", None
        return "الشيكات المستلمة بانتظار التحصيل:\n" + "\n".join(
            f"{row.name} — {row.amount:,} ₪" for row in checks[-25:]
        ), None
    price = re.fullmatch(r"(?:كم سعر|سعر)\s+(.+)", query)
    if price:
        products = {row[0]: row for row in ledger.menu() if len(row) >= 3 and type(row[2]) is int}
        menu_matches = name_matches(price[1], products)
        if len(menu_matches) == 1:
            name, unit, amount, *_ = products[menu_matches[0]]
            return f"{name} — {amount:,} ₪ لكل {unit}، بدون تركيب.", None
        if menu_matches:
            return "وجدت أكثر من منتج بهذا الاسم. اكتب الاسم الكامل من المنيو.", None
        matches = name_matches(price[1], [entry.name for entry in view["prices"].values()])
        if len(matches) == 1:
            entry = view["prices"][normalize_name(matches[0])]
            return f"{entry.name} — السعر المسجّل: {entry.amount:,} ₪.", None
        return "حدّد اسم البند المسجّل لعرض سعره.", None
    job = re.fullmatch(r"(?:شغل|طلبات|طلب)\s+(.+)", query)
    if job:
        matches = name_matches(job[1], list(dict.fromkeys(entry.name for entry in view["jobs"])))
        if len(matches) == 1:
            records = [entry for entry in view["jobs"] if entry.name == matches[0]]
            return "\n".join(
                f"{row.name} — {row.detail} — {row.amount:,} ₪" + (f" — التسليم {row.due}" if row.due else "")
                for row in records[-5:]
            ), None
        return "لم أجد طلبًا بهذا الاسم. اكتب اسم الزبون الكامل.", None
    return None, dict(view["balances"].values())


def payables_text():
    try:
        payables = json.loads(os.environ.get("PRINT_PAYABLES_JSON") or "{}")
        if not payables:
            return "لا يوجد"
        today = datetime.now(ZoneInfo("Asia/Jerusalem")).date()
        return "\n\n".join([*dict.fromkeys(payables.values()), monthly_payables(payables, today)])
    except (ValueError, TypeError, AttributeError, RecursionError):
        return "غير متاح حاليًا"


def assistant_enabled(message):
    text = message.get("text")
    return bool(os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("PRINT_LEDGER_SHEET_ID")
                and message.get("type") == "text" and isinstance(text, str)
                and text.strip() and len(text) <= 4000
                and normalize_name(text) not in DEBT_LIST_REQUESTS)


def assistant_reply(message, event_key, sender):
    """Return Claude's reply, or None when the fixed replies should answer instead."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    spreadsheet_id = os.environ.get("PRINT_LEDGER_SHEET_ID")
    text = message.get("text")
    if not assistant_enabled(message):
        return None
    if event_key in recent_replies:
        return recent_replies[event_key]
    ledger = sheet_ledger(spreadsheet_id)
    try:
        chats = ledger.chats()
    except LedgerUnavailable:
        print("Conversation history unavailable", flush=True)
        chats = []
    reply = next((row[4] for row in chats if row[0] == event_key), None)
    if reply is None:
        now = datetime.now(ZoneInfo("Asia/Jerusalem"))
        history = [(row[3], row[4]) for row in chats if row[2] == sender]
        try:
            reply = respond(claude_client(api_key), ledger, text, event_key, sender, now,
                            history, payables_text(), normalize_name, name_matches)
        except AssistantUnavailable:
            return None
        try:
            # Stored before sending, so a redelivery after a restart sends the same text.
            ledger.append_chat([event_key, now.strftime("%Y-%m-%d %H:%M"), sender, text, reply])
        except LedgerUnavailable:
            print("Conversation was not stored", flush=True)
    recent_replies[event_key] = reply
    if len(recent_replies) > 200:
        recent_replies.popitem(last=False)
    return reply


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
    global send_blocked_until
    if time.monotonic() < send_blocked_until:
        return False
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
    try:
        with build_opener(NoRedirect).open(request, timeout=8) as response:
            return response.status == 201
    except HTTPError as error:
        with error:
            if error.code == 429:
                retry_after = error.headers.get("Retry-After", "").strip()
                seconds = int(retry_after) if re.fullmatch(r"[0-9]{1,9}", retry_after) else 60
                send_blocked_until = time.monotonic() + max(1, seconds)
            elif error.code == 409:
                try:
                    problem = json.loads(error.read(4096))
                except (ValueError, OSError):
                    problem = None
                if isinstance(problem, dict) and problem.get("code") == "account_not_ready":
                    send_blocked_until = time.monotonic() + 300
            raise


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
        sender = direct_sender(message) if isinstance(message, dict) else None
        if (
            event.get("type") != "message.received"
            or event.get("channel") != "whatsapp"
            or event.get("accountId") != account_id
            or not isinstance(message, dict)
            or message.get("direction") != "inbound"
            or message.get("fromMe") is not False
            or sender not in ALLOWED_SENDERS
        ):
            self.send_response(204)
            self.end_headers()
            return

        message_id = message.get("id")
        if not isinstance(message_id, str) or not message_id.strip():
            self.send_error(400)
            return

        event_key = hashlib.sha256(
            json.dumps([account_id, message["conversationId"], message_id]).encode()
        ).hexdigest()
        with message_lock:
            self.answer(message, event_key, sender, api_key, account_id)

    def answer(self, message, event_key, sender, api_key, account_id):
        message_id = message["id"]
        balances = None
        try:
            reply = assistant_reply(message, event_key, sender)
            if reply is None:
                reply, balances = ledger_reply(message, event_key, sender)
        except LedgerUnavailable:
            self.log_error("Print ledger unavailable")
            self.send_error(503)
            return
        if reply is None:
            reply = debt_answer(message, balances)
        if reply is None and assistant_enabled(message):
            # Claude is temporarily down: the 503 makes MessengerAgent deliver the message again.
            self.log_error("No answer yet, waiting for redelivery")
            self.send_error(503)
            return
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
    spreadsheet_id = os.environ.get("PRINT_LEDGER_SHEET_ID")
    if spreadsheet_id:
        try:
            records = sheet_ledger(spreadsheet_id).read()
            print(f"Print ledger ready ({len(records)} structured records)", flush=True)
        except LedgerUnavailable:
            print("Print ledger unavailable at startup", flush=True)
    print(f"Claude conversation {'on' if os.environ.get('ANTHROPIC_API_KEY') else 'off'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), Handler).serve_forever()
