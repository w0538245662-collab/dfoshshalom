import hashlib
import hmac
import json
import os
import re
import secrets
import time
import unicodedata
from collections import OrderedDict
from datetime import date, datetime, timedelta
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from zoneinfo import ZoneInfo

import board
import assistant
import designs
from assistant import AssistantUnavailable, NoCredit, claude_client, respond
from ledger import (is_open, reminder_parts, deal_entry, free, order_work, CASH, CANCELLED, DELIVERED, LATER, ORDERS_SHEET_ID, SHOP, Entry, LedgerUnavailable, SheetLedger, describe, first_stage, former_customers, job_line, task_parts, open_jobs, order_entries,
                    COLLECTORS, purse_entry, purse_total, purse_text, not_taken_entry, WAGE, order_label, order_number, parse_amount, parse_command, parse_due, parse_new_customer, parse_phone, project, expense_entry, on_holiday, away_text, FOR_GOOD, attendance_entry, quick_entry, sale_date_entry, sale_edit_entry, sale_entry, sale_paid_entry, sales_total, void_entry)
from orders import (ALLOWED_SENDERS, CHARGED, CLOSE, OWN_PAYMENT, PAID, PAY_DATE, PAYMENT, RECEIVED, confirm_taken, is_crew, DESIGN_DONE, N as ORDER_IN_TEXT, DESIGNER_ORDER, DESIGNER_QUESTION, PRODUCTION_PHONE, STATUS, STATUS_PATTERN, STATUS_WORDS, card, design_done,
                    daily_tasks, designer_names, designer_order, designer_reply, follow_up, freeze_entries, edit_entries, approve_entries, can_approve, deal_holder, hand_deal, find_order, is_order_command, is_task_command,
                    notices, order_reply, own_order, pending, responsible, staff_phones,
                    WORK_REQUESTS, task_reply, work_lines)
from report import (CASH_REQUESTS, EVENING_REQUESTS, PAGE_HEADER, PAGE_WIDTHS, REPORT_REQUESTS, SALES_REQUESTS, daily_report, evening_report,
                    cash_text, orders_page, sales_text)

API_BASE = "https://messengeragent.dev/api/v1"
send_blocked_until = 0.0
# Messages are answered one at a time; a redelivery waits, then reuses the first reply.
message_lock = Lock()
written_page = None  # the day and the ledger rows the open-orders tab was last written from
recent_replies = OrderedDict()
REPORT_PHONES = ("+972508885806", "+972542777732")  # the owner, and the management on the shop's own number
REPORT_HOURS = range(8, 14)
EVENING_PHONES = REPORT_PHONES + (PRODUCTION_PHONE,)
EVENING_HOURS = range(18, 22)
# The free server sleeps after 15 quiet minutes. Awake only these hours: the free plan has 750 hours a month for all services.
AWAKE_HOURS = range(7, 22)
AWAKE_SECONDS = 600
# The shop's number writing to itself. The service never announces these messages, so the chat is read instead.
OWN_PHONE = "+972542777732"
OWN_CHAT = OWN_PHONE[1:] + "@c.us"
OWN_MARK = "🤖 "  # starts every answer in that chat, where both sides are the same number; never remove it
OWN_SECONDS, OWN_MINUTES, OWN_TRIES = 8, 15, 4
PAGE_REQUESTS = {"صفحة الطلبات", "رابط الطلبات", "صفحة الطلبات الجارية"}
SITE_REQUESTS = {"الرابط", "رابط", "اين الرابط", "وين الرابط", "اين الموقع", "وين الموقع", "الموقع", "موقع", "رابط الموقع", "موقع الطلبات", "האתר", "אתר"}
site_results = OrderedDict()  # what the last site changes said, shown once on the next page
design_link = None  # how to reach the shop's Google Drive, once it is connected
design_asked = float("-inf")  # when the sheet was last asked for it
NOT_UPLOADED = "تعذّر ربط ملف التصميم. ارفعه من جديد."
site_snapshot = None  # the last ledger read, shown while a WhatsApp message is being answered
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
PAY_REQUEST = re.compile(r"(?:كم\s+)?(?:قبضة|قبضه|راتب|معاش)\s+(.+)")
PAY_LIST_REQUESTS = {"الرواتب", "رواتب العمال", "كم رواتب العمال", "قائمة الرواتب"}
OPEN_JOBS_REQUESTS = {"الشغل الجديد", "شغل جديد", "ما هو الشغل الجديد", "شو الشغل الجديد", "ايش الشغل الجديد",
                      "ما الشغل الجديد", "حالة الشغل", "الشغل المفتوح",
                      "الطلبات", "الطلبات المفتوحة", "قائمة الطلبات"}
JOB_REQUEST = re.compile(r"(?:حالة\s+)?(?:شغل|طلبات|طلب)\s+(.+)")
JOB_STATUS_UPDATE = re.compile(rf"شغل\s+(.+)\s+({STATUS_PATTERN})")
# Questions the fixed replies answer without Claude. A bare name is left to the conversation.
BALANCE_QUESTION = re.compile(r"(?:رصيد|كم|قديش|ديش|اجمالي|مجموع)\s+.+")
# Fixed replies that mean "not understood"; Claude answers these messages instead.
WAITING = "وصلت رسالتك وحُفظت، وستُنفَّذ لاحقًا. لم يُسجَّل شيء منها بعد. ما هو مستعجل سجّله في الموقع."
no_credit = set()  # messages that found no Claude credit, until they are stored
UNSURE = ("لم أجد", "وجدت أكثر", "حدّد اسم", "أرسل اسم", "يوجد اسم قريب", "لهذا الزبون", "سجل الد")
LEDGER_HELP = (
    "للتسجيل، استخدم إحدى الصيغ:\n"
    "طلب جديد | الاسم | التفاصيل | السعر | عربون 100 | 30/12/2026 | 0501234567\n"
    "(العربون والموعد والرقم اختيارية)\nتصليح | الاسم | التفاصيل\nبدون سعر | المطبعة | التفاصيل\nرقم | الاسم | 0501234567\n"
    "طلب 5 تصميم / طباعة / تحضير / تركيب / جاهز / تم التسليم / ملغي\n"
    "طلب 5 تجميد | السبب\nطلب 5 رجوع للعمل\n"
    "طلب 5 دفع 200 كاش\nالزبون دفع 200 تحويل\nطلب 5 مدفوع\nطلب 5 موعد 30/12/2026\nطلب 5 تسليم 30/12/2026\nطلب 5 متابعة سعيد\nطلب 5 مغلق\nطلب 5\nسند تسليم 5\nملخص الشغل\n\n"
    "موعد دفع | الاسم | 30/12/2026 | سبب التأخير\nخطة التحصيل\nالتقرير اليومي\nملخص اليوم\nقائمة الشغل\nشغل: تصليح أو أي شغل بلا طلب، وكل واحد في سطر\nخلص شغل 3\nصفحة الطلبات\nالموقع\n\n"
    "زبون جديد | الاسم\nدين جديد | الاسم | المبلغ\n"
    "بيع سريع | ماذا بِيع | المبلغ | كاش\nمبيعات اليوم\nمصروف | لماذا | المبلغ\nإلى الصندوق الرئيسي | المبلغ\nالصندوق\n"
    "مقبوض | الاسم | المبلغ\nشيك مستلم | الاسم | المبلغ\n"
    "تسجيل سعر | البند | المبلغ\nمنتج جديد | الاسم | الوحدة | السعر"
)


@lru_cache(maxsize=20000)  # every page compares the same names again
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


def payroll_answer(query, rows):
    """Answer a salary question from the workers tab, or return None if it is not one."""
    request = PAY_REQUEST.fullmatch(query)
    listing = query in PAY_LIST_REQUESTS
    if not request and not listing:
        return None
    header, *rows = rows or [[]]
    column = next((index for index, title in enumerate(header) if "الراتب" in str(title)), None)
    if column is None:
        return "سجل الرواتب غير متاح حاليًا."
    pay = {}
    for row in rows:
        if row and str(row[0]).strip():
            value = str(row[column]).strip() if len(row) > column else ""
            digits = value.replace(",", "")
            pay[str(row[0]).strip()] = f"{int(digits):,} ₪" if digits.isdecimal() else value or "غير مسجّل"
    if listing:
        return "الرواتب الشهرية:\n" + "\n".join(f"{name} — {value}" for name, value in pay.items())
    wanted = request[1]
    matches = name_matches(wanted, pay) or [
        name for name in pay if normalize_name(name).split()[0] == wanted]
    if len(matches) == 1:
        return f"{matches[0]} — الراتب الشهري: {pay[matches[0]]}"
    return "وجدت أكثر من عامل بهذا الاسم. اكتب الاسم الكامل." if matches else "لم أجد عاملًا بهذا الاسم."


def job_status_reply(text, query, parts, view, ledger, event_key, sender):
    """Update a job's status from fixed wording, or return None for any other message."""
    if normalize_name(parts[0]) == "حالة شغل" and len(parts) in {3, 4}:
        name, status, detail = normalize_name(parts[1]), normalize_name(parts[2]), (parts[3:] or [""])[0]
        if status not in STATUS_WORDS:
            return "اكتب إحدى الحالات: تصميم، طباعة، تحضير، تركيب، جاهز، تم التسليم، ملغي"
    else:
        update = JOB_STATUS_UPDATE.fullmatch(query)
        if not update or text.strip().endswith(("؟", "?")):
            return None
        name, status, detail = update[1], update[2], ""
    status = STATUS_WORDS[status]
    if event_key not in view["results"]:
        jobs = [job for job in view["jobs"] if pending(job, view) and normalize_name(job.name) == name
                and (not detail or normalize_name(job.detail) == normalize_name(detail))]
        if not jobs:
            return "لم أجد شغلًا مفتوحًا بهذا الاسم. اكتب اسم الزبون الكامل."
        if len(jobs) > 1:
            return ("لهذا الزبون أكثر من شغل مفتوح:\n" + "\n".join(order_label(job) for job in jobs)
                    + "\nاكتب رقم الطلب، مثلًا: طلب 5 جاهز")
        day = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
        ledger.append(Entry(event_key, day, "status", jobs[0].name, 0,
                            f"{status} | {jobs[0].detail}", "", sender))
    entries = ledger.read()
    saved = next(entry for entry in entries if entry.key == event_key)
    return describe(saved, project(entries, normalize_name)["results"][event_key])


def ledger_reply(message, event_key, sender):
    text = message.get("text")
    if message.get("type") != "text" or not isinstance(text, str):
        return None, None
    query = normalize_name(text)
    if query == "طريقة التسجيل":
        return LEDGER_HELP, None
    if query in PAGE_REQUESTS:
        return ("صفحة الطلبات الجارية:\nhttps://docs.google.com/spreadsheets/d/"
                f"{os.environ['PRINT_LEDGER_SHEET_ID']}/edit#gid={ORDERS_SHEET_ID}"), None
    about_task = is_task_command(text, query)
    about_order = about_task or is_order_command(text, query)
    try:
        opening = None if about_order else parse_new_customer(text)
        command = ((*opening, "", "", False, 0) if opening
                   else None if about_order else parse_command(text, normalize_name))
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
    if PAY_REQUEST.fullmatch(query) or query in PAY_LIST_REQUESTS:
        return payroll_answer(query, ledger.payroll()), None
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
    if query in REPORT_REQUESTS:
        return report_text(ledger, view), None
    if query in CASH_REQUESTS:
        return cash_text(view, datetime.now(ZoneInfo("Asia/Jerusalem")).date()), None
    if query in SALES_REQUESTS:
        return sales_text(view, datetime.now(ZoneInfo("Asia/Jerusalem")).date()), None
    if query in EVENING_REQUESTS:
        return evening_text(ledger, ledger_entries, view), None
    if query in WORK_REQUESTS:
        return work_text(ledger, view), None
    if about_order:
        today = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
        if about_task:
            return task_reply(text, query, ledger, event_key, sender, today, normalize_name), None
        return order_reply(query, ledger, view, event_key, sender, today, normalize_name), None
    if command:
        kind, name, amount, detail, due, natural_payment, deposit, *phone = command
        existing = view["balances"].get(normalize_name(name))
        if event_key not in view["results"]:
            if kind == "customer" and existing:
                return f"{existing[0]} مسجّل مسبقًا.", None
            if opening and existing:
                # A stated balance for a known customer is not an additional debt.
                return (f"{existing[0]} مسجّل مسبقًا، والرصيد المتبقي {existing[1]:,} ₪. "
                        "لإضافة دين آخر: دين جديد | الاسم | المبلغ"), None
            if kind == "phone" and not existing:
                known = name_matches(normalize_name(name), [worker for worker, _ in ledger.workers()])
                staff = staff_phones(view, designer_names(ledger.workers(), normalize_name), normalize_name)
                if len(known) != 1 and detail in ALLOWED_SENDERS | set(staff.values()):
                    known = [normalize_name(name)]  # one of the people who run the shop, or a nickname
                if len(known) != 1:
                    return "لم أجد زبونًا أو عاملًا بهذا الاسم. اكتب الاسم الكامل كما هو مسجّل.", None
                name = known[0]
            if not existing and kind == "promise":
                return "لم أجد زبونًا بهذا الاسم. اكتب الاسم الكامل كما هو مسجّل.", None
            if not existing and (natural_payment or kind in {"customer", "debt", "receipt", "check", "order"}):
                close = name_matches(normalize_name(name), [item[0] for item in view["balances"].values()])
                if opening and close:
                    return f"يوجد اسم قريب مسجّل: {close[0]}. أرسل اسم الزبون الكامل للتمييز بينهما.", None
                if close or natural_payment:
                    return ("أرسل اسم الزبون الكامل كما هو مسجّل، "
                            "أو استخدم «مقبوض | الاسم | المبلغ» لتسجيل قبض جديد."), None
            if existing:
                name = existing[0]
            day = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
            if kind in {"cash_out", "cash_main"}:
                try:
                    ledger.append(expense_entry(event_key, day, detail, amount, sender, view, kind == "cash_main"))
                except ValueError as error:
                    return str(error), None
            elif kind == "order":
                ledger.append(*order_entries(event_key, day, name, amount, detail, deposit, due, sender, view,
                                             *phone))
            else:
                ledger.append(Entry(event_key, day, kind, name, amount, detail, due, sender))
            ledger_entries = ledger.read()
            view = project(ledger_entries, normalize_name)
        saved = next(entry for entry in ledger_entries if entry.key == event_key)
        reply = describe(saved, view["results"][event_key])
        if event_key + "+deposit" in view["results"]:
            paid = next(entry for entry in ledger_entries if entry.key == event_key + "+deposit")
            reply += "\nالعربون: " + describe(paid, view["results"][paid.key])
        if saved.kind in {"cash_out", "cash_main"}:
            reply += f" الباقي في الصندوق: {view['cash']:,} ₪."
        return reply, None

    status_reply = job_status_reply(text, query, parts, view, ledger, event_key, sender)
    if status_reply:
        return status_reply, None
    if query in OPEN_JOBS_REQUESTS:
        jobs = open_jobs(view)[-20:]
        return ("الشغل المفتوح:\n" + "\n".join(job_line(job, view) for job in jobs)
                if jobs else "لا يوجد شغل مفتوح مسجّل."), None
    if query in {"كم دخل", "المقبوضات", "اجمالي المقبوضات", "كم المقبوضات"}:
        return f"إجمالي المقبوضات المسجّلة: {sum(r.amount for r in view['receipts']) + sales_total(view, ''):,} ₪.", None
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
    job = JOB_REQUEST.fullmatch(query)
    if job:
        matches = name_matches(job[1], list(dict.fromkeys(entry.name for entry in view["jobs"])))
        if len(matches) == 1:
            records = [entry for entry in view["jobs"] if entry.name == matches[0]]
            if len(records) == 1 and order_number(records[0]):
                return card(records[0], view), None
            return "\n".join(job_line(row, view) for row in records[-5:]), None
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


DESIGNER_CREATES = re.compile(r"(?:زبون جديد|طلب جديد|شغل جديد|(?:رقم|تصليح|بدون سعر) ?\|).*", re.DOTALL)


def designer_create(text, ledger, view, event_key, sender, today):
    """Let the designer open a customer or an order, or add a customer's number. Replies show no balances."""
    try:
        opening = parse_new_customer(text)
        kind, name, amount, detail, due, _, deposit, *phone = (
            (*opening, "", "", False, 0) if opening else parse_command(text, normalize_name) or [""] * 7)
    except ValueError as error:
        return str(error)
    if kind not in {"customer", "order", "phone"}:
        return ("يمكنك كتابة:\nزبون جديد | الاسم\nرقم | الاسم | 0501234567\n"
                "طلب جديد | الاسم | التفاصيل | السعر | عربون 100 | 30/12/2026 | 0501234567")
    if event_key not in view["results"]:
        key = normalize_name(name)
        if key in {normalize_name(worker) for worker, _ in ledger.workers()}:
            return "هذا اسم عامل في المطبعة. اكتب اسم الزبون."
        existing = view["balances"].get(key)
        if existing and kind == "customer":
            return f"{existing[0]} مسجّل مسبقًا. لفتح طلب له: طلب جديد | الاسم | التفاصيل | السعر"
        close = [] if existing else name_matches(key, [item[0] for item in view["balances"].values()])
        if close:
            return f"يوجد اسم قريب مسجّل: {close[0]}. اكتب الاسم الكامل للتمييز بينهما."
        if kind == "phone" and not existing:
            return "لم أجد زبونًا بهذا الاسم. افتحه أولًا: زبون جديد | الاسم"
        name = existing[0] if existing else name
        ledger.append(*(order_entries(event_key, today, name, amount, detail, deposit, due, sender, view, *phone)
                        if kind == "order" else [Entry(event_key, today, kind, name, amount, detail, due, sender)]))
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    if saved.kind == "order" and first_stage(saved) != "تصميم":
        return f"فُتح طلب رقم {order_number(saved)} — {saved.name}. المرحلة: {first_stage(saved)}."
    if saved.kind == "order":
        return f"فُتح طلب رقم {order_number(saved)} — {saved.name}. المرحلة: تصميم. عند الانتهاء اكتب: طلب {order_number(saved)} جاهز"
    return describe(saved, project(ledger.read(), normalize_name)["results"][event_key])


def crew_answer(query, done, acting, ledger, view, staff, designers, event_key, sender, today):
    """Answer a worker who makes and installs signs, only about the orders handed to them and never about money."""
    if any(pattern.fullmatch(query) for pattern in (PAID, RECEIVED, PAY_DATE, PAYMENT, OWN_PAYMENT, CHARGED)):
        return "الدفع والأسعار عند المسؤولين فقط. عند انتهاء الشغل اكتب: طلب 5 خلص\nلتحديد موعد التسليم اكتب: طلب 5 تسليم 30/12/2026"
    if CLOSE.fullmatch(query):  # for a worker "closed" means the work is done
        query = f"طلب {CLOSE.fullmatch(query)[1]} تم التركيب"
    saved = next((entry for entry in ledger.read() if entry.key == event_key), None)
    if done and not STATUS.fullmatch(query):  # "order 5 is finished"
        match = DESIGN_DONE.fullmatch(query)
        number = saved.detail.split(" | ")[1] if saved else match[1] or match[2]
        if not number:
            job, question = own_order(ledger, view, sender, normalize_name, lambda job: pending(job, view))
            if job is None:
                return question + "طلب 5 خلص"
            number = order_number(job)
        query, acting = f"طلب {number} {'جاهز' if 'جاهز' in query else 'تم التركيب'}", True
    named = re.search(ORDER_IN_TEXT, query) if acting else DESIGNER_QUESTION.fullmatch(query)
    job = find_order(view, named[1]) if named else None
    if named and not saved and (job is None or responsible(job, view, staff, designers, normalize_name)[0] != sender):
        return "هذا الطلب ليس عندك الآن."
    if not acting:
        return designer_reply(query, view, normalize_name, crew=True)
    moving = STATUS.fullmatch(query)
    if moving and STATUS_WORDS[moving[2]] == CANCELLED:
        return "إلغاء الطلب عند المسؤولين فقط."
    reply = designer_order(query, ledger, view, event_key, sender, today, normalize_name)
    saved = next((entry for entry in ledger.read() if entry.key == event_key), None)
    if saved and saved.kind == "status":  # the usual confirmation tells what is left to pay
        stage, number, _ = saved.detail.split(" | ", 2)
        return f"طلب {number} — {saved.name} — الحالة الآن: {stage}." + (
            " شكرًا، انتهى شغلك على هذا الطلب." if stage == DELIVERED else "")
    return reply


def designer_answer(message, event_key, sender):
    """Answer the designer about one order or take "ready"; None for anyone or anything else."""
    text, spreadsheet_id = message.get("text"), os.environ.get("PRINT_LEDGER_SHEET_ID")
    if message.get("type") != "text" or not isinstance(text, str) or len(text) > 1000 or not spreadsheet_id:
        return None
    query = normalize_name(text)
    asking_site = query in SITE_REQUESTS
    done = DESIGN_DONE.fullmatch(query) and not text.strip().endswith(("؟", "?"))
    creating = DESIGNER_CREATES.fullmatch(query)
    order = (not text.strip().endswith(("؟", "?"))
             and any(pattern.fullmatch(query) for pattern in DESIGNER_ORDER))
    moving = STATUS.fullmatch(query)
    if not asking_site and not done and not creating and not order and not moving and not DESIGNER_QUESTION.fullmatch(query):
        return None  # other people's messages do not touch the sheet
    ledger = sheet_ledger(spreadsheet_id)
    view = project(ledger.read(), normalize_name)
    designers = designer_names(ledger.workers(), normalize_name)
    staff = staff_phones(view, designers, normalize_name)
    if sender not in staff.values():
        return None
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
    if asking_site:
        return site_link(sender)
    if sender not in {view["phones"].get(normalize_name(name)) for name in designers}:
        if creating:
            return "فتح الطلبات وتسجيل الزبائن عند المسؤولين والمصمم فقط."
        return crew_answer(query, done, order or moving, ledger, view, staff, designers, event_key, sender, today)
    if creating:
        return designer_create(text, ledger, view, event_key, sender, today)
    if moving:  # an order handed to the designer after the design is theirs to move on, up to the payment
        job = find_order(view, moving[1])
        if (job and view["statuses"][job.key] != "تصميم" and STATUS_WORDS[moving[2]] != CANCELLED and responsible(
                job, view, staff, designers, normalize_name)[0] == sender):
            return designer_order(query, ledger, view, event_key, sender, today, normalize_name)
        if not done:
            return None
    if done:
        return design_done(query, ledger, view, event_key, sender, today, normalize_name)
    if order:
        return designer_order(query, ledger, view, event_key, sender, today, normalize_name)
    return designer_reply(query, view, normalize_name)


def own_design(message, event_key, sender):
    """A manager who is also the designer says a design is ready: the order goes on to the workers.
    None for anyone or anything else, so that "ready" at a later stage still means ready for the customer."""
    text, spreadsheet_id = message.get("text"), os.environ.get("PRINT_LEDGER_SHEET_ID")
    if message.get("type") != "text" or not isinstance(text, str) or len(text) > 200 or not spreadsheet_id or text.strip().endswith(("؟", "?")):
        return None
    query = normalize_name(text)
    found = DESIGN_DONE.fullmatch(query)
    if not found:
        return None
    ledger = sheet_ledger(spreadsheet_id)
    entries = ledger.read()
    view, number = project(entries, normalize_name), found[1] or found[2]
    if sender not in {view["phones"].get(normalize_name(name)) for name in designer_names(ledger.workers(), normalize_name)}:
        return None
    if event_key in view["results"]:  # the same message again
        if not any(entry.key == event_key and entry.kind == "status" and entry.detail.startswith("تنفيذ | ") for entry in entries):
            return None
    elif not any(view["statuses"][job.key] == "تصميم" and job.key not in view["frozen"] and (not number or order_number(job) == int(number))
                 for job in view["jobs"] if order_number(job)):
        return None
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
    return design_done(query, ledger, view, event_key, sender, today, normalize_name)


def send_notices(event_key, api_key, account_id, ask=True):
    """Tell the designer or the customer about what this message saved; return lines for the sender."""
    spreadsheet_id = os.environ.get("PRINT_LEDGER_SHEET_ID")
    if not spreadsheet_id:
        return []
    ledger = sheet_ledger(spreadsheet_id)
    entries = ledger.read()
    saved = [entry for entry in entries if entry.key == event_key or entry.key.startswith(event_key + "-")]
    if not any(entry.kind in {"order", "status", "receipt", "sale_paid", "not_received", "handler", "sale_moved", "sale_done", "frozen", "unfrozen", "edited", "deal_holder"} for entry in saved):
        return []
    designers = designer_names(ledger.workers(), normalize_name)
    view = project(entries, normalize_name)
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
    lines = []
    known = {normalize_name(entry.name) for entry in entries if entry not in saved and entry.kind in {
        "opening", "debt", "receipt", "historical_receipt", "check", "job", "order"}}
    known |= {normalize_name(entry.detail.split(" | ", 2)[1]) for entry in entries if entry.kind == "edited"}
    deposits = [entry for entry in entries if entry.key == event_key + "+deposit" and entry.key in view["awaiting"]]
    for entry, phone, text, who in notices(saved + deposits, view, designers, normalize_name, known,
                                          former_customers(entries, normalize_name)):
        away = on_holiday(view, phone, today)
        if away:
            name, until, phone = away
            if not phone or phone == entry.source or on_holiday(view, phone, today):
                lines.append(f"لم تُرسل رسالة إلى {name}: {away_text(until)}. تابعوا الأمر بدلًا منه.")
                continue
            who = f"{person_name(phone, staff_phones(view, designers, normalize_name))} بدلًا من {name}، لأنه {'متوقف عن العمل' if until >= FOR_GOOD else 'في إجازة'}"
            text = f"{name} {away_text(until)}. هذه الرسالة تصل إليك بدلًا منه:\n\n{text}"
        if not phone:
            name = who.split(" ", 1)[1]
            lines.append(f"لم تُرسل رسالة إلى {who}: رقمه غير مسجّل. اكتب: رقم | {name} | 05...")
            continue
        try:
            sent = send_reply(api_key, account_id, phone[1:] + "@c.us", "notice-" + entry.key + (
                "-second" if entry.key in view["awaiting"] and phone == COLLECTORS[1] else ""), text)
        except HTTPError as error:
            if error.code in {409, 429} or error.code >= 500:
                raise  # temporary: the redelivery tries again with the same idempotency key
            sent = None
        if sent is False:
            raise URLError("notice not accepted")
        lines.append(f"أُرسلت رسالة إلى {who}." if sent else f"تعذّر إرسال رسالة إلى {who}. راجع رقمه.")
    ask = ask and not is_crew(saved[0].source, view, designers, normalize_name)
    return lines + (follow_up(saved, view, today, normalize_name) if ask else [])


def report_text(ledger, view):
    try:
        payables = json.loads(os.environ.get("PRINT_PAYABLES_JSON") or "{}")
    except ValueError:
        payables = {}
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    designers = designer_names(ledger.workers(), normalize_name)
    staff = staff_phones(view, designers, normalize_name)
    return daily_report(ledger, view, today, payables, MONTHS,
                        lambda job: responsible(job, view, staff, designers, normalize_name)[1])[:4000]


def work_text(ledger, view):
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat()
    designers = designer_names(ledger.workers(), normalize_name)
    staff = staff_phones(view, designers, normalize_name)
    lines = work_lines(view, today, lambda job: responsible(job, view, staff, designers, normalize_name)[1])
    text = f"كل الشغل المطلوب ({len(lines)}):\n" + ("\n".join(lines) or "لا يوجد")
    if len(text) > 3800:
        text = text[:3800].rsplit("\n", 1)[0] + "\n… والباقي في صفحة الطلبات"
    return text + "\n\nللإضافة: شغل: ثم الوصف" + ("\nعند الانتهاء: خلص شغل " + str(next(iter(view["tasks"]))) if view["tasks"] else "")


def evening_text(ledger, entries, view):
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    designers = designer_names(ledger.workers(), normalize_name)
    staff = staff_phones(view, designers, normalize_name)
    return evening_report(entries, view, today,
                          lambda job: responsible(job, view, staff, designers, normalize_name)[1],
                          lambda source: person_name(source, staff))[:4000]


def linked_phones(entries, workers, crew=True):
    """The numbers with a site link of their own: the designer, and the workers unless crew is off."""
    view, designers = project(entries, normalize_name), designer_names(workers, normalize_name)
    phones = (set(staff_phones(view, designers, normalize_name).values()) if crew else
              {view["phones"].get(normalize_name(name)) for name in designers})
    return sorted(phones - {None} - set(EVENING_PHONES))  # a designer who is also a manager keeps the link they have


def person_name(source, staff):
    """The registered name of whoever recorded a row; the number when it has no name."""
    if not re.fullmatch(r"\+9725[0-9]{8}", source):
        return ""
    return next((name for name, phone in staff.items() if phone == source), "0" + source[4:])


def site_link(phone):
    """A personal link that signs this number in. It is never stored with the conversation."""
    base, secret = os.environ.get("RENDER_EXTERNAL_URL", "https://dfoshshalom.onrender.com"), os.environ["WEBHOOK_SECRET"]
    if phone in ALLOWED_SENDERS:
        return (f"موقع متابعة الطلبات:\n{base}/site/{board.short_code(secret)}\n"
                "يفتح مباشرة في أي متصفح، من الهاتف أو الكمبيوتر. اختر اسمك أول مرة فقط.\n"
                "الرابط للمسؤولين فقط، فمن يفتحه يرى كل بيانات المطبعة.")
    return (f"موقع متابعة الطلبات:\n{base}/site/{board.short_code(secret, phone)}\n"
            "هذا رابطك الدائم: يفتح مباشرة في أي متصفح، من الهاتف أو الكمبيوتر.\n"
            "لا ترسله لأحد، فمن يفتحه يدخل باسمك.")


def find_design_link(ledger):
    """Read once from the sheet; while it is missing, look again every few minutes. Needs message_lock."""
    global design_link, design_asked
    if design_link is None and time.monotonic() - design_asked > 60:
        design_asked = time.monotonic()
        try:
            found = ledger.design_link()
            design_link = found if found and designs.valid_link(*found) else None
        except LedgerUnavailable:
            pass


def attach_design(form):
    """Replace the id a browser sent with "id | name" after checking the file. Returns False if it cannot be used."""
    if not form.get("design"):
        return True
    try:
        file_id = form["design"].partition(" | ")[0]
        if design_link is None:
            raise designs.DesignsUnavailable
        form["design"] = f"{file_id} | {designs.attach(design_link, file_id)}"
        return True
    except designs.DesignsUnavailable:
        form["design"] = ""
        return False


def design_entry(key, day, about, design, source):
    return Entry(key, day, "design", about.name, 0, f"{about.key} | {design}", "", source)


def open_site(phone, nonce, csrf, flash=None, locked=False):
    """The pages as this person may see them, or None when the number has no access."""
    global site_snapshot
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    # An answer from Claude can hold the lock for many seconds; a page then shows the previous read.
    if locked or message_lock.acquire(timeout=3 if site_snapshot else -1):
        try:
            site_snapshot = ledger.read(), ledger.workers()
            find_design_link(ledger)
        finally:
            if not locked:
                message_lock.release()
    entries, workers = site_snapshot
    view = project(entries, normalize_name)
    designers = designer_names(workers, normalize_name)
    staff = staff_phones(view, designers, normalize_name)
    manager = phone in ALLOWED_SENDERS
    if not manager and phone not in staff.values():
        return None
    names = {}
    for name, number in staff.items():
        names.setdefault(number, name)  # one name for each person; the others are nicknames

    def holder(job):
        return responsible(job, view, staff, designers, normalize_name)

    site = board.Site(entries, view, manager, lambda job: holder(job)[0] == phone, lambda job: holder(job)[1],
                      lambda source: person_name(source, staff), names, datetime.now(ZoneInfo("Asia/Jerusalem")).date().isoformat(),
                      csrf, normalize_name, nonce, flash)
    site.me = phone
    site.uploads = design_link is not None
    # Workers without a registered number are known by their name.
    known = [set(normalize_name(name).split()) for name in staff]
    site.hired = {next((number for name, number in staff.items() if set(normalize_name(name).split()) <= set(normalize_name(worker).split())),
                       normalize_name(worker)): (normalize_name(worker), role) for worker, role in workers}  # whose days are counted
    site.others = {normalize_name(name): name for name, _ in workers if not any(words <= set(normalize_name(name).split()) for words in known)}
    site.spelled = {entry.detail: entry.name for entry in entries if entry.kind == "phone" and normalize_name(entry.name) == names.get(entry.detail)}
    site.crew = is_crew(phone, view, designers, normalize_name)
    site.approver = can_approve(phone)
    site.managers = [(name, site.spelled.get(number, name)) for number, name in names.items() if number in ALLOWED_SENDERS]
    return site


def site_order_change(site, job, form, event_key, phone):
    """Save one change to an order through the same path as a WhatsApp message; return the reply."""
    ledger, number = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"]), order_number(job)
    if "design" in form:
        if not form["design"]:
            raise ValueError(NOT_UPLOADED)
        if not is_open(job, site.view):
            raise ValueError("هذا الطلب مغلق أو ملغي. لم يتغير شيء.")
        if event_key not in site.view["results"]:
            ledger.append(design_entry(event_key, site.today, job, form["design"], phone))
        return "حُفظ ملف التصميم. يستطيع تنزيله كل من يرى هذا الطلب."
    if form.get("note"):
        if event_key not in site.view["results"]:
            ledger.append(Entry(event_key, site.today, "note", job.name, 0,
                                f"طلب رقم {number}: {' '.join(form['note'].split())[:500]}", "", phone))
        return "حُفظت التفاصيل."
    if form.get("edit") and site.manager:
        if event_key not in site.view["results"]:
            if form.get("seen") != board.stamp(job):
                raise ValueError("تغيّر الطلب بعد أن فتحت الصفحة، ولم يُحفظ تعديلك. هذه معلوماته الآن، عدّلها من جديد.")
            price = 0 if free(job) else parse_amount(re.sub(r"[,٬ ]", "", form.get("price", "")))
            ledger.append(*edit_entries(job, site.view, form.get("name", job.name), form.get("phone", ""), form.get("work", ""), price,
                                        form.get("until", ""), event_key, site.today, phone, normalize_name, name_matches))
        entries = ledger.read()
        view = project(entries, normalize_name)
        return "حُفظ التعديل. " + " ".join(describe(entry, view["results"][entry.key]) for entry in entries if entry.key in {event_key, event_key + "+phone"})
    if form.get("extend"):
        stage = site.view["statuses"][job.key]
        if stage in {DELIVERED, CANCELLED} or job.key in site.view["frozen"]:
            raise ValueError("تغيير الموعد لطلب ما زال قيد العمل فقط.")
        if event_key not in site.view["results"]:
            due = form["extend"]
            if not re.fullmatch(r"\d{4}-\d\d-\d\d", due) or parse_due(due) < site.today:
                raise ValueError("اختر من الرزنامة تاريخ اليوم أو تاريخًا بعده.")
            if due == job.due:
                raise ValueError("هذا هو الموعد المسجّل. اختر تاريخًا آخر.")
            why = " ".join(form.get("why", "").split())[:300]
            ledger.append(Entry(event_key, site.today, "reschedule", job.name, 0, job.detail, due, phone),
                          Entry(event_key + "+why", site.today, "note", job.name, 0,
                                f"طلب رقم {number}: " + (f"مُدّد {'التصميم' if stage == 'تصميم' else 'الموعد'} حتى" if job.due and due > job.due
                                                                  else "الموعد الجديد") + f" {board.day_text(due)}" + (f"، السبب: {why}" if why else ""), "", phone))
        due = next(entry.due for entry in ledger.read() if entry.key == event_key)
        return f"حُفظ الموعد. الطلب {number} الآن حتى {board.day_text(due)}."
    if form.get("freeze") in {"1", "0"} and site.manager:  # the reason is kept exactly as written
        if event_key not in site.view["results"]:
            why = " — ".join(filter(None, (" ".join(form.get(name, "").split()) for name in ("reason", "why"))))
            ledger.append(*freeze_entries(job, site.view, form["freeze"] == "1", event_key, site.today, phone, why))
        entries = ledger.read()
        view = project(entries, normalize_name)
        why = view["reasons"].get(event_key, "")
        return describe(next(entry for entry in entries if entry.key == event_key), view["results"][event_key]) + (f" السبب: {why}." if why else "")
    if form.get("later") in {"1", "0"}:
        if event_key not in site.view["results"]:
            if not site.collects() or site.view["statuses"][job.key] != DELIVERED or not site.view["dues"].get(job.key):
                raise ValueError("النقل لطلب انتهى وبقي عليه مبلغ، ولمن يستلم الدفعات فقط. لم يتغير شيء.")
            ledger.append(Entry(event_key, site.today, "pay_later" if form["later"] == "1" else "pay_review", job.name, 0, job.detail, "", phone))
        entries = ledger.read()
        view = project(entries, normalize_name)
        return describe(next(entry for entry in entries if entry.key == event_key), view["results"][event_key])
    if form.get("stage") in board.STAGES:
        command = form["stage"]
    elif form.get("cancel") and site.manager:
        command = "ملغي"
    elif form.get("pay") and site.money(job):
        command = f"دفع {parse_amount(re.sub(r'[,٬ ]', '', form['pay']))} {'تحويل' if form.get('method') == 'تحويل' else 'كاش'}"
    elif re.fullmatch(r"\d{4}-\d\d-\d\d", form.get("due", "")):
        command = f"تسليم {form['due']}"
    elif re.fullmatch(r"\d{4}-\d\d-\d\d", form.get("promise", "")) and site.money(job):
        command = f"موعد {form['promise']}"
    elif form.get("close") and site.money(job):
        command = "مغلق" + (f" {form['method']}" if form.get("method") in {"كاش", "تحويل"} else "")
    elif form.get("handler") in site.staff.values():
        command = f"متابعة {form['handler']}"
    else:
        raise ValueError("لم يُحدَّد أي تغيير.")
    answer = order_reply if site.manager else designer_order
    reply = answer(normalize_name(f"طلب {number} {command}"), ledger, site.view, event_key, phone, site.today, normalize_name)
    if form.get("cancel") and event_key in project(ledger.read(), normalize_name)["results"]:
        return f"حُذف طلب {number}، {job.name}، من قائمة الطلبات." + ("" if free(job) else " ما بقي من ثمنه لم يعد على الزبون.")
    if form.get("stage") and event_key in project(ledger.read(), normalize_name)["results"]:
        return f"الطلب {number}، المرحلة الآن: {form['stage']}."
    return reply


def site_chat(site, form, event_key, phone):
    """Answer free text exactly as WhatsApp would. Returns (reply, whether the chat already shows it)."""
    message = {"type": "text", "text": form.get("text", "")[:4000]}
    if not message["text"]:
        raise ValueError("اكتب رسالة أولًا.")
    if normalize_name(message["text"]) in SITE_REQUESTS:
        return "أنت في الموقع الآن.", False
    if not site.manager:
        return designer_answer(message, event_key, phone) or f"لم أفهم. اكتب مثلًا: طلب 5 {'خلص' if site.crew else 'جاهز'}", False
    reply = own_design(message, event_key, phone) or quick_reply(message, event_key, phone) or assistant_reply(message, event_key, phone)
    if reply is None:
        reply, balances = ledger_reply(message, event_key, phone)
        reply = keep_waiting(message, event_key, phone, reply or debt_answer(message, balances))
    if reply is None:
        raise ValueError("الرد غير متاح الآن. أعد الإرسال بعد دقيقة.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if not any(row[0] == event_key for row in ledger.chats()):
        # Fixed answers are kept too, so the page shows the whole conversation.
        ledger.append_chat([event_key, f"{datetime.now(ZoneInfo('Asia/Jerusalem')):%Y-%m-%d %H:%M}", phone, message["text"], reply])
    return reply, True


def site_new_order(site, form, event_key, phone):
    if site.crew:
        raise ValueError("فتح الطلبات عند المسؤولين والمصمم فقط.")
    if form.get("kind") not in board.KINDS:
        raise ValueError("اختر نوع العمل.")
    fields = {name: " ".join(form.get(name, "").replace("|", "/").split()) for name in ("name", "work", "price", "deposit", "due", "phone")}
    if form["kind"] in board.FREE_KINDS:
        shop = form["kind"] == "للمطبعة"
        text = " | ".join(filter(None, ("بدون سعر" if shop else "تصليح", SHOP if shop else fields["name"], fields["work"], fields["due"],
                                        "" if shop else fields["phone"])))
        if not fields["work"] or not shop and not fields["name"]:
            raise ValueError("اكتب الاسم وتفاصيل العمل.")
        return save_site_order(site, text, event_key, phone)
    if fields["phone"] and not parse_phone(fields["phone"]):
        raise ValueError("اكتب رقم الهاتف هكذا: 0501234567")
    if form["kind"] != board.KINDS[-1]:
        fields["work"] = f"{form['kind']}: {fields['work']}"
    text = " | ".join(filter(None, ("طلب جديد", fields["name"], fields["work"], fields["price"],
                                    fields["deposit"] and f"عربون {fields['deposit']}", fields["due"], fields["phone"])))
    return save_site_order(site, text, event_key, phone)


def save_site_order(site, text, event_key, phone):
    if site.manager:
        return ledger_reply({"type": "text", "text": text}, event_key, phone)[0]
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    return designer_create(text, ledger, site.view, event_key, phone, site.today)


def site_task(site, form, event_key, phone):
    """Take finished work off the list as the WhatsApp wording does, or turn it into an order card without a price."""
    if site.manager and re.fullmatch(r"\d{1,6}", form.get("move", "")):
        ledger, task = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"]), site.view["tasks"].get(int(form["move"]))
        if task is None and event_key + "-moved" not in site.view["results"]:
            raise ValueError("هذا الشغل ليس في القائمة الآن.")
        task = task or next(entry for entry in site.entries if entry.key == event_key + "-moved")
        name = " ".join(form.get("customer", "").replace("|", "/").split())
        text = " | ".join(filter(None, ("تصليح" if name else "بدون سعر", name or SHOP, task_parts(task)[1].replace("|", "/"), task.due)))
        reply = save_site_order(site, text, event_key, phone)
        saved = {entry.key for entry in ledger.read()}
        if event_key in saved and event_key + "-moved" not in saved:
            ledger.append(Entry(event_key + "-moved", site.today, "task_moved", task.name, 0, task.detail, "", phone))
        return reply
    if re.fullmatch(r"\d{1,6}", form.get("done", "")) and int(form["done"]) in dict(site.tasks()):
        text = f"خلص شغل {form['done']}"
    else:
        raise ValueError("هذا الشغل ليس في القائمة الآن.")
    return task_reply(text, normalize_name(text), sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"]), event_key, phone, site.today, normalize_name)


def site_deal(site, form, event_key, phone):
    """Write down a possible deal, correct it, drop it, or approve it: then it becomes an order in design."""
    if not site.manager:
        raise ValueError("الصفقات المحتملة عند المسؤولين فقط.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])

    def money(field):
        text = re.sub(r"[,٬ ]", "", form.get(field, ""))
        return 0 if text in {"", "0"} else parse_amount(text)

    def person(name):
        found = next((number for number, known in site.staff.items() if known == name), None)
        if not found:
            raise ValueError("اختر المسؤول من القائمة.")
        return site.spelled.get(found, name), found

    if event_key not in site.view["results"]:
        chosen = form.get("edit") or form.get("approve") or form.get("drop") or form.get("hand")
        deal = site.view["deals"].get(int(chosen)) if re.fullmatch(r"\d{1,6}", chosen or "") else None
        if chosen and deal is None:
            raise ValueError("هذه الصفقة ليست في القائمة الآن.")
        if chosen and form.get("seen") != board.stamp(deal):
            raise ValueError("تغيّرت الصفقة بعد أن فتحت الصفحة، ولم يُحفظ شيء. هذه معلوماتها الآن.")
        if form.get("approve"):
            rows = approve_entries(deal, site.view, money("price"), money("deposit"), form.get("until", ""), event_key, site.today, phone, normalize_name, name_matches,
                                   phone if site.is_me(site.view["deal_holders"].get(int(chosen), "")) else None)
        elif form.get("hand"):
            rows = [hand_deal(deal, *person(form.get("person")), site.view, event_key, site.today, phone, normalize_name)]
        elif form.get("drop"):
            rows = [Entry(event_key, site.today, "deal_dropped", deal.name, 0, deal.detail, "", phone)]
        else:
            rows = [deal_entry(event_key, site.today, form.get("name", ""), form.get("phone", ""), form.get("work", ""), money("price"),
                               form.get("due", ""), phone, site.view, deal)]
            if not deal and form.get("person"):
                rows.append(hand_deal(rows[0], *person(form["person"]), site.view, event_key + "-who", site.today, phone, normalize_name))
        ledger.append(*rows)
    entries = ledger.read()
    view = project(entries, normalize_name)
    return " ".join(describe(entry, view["results"][entry.key]) for entry in entries if entry.key in {event_key, event_key + "+deposit", event_key + "-who"})


def site_stock(site, form, event_key, phone):
    """What arrived, what was used, the right count, a new item, or a corrected name: the same steps as in the conversation."""
    if not site.manager:
        raise ValueError("المخزون عند المسؤولين فقط.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    session = assistant.Session(ledger, event_key, phone, site.today, normalize_name, name_matches)
    saved = next((entry for entry in site.entries if entry.key.startswith(event_key + "-")), None)
    if saved:  # the same form again: finish what is missing, change nothing twice
        session.apply_stock(saved)
        return describe(saved, (saved.name, 0, 0, ""))
    item, spec, change = form.get("item", ""), form.get("spec", ""), form.get("change")
    if change == "edit":
        return session.edit_stock(item, spec, form.get("name", ""), form.get("size", ""), form.get("unit", ""), form.get("category", ""))
    amount = "0" if change == "zero" else form.get("quantity", "").replace("٬", "").replace("٫", ".")
    if not re.fullmatch(r"\d{1,7}(?:[.,]\d{1,3})?", amount):
        raise ValueError("اكتب الكمية بالأرقام، مثل 3 أو 2.5.")
    amount = float(re.sub(r",(?=\d{3}$)", "", amount).replace(",", "."))
    if change == "new":
        return session.update_stock(item, spec, "add" if amount else "set", amount, True, form.get("unit", ""), form.get("category", ""))
    if change not in {"add", "remove", "set", "zero"}:
        raise ValueError("لم يُحدَّد أي تغيير.")
    if not session.find_stock(item, spec)[0]:
        raise ValueError("هذا الصنف ليس في المخزون الآن. لم يتغير شيء.")
    return session.update_stock(item, spec, "set" if change == "zero" else change, amount, False, "", "")


def site_memo(site, form, event_key, phone):
    """A personal memo: a new one, another time or text, or finished. The same steps as in the conversation."""
    if not site.manager:
        raise ValueError("المذكرات عند المسؤولين فقط.")
    session = assistant.Session(sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"]), event_key, phone, site.today, normalize_name, name_matches)
    saved = next((entry for entry in site.entries if entry.key.startswith(event_key + "-")), None)
    if saved:  # the same form again
        return describe(saved, (saved.name, 0, 0, ""))
    chosen = form.get("done") or form.get("edit") or "0"
    if not re.fullmatch(r"\d{1,6}", chosen):
        raise ValueError("هذه المذكرة ليست في القائمة الآن.")
    if form.get("done"):
        session.cancel_reminder(int(chosen))
        return "شُطبت المذكرة."
    session.set_reminder("", form.get("day", ""), form.get("time", ""), form.get("text", ""), int(chosen))
    return "حُفظت المذكرة، ويصلك تذكير في موعدها."


def site_sale(site, form, event_key, phone):
    """Record a quick sale, a petty cash expense or a count of the cash, or take back one recorded by mistake."""
    if site.crew:
        raise ValueError("البيع عند المسؤولين والمصمم فقط.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if event_key not in site.view["results"]:
        if form.get("void"):
            sale = next((sale for sale in site.view["sales"] + site.view["unpaid"] + site.view["expenses"] + site.view["returned"] if sale.key == form["void"]), None)
            if sale is None or not site.may_void(sale):
                raise ValueError("هذا السطر ليس في القائمة الآن.")
            entry = void_entry(event_key, site.today, sale, phone)
        elif form.get("paid"):
            sale = next((sale for sale in site.view["unpaid"] if sale.key == form["paid"]), None)
            if sale is None:
                raise ValueError("هذا البيع ليس بانتظار الدفع الآن.")
            try:
                amount = parse_amount(form.get("got", ""))
            except ValueError:
                raise ValueError("اكتب المبلغ الذي استلمته رقمًا كاملًا بالشيكل، بدون أغورات.") from None
            entry = sale_paid_entry(event_key, site.today, sale, amount, form.get("method", ""), phone)
        elif form.get("edit"):
            sale = next((sale for sale in site.view["unpaid"] if sale.key == form["edit"]), None)
            if sale is None or not site.may_void(sale):
                raise ValueError("هذا البيع ليس بانتظار الدفع الآن.")
            if form.get("seen") != board.stamp(sale):
                raise ValueError("تغيّر البيع بعد أن فتحت الصفحة، ولم يُحفظ تعديلك. هذه معلوماته الآن، عدّلها من جديد.")
            entry = sale_edit_entry(event_key, site.today, sale, form.get("name", ""), form.get("work", ""),
                                    parse_amount(re.sub(r"[,٬ ]", "", form.get("amount", ""))), form.get("promise", ""), phone)
        elif ("counted" in form or "main" in form) and not site.manager:
            raise ValueError("تصحيح الصندوق ونقل المال منه عند المسؤولين فقط.")
        elif form.get("counted") == "0":
            entry = Entry(event_key, site.today, "cash_count", CASH, 0, "", "", phone)
        else:
            try:
                amount = parse_amount(form.get("counted") or form.get("main") or form.get("spent") or form.get("amount", ""))
            except ValueError:
                raise ValueError("اكتب المبلغ رقمًا كاملًا بالشيكل، بدون أغورات.") from None
            due = form.get("promise", "") if form.get("method") == LATER else ""
            if due and (not re.fullmatch(r"\d{4}-\d\d-\d\d", due) or parse_due(due) < site.today):
                raise ValueError("اختر موعد الدفع: اليوم أو بعده، أو اتركه فارغًا.")
            entry = (Entry(event_key, site.today, "cash_count", CASH, amount, "", "", phone) if form.get("counted") else
                     expense_entry(event_key, site.today, "", amount, phone, site.view, True) if form.get("main") else
                     expense_entry(event_key, site.today, form.get("why", ""), amount, phone, site.view) if form.get("spent") else
                     sale_entry(event_key, site.today, form.get("work", ""), amount, form.get("method", ""), form.get("name", ""), phone, due))
        more = []
        if entry.kind == "sale_due" and form.get("holder") in site.staff.values():
            more = [quick_entry(event_key + "-who", site.today, entry, form["holder"], phone)]
        ledger.append(entry, *more)
    entries = ledger.read()
    view = project(entries, normalize_name)
    saved = next(entry for entry in entries if entry.key == event_key)
    total = f"\nمجموع البيع السريع اليوم: {sales_total(view, site.today):,} ₪." if saved.kind in {"sale", "sale_paid", "sale_void"} else ""
    return f"{describe(saved, view['results'][event_key])}{total}\nفي الصندوق الصغير الآن: {view['cash']:,} ₪."


def site_purse(site, form, event_key, phone):
    """What a collector paid out of the money they hold, a correction of the amount, or taking back a wrong line."""
    if not site.collects():
        raise ValueError("هذه الصفحة لمن يستلم الدفعات فقط.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if event_key not in site.view["results"]:
        if form.get("nottaken"):
            entry = not_taken_entry(event_key, site.today, site.view["purses"].get(phone, {}).get(form["nottaken"], (None,))[0], phone, site.view)
        elif form.get("void"):
            line = site.view["purses"].get(phone, {}).get(form["void"], (None,))[0]
            if line is None or line.kind != "purse_out":
                raise ValueError("هذا السطر ليس في القائمة الآن.")
            entry = Entry(event_key, site.today, "purse_void", line.name, line.amount, f"{line.key} | {line.detail}", "", phone)
        else:
            text = re.sub(r"[,٬ ]", "", form.get("counted", form.get("amount", "")))
            try:
                amount = 0 if text == "0" and "counted" in form else parse_amount(text)
            except ValueError:
                raise ValueError("اكتب المبلغ رقمًا كاملًا بالشيكل، بدون أغورات.") from None
            if form.get("what") == WAGE and form.get("about") not in {name for name, _ in site.hired.values()}:
                raise ValueError("اختر العامل من القائمة.")
            entry = (Entry(event_key, site.today, "purse_count", "المال مع مسؤول القبض", amount, "", "", phone) if "counted" in form else
                     purse_entry(event_key, site.today, form.get("what", ""), form.get("about", ""), amount, phone, site.view))
        ledger.append(entry)
    entries = ledger.read()
    view = project(entries, normalize_name)
    return f"{describe(next(entry for entry in entries if entry.key == event_key), view['results'][event_key])} معك الآن: {purse_text(purse_total(view, phone))}."


def site_payment_date(site, form, event_key, phone):
    """When a customer pays the balance or the price of a waiting quick sale, or a payment that arrived for the balance."""
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    answered = form.get("received") or form.get("missing")
    if answered and event_key not in site.view["results"]:
        ledger.append(confirm_taken(site.view["awaiting"].get(answered, (None,))[0], site.view, event_key, site.today, phone, "received" in form))
    elif event_key not in site.view["results"]:
        sale = next((sale for sale in site.view["unpaid"] if sale.key == form.get("job")), None)
        name, balance = site.view["balances"].get(normalize_name(form.get("name", "")), ("", 0))
        if site.crew or sale is None and not (site.manager and balance and "job" not in form):
            raise ValueError("هذا المبلغ ليس بانتظار الدفع الآن.")
        if "got" in form and sale is None:
            try:
                amount = parse_amount(form["got"])
            except ValueError:
                raise ValueError("اكتب المبلغ الذي استلمته رقمًا كاملًا بالشيكل، بدون أغورات.") from None
            order = next((job for job in site.view["jobs"] if form.get("order") and str(order_number(job)) == form["order"]
                          and normalize_name(job.name) == normalize_name(name)), None)
            if form.get("order") and not order:
                raise ValueError("هذا الطلب ليس لهذا الزبون. لم يُحفظ شيء.")
            owed, method = site.view["dues"].get(order.key, 0) if order else balance, "تحويل بنكي" if form.get("method") == "تحويل" else "نقدا"
            if amount > owed:
                raise ValueError(f"الباقي {owed:,} ₪ فقط. لم يُحفظ شيء.")
            ledger.append(Entry(event_key, site.today, "receipt", name, amount, f"طلب رقم {form['order']} | {method}" if order else method, "", phone))
            return site_payment_date(open_site(phone, "", site.csrf, locked=True), form, event_key, phone)
        due = form.get("promise", "")
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", due) or parse_due(due) < site.today:
            raise ValueError("اختر موعد الدفع: اليوم أو بعده.")
        ledger.append(sale_date_entry(event_key, site.today, sale, due, phone) if sale else
                      Entry(event_key, site.today, "promise", name, 0, "", due, phone))
    entries = ledger.read()
    saved = next(entry for entry in entries if entry.key == event_key)
    return describe(saved, project(entries, normalize_name)["results"][event_key])


def site_quick(site, form, event_key, phone):
    """Pass the work of a quick sale to someone else, or mark it finished."""
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if event_key not in site.view["results"]:
        sale, person, done = site.view["quick"].get(form.get("job"), (None, "", True))
        if sale is None or site.crew and (done or not site.is_me(person)):
            raise ValueError("هذا الشغل ليس عندك الآن.")
        if "design" in form:
            if not form["design"]:
                raise ValueError(NOT_UPLOADED)
            ledger.append(design_entry(event_key, site.today, sale, form["design"], phone))
            return "حُفظ ملف التصميم. يستطيع تنزيله كل من يرى هذا الشغل."
        to = form.get("person", "")
        if to and to not in site.staff.values() or not to and done:
            raise ValueError("لم يُحدَّد أي تغيير.")
        if to and not done and normalize_name(to) == normalize_name(person):
            raise ValueError(f"الشغل عند {to} الآن.")
        ledger.append(quick_entry(event_key, site.today, sale, to, phone))
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, (saved.name, 0, 0, ""))


def site_quiet(site, form, event_key, phone):
    """Stop the automatic messages to someone on holiday until a date, or start them again."""
    if not site.manager:
        raise ValueError("تسجيل الإجازة عند المسؤولين فقط.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if event_key not in site.view["results"]:
        phones = {name: number for number, name in site.staff.items()}
        everyone = {**phones, **{name: key for key, name in site.people()}}
        who, instead, until = everyone.get(form.get("person")), phones.get(form.get("instead"), ""), form.get("until", "")
        if not who:
            raise ValueError("اختر من في إجازة.")
        if form.get("stop"):
            until = FOR_GOOD
        if form.get("over"):
            until, instead = (date.fromisoformat(site.today) - timedelta(days=1)).isoformat(), ""
        elif not re.fullmatch(r"\d{4}-\d\d-\d\d", until) or parse_due(until) < site.today:
            raise ValueError("اختر آخر يوم في الإجازة.")
        if instead == who:
            raise ValueError("اختر شخصًا آخر لاستلام الرسائل.")
        ledger.append(Entry(event_key, site.today, "quiet", form["person"], 0, f"{who} | {instead}", until, phone))
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, (saved.name, 0, 0, ""))


def site_attend(site, form, event_key, phone):
    """A manager confirms that someone worked on a day, with the hours, or that they did not come."""
    if not site.manager:
        raise ValueError("تأكيد الحضور عند المسؤولين فقط.")
    who = {name: key for key, name in site.people()}.get(form.get("person"))
    if who not in site.hired:
        raise ValueError("اختر العامل من صفحة العمال.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if event_key not in site.view["results"]:
        ledger.append(attendance_entry(event_key, site.today, form["person"], who, form.get("worked", ""), form.get("start", ""),
                                       form.get("end", ""), phone, bool(form.get("absent"))))
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, (saved.name, 0, 0, ""))


def site_worker(site, form, event_key, phone):
    """Add a worker, with or without a phone, or the phone of one who has none yet."""
    if not site.manager:
        raise ValueError("إضافة العمال عند المسؤولين فقط.")
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if event_key not in site.view["results"]:
        name, role = (" ".join(form.get(field, "").replace("|", "/").split())[:60] for field in ("person", "role"))
        number, key = parse_phone(form.get("phone", "")), normalize_name(name)
        if form.get("phone") and not number:
            raise ValueError("رقم الهاتف غير صحيح. اكتبه هكذا: 0501234567")
        if number and (number in site.view["phones"].values() or number in ALLOWED_SENDERS):
            raise ValueError("هذا الرقم مسجّل لشخص آخر.")
        if key in site.others:  # already here, without a number
            if not number:
                raise ValueError(f"{name} موجود في قائمة العمال.")
            if on_holiday(site.view, key, site.today):
                raise ValueError(f"أرجع {name} إلى العمل أولًا، ثم أضف رقمه.")
            ledger.append(Entry(event_key, site.today, "phone", site.others[key], 0, number, "", phone))
        else:
            if len(key) < 2 or not re.search(r"[^\W\d_]", key):
                raise ValueError("اكتب اسم العامل.")
            if normalize_name(role) == "مصمم":
                raise ValueError("المصمم يرى صفحات أكثر من العامل، ولا يُضاف من هنا. اختر وظيفة أخرى.")
            if key in site.view["balances"]:
                raise ValueError("هذا اسم زبون مسجّل. اكتب اسم العامل الكامل.")
            words = set(key.split())
            close = next((other for person, other in site.people() for known in (other, site.hired.get(person, ("",))[0])
                          if known and (words <= set(normalize_name(known).split()) or set(normalize_name(known).split()) <= words)), None)
            if close:
                raise ValueError(f"يوجد اسم قريب في القائمة: {close}. اكتب الاسم بطريقة تميّز بينهما.")
            ledger.append_worker(name, role)
            ledger.append(Entry(event_key, site.today, "hired", name, 0, role, "", phone),
                          *([Entry(event_key + "+phone", site.today, "phone", name, 0, number, "", phone)] if number else []))
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, (saved.name, 0, 0, ""))


def site_change(phone, csrf, page, number, form):
    """Apply one submitted form. Returns (saved, text, order number, site) for the next page."""
    # Sending the same form twice gives the same key, so nothing is recorded twice.
    event_key = "site-" + hashlib.sha256(json.dumps([phone, page, number, sorted(form.items())]).encode()).hexdigest()
    with message_lock:
        site = open_site(phone, "", csrf, locked=True)
        job = site.order(number) if site and number else None
        if site is None or number and job is None:
            return False, "هذا الطلب ليس عندك الآن.", None, site
        shown = False
        try:
            if page == "chat":
                reply, shown = site_chat(site, form, event_key, phone)
            elif page == "deals":
                reply = site_deal(site, form, event_key, phone)
            elif page == "stock":
                reply = site_stock(site, form, event_key, phone)
            elif page == "memo":
                reply = site_memo(site, form, event_key, phone)
            elif page == "task":
                reply = site_task(site, form, event_key, phone)
            elif page == "attend":
                reply = site_attend(site, form, event_key, phone)
            elif page == "worker":
                reply = site_worker(site, form, event_key, phone)
            elif page == "quiet":
                reply = site_quiet(site, form, event_key, phone)
            elif page == "money":
                reply = site_payment_date(site, form, event_key, phone)
            elif page == "purse":
                reply = site_purse(site, form, event_key, phone)
            elif page == "quick":
                reply = site_quick(site, form, event_key, phone)
            elif page == "sales":
                reply = site_sale(site, form, event_key, phone)
            else:
                reply = (site_order_change if job else site_new_order)(site, *([job] if job else []), form, event_key, phone)
        except ValueError as error:
            return False, str(error), number, site
        saved = next((entry for entry in sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"]).read() if entry.key == event_key), None)
        if page in {"stock", "memo"}:
            return True, reply, None, site
        if saved and page in {"new", "sales"} and form.get("design") and saved.kind in {"order", "sale_due"}:
            ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
            if event_key + "-design" not in {entry.key for entry in ledger.read()}:
                ledger.append(design_entry(event_key + "-design", site.today, saved, form["design"], phone))
            reply += "\nحُفظ معه ملف التصميم."
        if saved is None and page != "chat":
            return False, reply, number, site
        try:
            lines = send_notices(event_key, os.environ["MESSENGER_AGENT_API_KEY"],
                                 os.environ["PRINT_WHATSAPP_ACCOUNT_ID"], ask=page == "chat")
        except (LedgerUnavailable, URLError, OSError):
            lines = ["حُفظ التغيير، لكن تعذّر إرسال رسالة واتساب عنه. أبلغ المسؤول بنفسك."]
        return True, "\n".join([*([] if shown else [reply]), *lines]), number or (order_number(saved) if saved else None), site


def refresh_orders_page():
    """Bring the open-orders tab up to date. It never affects a reply: any failure is only logged."""
    global written_page
    spreadsheet_id = os.environ.get("PRINT_LEDGER_SHEET_ID")
    if not spreadsheet_id:
        return
    try:
        now = datetime.now(ZoneInfo("Asia/Jerusalem"))
        ledger = sheet_ledger(spreadsheet_id)
        entries = ledger.read()
        source = (now.date(), entries)
        if source == written_page:
            return
        view = project(entries, normalize_name)
        designers = designer_names(ledger.workers(), normalize_name)
        staff = staff_phones(view, designers, normalize_name)
        rows = orders_page(entries, view, now.date(),
                           lambda job: responsible(job, view, staff, designers, normalize_name)[1], normalize_name)
        if rows == written_page:
            return
        title = [f"الطلبات الجارية: {len(rows)} — مطبعة السلام — آخر تحديث {now:%Y-%m-%d %H:%M}"]
        ledger.write_orders_page([title + [""] * (len(PAGE_HEADER) - 1), PAGE_HEADER, *rows], PAGE_WIDTHS)
        written_page = source
    except Exception as error:
        print(f"Orders page not updated ({type(error).__name__})", flush=True)


def send_daily_report(api_key, account_id):
    """Send the morning report and each person's open orders, or the evening summary, once each.
    True when nothing is left for now."""
    now = datetime.now(ZoneInfo("Asia/Jerusalem"))
    day = f"{now:%Y-%m-%d}"
    evening = now.hour in EVENING_HOURS
    done = f"{'evening' if evening else 'daily'}-{day}"
    if not evening and now.hour not in REPORT_HOURS or done in recent_replies:
        return True
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    sent = {row[0] for row in ledger.chats()}
    entries = ledger.read()
    view, complete = project(entries, normalize_name), True
    if evening:
        report = evening_text(ledger, entries, view)
        messages = [(f"{done}-{phone[-4:]}", phone, "ملخص اليوم", report) for phone in EVENING_PHONES]
    else:
        report = report_text(ledger, view)
        messages = [(f"{done}-{phone[-4:]}", phone, "التقرير اليومي", report) for phone in REPORT_PHONES]
        tasks = daily_tasks(view, designer_names(ledger.workers(), normalize_name), day, normalize_name)
        messages += [(f"tasks-{day}-{phone[-4:]}", phone, "متابعة الطلبات", text) for phone, text in tasks.items()]
    # Once ever, apart from the reports, which people may forward.
    messages += [(f"site-short-{phone[-4:]}", phone, "رابط الموقع", site_link(phone))
                 for phone in (*EVENING_PHONES, *linked_phones(entries, ledger.workers()))]
    for key, phone, title, text in messages:
        if key in sent or key in recent_replies:
            continue
        away = on_holiday(view, phone, day)
        if away:
            if title != "متابعة الطلبات" or not away[2] or on_holiday(view, away[2], day):
                continue  # not kept for later; from the day after the holiday everything goes out as usual
            phone, text = away[2], f"{away[0]} {away_text(away[1])}. هذه طلباته، تصل إليك بدلًا منه:\n\n{text}"
        try:
            # The fixed message id gives a repeated attempt the same idempotency key.
            delivered = send_reply(api_key, account_id, phone[1:] + "@c.us", key, text)
        except (URLError, OSError) as error:
            print(f"Daily message not sent ({getattr(error, 'code', 'unavailable')})", flush=True)
            delivered = False
        if not delivered:
            complete = False  # the others still get theirs
            continue
        if key.startswith("site-short-"):
            text = "أُرسل الرابط الشخصي."  # the link itself is never stored
        remember(key, text)
        ledger.append_chat([key, f"{now:%Y-%m-%d %H:%M}", phone, title, text])
    if complete:
        remember(done, "")
    return complete


def send_reminders(api_key, account_id):
    """Send every reminder whose time has come, once each. One that could not go out in time still goes, with its time."""
    now = datetime.now(ZoneInfo("Asia/Jerusalem"))
    if now.hour not in AWAKE_HOURS:
        return
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    view = project(ledger.read(), normalize_name)
    for number, entry in view["reminders"].items():
        _, at, phone, text = reminder_parts(entry)
        if (entry.due, at) > (f"{now:%Y-%m-%d}", f"{now:%H:%M}"):
            continue
        late = entry.due != f"{now:%Y-%m-%d}" or int(at[:2]) * 60 + int(at[3:]) + 30 < now.hour * 60 + now.minute
        kind = "reminder_sent"
        try:
            # The fixed message id gives a repeated attempt the same idempotency key.
            if not send_reply(api_key, account_id, phone[1:] + "@c.us", "reminder-" + entry.key,
                              f"تذكير: {text}" + (f"\n(كان موعده {entry.due} الساعة {at})" if late else "")):
                continue
        except HTTPError as error:
            print(f"Reminder not sent ({error.code})", flush=True)
            if error.code in {401, 403, 409, 429} or error.code >= 500:
                continue  # may pass: tried again in a minute
            kind = "reminder_off"  # this number does not take messages
        ledger.append(Entry(f"{kind}-{hashlib.sha256(entry.key.encode()).hexdigest()}", f"{now:%Y-%m-%d}", kind, entry.name, 0, str(number), "", entry.source))


def watch_reminders(api_key, account_id):
    while True:
        time.sleep(60)
        try:
            with message_lock:
                send_reminders(api_key, account_id)
        except Exception as error:  # this thread must go on
            print(f"Reminders not read ({type(error).__name__})", flush=True)


def assistant_enabled(message):
    text = message.get("text")
    return bool(os.environ.get("ANTHROPIC_API_KEY") and os.environ.get("PRINT_LEDGER_SHEET_ID")
                and message.get("type") == "text" and isinstance(text, str)
                and text.strip() and len(text) <= 4000
                and normalize_name(text) not in DEBT_LIST_REQUESTS)


def remember(event_key, reply):
    recent_replies[event_key] = reply
    if len(recent_replies) > 200:
        recent_replies.popitem(last=False)


def quick_reply(message, event_key, sender):
    """Answer clear fixed wording without spending Claude credit; None leaves it to Claude."""
    if not assistant_enabled(message) or event_key in recent_replies:
        return None
    text = message["text"]
    query = normalize_name(text)
    about_order = is_task_command(text, query) or is_order_command(text, query)
    try:
        opening = None if about_order else parse_new_customer(text)
        command = opening or (None if about_order else parse_command(text, normalize_name))
    except ValueError:
        return None
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    entries = ledger.read()
    if any(entry.key.startswith(event_key + "-") for entry in entries):
        return None  # Claude already saved something from this message.
    view = project(entries, normalize_name)
    if command and event_key not in view["results"]:
        kind, name = command[:2]
        known = normalize_name(name) in view["balances"]
        close = name_matches(normalize_name(name), [item[0] for item in view["balances"].values()])
        if opening and (known or close or len(name.split()) > 2):
            return None  # A longer "name" may be a sentence.
        if kind == "customer" and known or kind not in {"price", "phone", "sale", "sale_due", "cash_out", "cash_main"} and close and not known:
            return None
        if not opening and command[5] and (not known or normalize_name(name) in {normalize_name(sale.name) for sale in view["unpaid"]}):
            return None  # Claude decides whether the money is for a waiting quick sale.
    fixed = (query in REPORT_REQUESTS | EVENING_REQUESTS | PAGE_REQUESTS | SALES_REQUESTS | CASH_REQUESTS or about_order or command or "|" in text or WORKERS_REQUEST.fullmatch(query) or PAY_REQUEST.fullmatch(query)
             or query in PAY_LIST_REQUESTS or query in OPEN_JOBS_REQUESTS
             or JOB_REQUEST.fullmatch(query) or re.match(r"سعر\s", query)
             or BALANCE_QUESTION.fullmatch(query) or query in {"المقبوضات", "الشيكات المستلمة"})
    if not fixed:
        return None
    reply, balances = ledger_reply(message, event_key, sender)
    if reply is None and BALANCE_QUESTION.fullmatch(query):
        reply = debt_answer(message, balances)
    if reply is None or reply.startswith(UNSURE):
        return None
    try:
        # Kept with the conversation so that Claude understands a follow-up question.
        now = datetime.now(ZoneInfo("Asia/Jerusalem"))
        ledger.append_chat([event_key, now.strftime("%Y-%m-%d %H:%M"), sender, text, reply])
    except LedgerUnavailable:
        print("Conversation was not stored", flush=True)
    remember(event_key, reply)
    return reply


def send_now(phone, key, text):
    """Send one message someone asked for. The key makes a repeated attempt send nothing twice."""
    try:
        return send_reply(os.environ["MESSENGER_AGENT_API_KEY"], os.environ["PRINT_WHATSAPP_ACCOUNT_ID"],
                          phone[1:] + "@c.us", "message-" + key, text)
    except (URLError, OSError) as error:
        print(f"Requested message not sent ({getattr(error, 'code', 'unavailable')})", flush=True)
        return False


def keep_waiting(message, event_key, sender, reply):
    """Without credit, a message that the fixed replies cannot answer is stored to be carried out later by hand."""
    if event_key not in no_credit or reply and not reply.startswith(UNSURE):
        return reply
    ledger = sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"])
    if not any(row[0] == event_key for row in ledger.chats()):
        # Must succeed: otherwise the message is delivered again instead of being lost.
        ledger.append_chat([event_key, f"{datetime.now(ZoneInfo('Asia/Jerusalem')):%Y-%m-%d %H:%M}", sender, message["text"], WAITING])
    no_credit.discard(event_key)
    remember(event_key, WAITING)
    return WAITING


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
        # Claude never sees the waiting ones, or it would carry them out a second time.
        history = [(row[3], row[4]) for row in chats if row[2] == sender and row[4] != WAITING]
        try:
            reply = respond(claude_client(api_key), ledger, text, event_key, sender, now,
                            history, payables_text(), normalize_name, name_matches, send_now)
        except NoCredit:
            no_credit.add(event_key)
            return None
        except AssistantUnavailable:
            return None
        try:
            # Stored before sending, so a redelivery after a restart sends the same text.
            ledger.append_chat([event_key, now.strftime("%Y-%m-%d %H:%M"), sender, text, reply])
        except LedgerUnavailable:
            print("Conversation was not stored", flush=True)
    remember(event_key, reply)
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
    if chat_id == OWN_CHAT:
        text = OWN_MARK + text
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
        if urlsplit(self.path).path.split("/")[1:2] == ["site"]:
            self.site_get()
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Alsalam Webhook Online")

    def site_page(self, html, nonce, status=200):
        body = html.encode()
        self.send_response(status)
        for name, value in (
            ("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"), ("X-Frame-Options", "DENY"),
            ("Referrer-Policy", "same-origin"), ("X-Robots-Tag", "noindex"),
            ("Content-Security-Policy", f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; "
                                        "connect-src 'self' https://www.googleapis.com; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"),
        ):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def site_session(self):
        """(phone, form token) from a valid cookie, or (None, "")."""
        secret = os.environ.get("WEBHOOK_SECRET")
        match = re.search(r"(?:^|;\s*)staff=([^;\s]+)", self.headers.get("Cookie", ""))
        phone = board.signed_phone(secret, "session", match[1]) if secret and match else None
        return phone, board.digest(secret, "form:" + match[1]) if phone else ""

    def log_request(self, code="-", size="-"):
        """The usual access line, without the word of the short link."""
        line = re.sub(r"/site/[A-Za-z0-9]{8}(?![A-Za-z0-9])", "/site/…", self.requestline)
        self.log_message('"%s" %s %s', line, str(getattr(code, "value", code)), str(size))

    def site_enter(self, code, who=""):
        """The managers' short link asks once for the name; a designer's own link signs in as that designer only."""
        nonce, secret = secrets.token_urlsafe(16), os.environ.get("WEBHOOK_SECRET")
        code = code.strip().lower()

        def matches(phone=""):
            return hmac.compare_digest(code.encode(), board.short_code(secret, phone).encode())

        names, designers, linked = {}, [], []
        if secret and re.fullmatch("[a-z0-9]{8}", code) and "+" + who not in ALLOWED_SENDERS:
            try:
                names = open_site(EVENING_PHONES[0], nonce, "").staff
                designers, linked = linked_phones(*site_snapshot, crew=False), linked_phones(*site_snapshot)
            except LedgerUnavailable:
                pass
        if secret and matches():
            allowed = "+" + who in ALLOWED_SENDERS or "+" + who in designers
        else:
            who = next((phone[1:] for phone in linked if matches(phone)), "")
            allowed = bool(who)
            if not allowed:
                self.site_page(board.login_page(nonce, wrong=True), nonce, 403)
                return
        if allowed:
            self.send_response(303)
            self.send_header("Set-Cookie", f"staff={board.sign(secret, 'session', '+' + who, board.SESSION_SECONDS)}; Path=/site; "
                                           f"Max-Age={board.SESSION_SECONDS}; HttpOnly; Secure; SameSite=Lax")
            self.send_header("Location", "/site/home" if "+" + who in ALLOWED_SENDERS else "/site")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.site_page(board.names_page(nonce, board.short_code(secret), [
            (phone, names.get(phone, "0" + phone[4:])) for phone in (*EVENING_PHONES, *designers)]), nonce)

    def site_get(self):
        nonce, url = secrets.token_urlsafe(16), urlsplit(self.path)
        phone, csrf = self.site_session()
        short = re.fullmatch(r"/site/([A-Za-z0-9]{8})/?", url.path)
        if short and short[1] != "customer":
            secret = os.environ.get("WEBHOOK_SECRET", "")
            # The managers' link also lets a browser that chose the designer's name choose again.
            if phone is None or phone not in ALLOWED_SENDERS and hmac.compare_digest(
                    short[1].lower().encode(), board.short_code(secret).encode()):
                self.site_enter(short[1])
                return
            self.send_response(303)  # already signed in on this browser
            self.send_header("Location", "/site/home" if phone in ALLOWED_SENDERS else "/site")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if phone is None:
            self.site_page(board.login_page(nonce), nonce)
            return
        if url.path == "/site/who" and phone in ALLOWED_SENDERS:
            self.site_enter(board.short_code(os.environ["WEBHOOK_SECRET"]))
            return
        query = {name: values[0] for name, values in parse_qs(url.query).items()}
        shown = site_results.pop(query.get("m"), None)
        flash = shown[1:] if shown and shown[0] == phone else None
        try:
            site = open_site(phone, nonce, csrf, flash)
        except LedgerUnavailable:
            self.site_page(board.page("مطبعة السلام", "<h1>السجل غير متاح الآن</h1><p>حدّث الصفحة بعد دقيقة.</p>", nonce), nonce, 503)
            return
        if site is None:
            self.site_page(board.login_page(nonce), nonce)
            return
        number = re.fullmatch(r"/site/order/([0-9]{1,6})", url.path)
        job = site.order(int(number[1])) if number else None
        if job:
            html = site.order_page(job, editing="edit" in query)
        elif url.path in {"/site/new", "/site/customer"} and not site.crew:  # the second is the old address
            html = site.new_page()
        elif url.path == "/site/chat":
            rows, busy = [], False
            if site.manager and message_lock.acquire(timeout=3):
                try:
                    rows = [(row[3], row[4]) for row in sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"]).chats()
                            if row[2] == phone and not row[0].startswith(("daily-", "tasks-", "evening-", "site-link-", "site-short-"))][-15:]
                except LedgerUnavailable:
                    busy = True
                finally:
                    message_lock.release()
            elif site.manager:
                busy = True
            html = site.chat_page(rows, busy)
        elif url.path == "/site/mine":
            html = site.board(mine=True, part=query.get("s", ""))
        elif url.path == "/site/sales" and not site.crew:
            html = site.sales_page(int(query["d"]) if re.fullmatch(r"[0-9]{1,4}", query.get("d", "")) else 0, part=query.get("s", ""))
        elif url.path == "/site/money" and site.manager:
            html = site.money_page(query.get("s", ""))
        elif url.path == "/site/approve" and site.collects():
            html = site.approve_page()
        elif url.path == "/site/purse" and site.collects():
            html = site.purse_page()
        elif url.path == "/site/closed" and site.manager:
            html = site.finished_page(int(query["d"]) if re.fullmatch(r"[0-9]{1,3}", query.get("d", "")) else 0)
        elif url.path == "/site/deals" and site.manager:
            html = site.deals_page()
        elif url.path == "/site/stock" and site.manager:
            rows = None
            if message_lock.acquire(timeout=3):
                try:
                    rows = assistant.Session(sheet_ledger(os.environ["PRINT_LEDGER_SHEET_ID"]), "", phone, site.today, normalize_name, name_matches).stock_rows()
                except LedgerUnavailable:
                    pass
                finally:
                    message_lock.release()
            html = site.stock_page(rows)
        elif url.path == "/site/memo" and site.manager:
            html = site.memo_page()
        elif url.path == "/site/home":
            html = site.home()
        elif url.path == "/site/workers" and site.manager:
            html = site.workers_page(query.get("s", ""), query.get("day", ""))
        elif url.path == "/site/today" and site.manager:
            html = site.today_page(int(query["d"]) if re.fullmatch(r"[0-9]{1,3}", query.get("d", "")) else 0)
        else:
            html = site.board(part=query.get("s", ""))
        self.site_page(html, nonce)

    def site_post(self):
        size = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,5}", size) or int(size) > 20000:
            self.send_error(400)
            return
        body, secret = self.rfile.read(int(size)).decode("utf-8", "replace"), os.environ.get("WEBHOOK_SECRET")
        if self.path == "/site/login":
            phone = board.signed_phone(secret, "login", body) if secret else None
            if phone is None:
                self.send_error(403)
                return
            self.send_response(204)
            self.send_header("Set-Cookie", f"staff={board.sign(secret, 'session', phone, board.SESSION_SECONDS)}; Path=/site; "
                                           f"Max-Age={board.SESSION_SECONDS}; HttpOnly; Secure; SameSite=Lax")
            self.end_headers()
            return
        phone, csrf = self.site_session()
        form = {name: values[0].strip() for name, values in parse_qs(body).items()}
        if self.path == "/site/enter":
            self.site_enter(form.get("code", ""), form.get("who", ""))
            return
        if phone is None or not hmac.compare_digest(form.pop("csrf", "").encode(), csrf.encode()):
            self.send_error(403)
            return
        if self.path == "/site/upload":
            self.site_upload(phone, form)
            return
        number = re.fullmatch(r"/site/order/([0-9]{1,6})", self.path)
        page = self.path.removeprefix("/site/")
        back = form.pop("back", None)
        if page == "task":
            back = back or "1"
        if not number and page not in {"new", "chat", "task", "sales", "quiet", "attend", "worker", "quick", "money", "purse", "deals", "stock", "memo"}:
            self.send_error(404)
            return
        attached = attach_design(form)  # before the lock: Google may take seconds
        try:
            saved, text, order, site = site_change(
                phone, csrf, page, int(number[1]) if number else None, form)
        except LedgerUnavailable:
            saved, text, order, site = False, "السجل غير متاح الآن. تحقق إن كان التغيير قد حُفظ قبل أن تعيده.", None, None
        if saved and not attached:
            text += "\nلكن ملف التصميم لم يُربط. افتح الطلب وارفعه من جديد."
        if not saved and page in {"new", "sales"} and site and not site.crew:
            # Keep what was typed, next to the reason.
            site.nonce, site.flash = secrets.token_urlsafe(16), (False, text)
            self.site_page(site.new_page(form) if page == "new" else site.sales_page(0, form), site.nonce)
            return
        if not saved and page == "deals" and site and site.manager and not {"edit", "approve", "drop", "hand"} & form.keys():
            site.nonce, site.flash = secrets.token_urlsafe(16), (False, text)
            self.site_page(site.deals_page(form), site.nonce)
            return
        if not saved and page == "memo" and site and site.manager and not {"done", "edit"} & form.keys():
            site.nonce, site.flash = secrets.token_urlsafe(16), (False, text)
            self.site_page(site.memo_page(form), site.nonce)
            return
        shown = secrets.token_hex(8)
        if text:
            site_results[shown] = phone, saved, text
        while len(site_results) > 50:
            site_results.popitem(last=False)
        self.send_response(303)
        came = re.fullmatch(r"(1|mine|sales|money|workers|approve)(?:-([a-z0-9]{1,8}))?", back or "")
        where = ("/site/chat" if page == "chat" else {"1": "/site"}.get(came[1], f"/site/{came[1]}") + (f"?s={came[2]}" if came[2] else "") if came else
                 "/site" if back else f"/site/{page}" if page in {"sales", "money", "purse", "deals", "stock", "memo"} else f"/site/order/{order}" if order else "/site")
        self.send_header("Location", f"{where}{'&' if '?' in where else '?'}m={shown}" + ("#end" if page == "chat" else ""))
        self.send_header("Content-Length", "0")
        self.end_headers()
        with message_lock:
            refresh_orders_page()

    def site_upload(self, phone, form):
        """Give a signed-in browser an address at Google that takes this one file."""
        status, text = 503, ""
        try:
            if design_link is not None and open_site(phone, "", "") is not None:
                text = designs.start(design_link, form.get("name", ""), form.get("size", ""), form.get("kind", ""), "https://" + self.headers.get("Host", ""))
                status = 200
        except ValueError as error:
            status, text = 422, str(error)
        except (designs.DesignsUnavailable, LedgerUnavailable):
            pass
        body = text.encode()
        self.send_response(status)
        for name, value in (("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def daily(self):
        """Public on purpose: it can only send the fixed recipients their report, once a day."""
        account_id = os.environ.get("PRINT_WHATSAPP_ACCOUNT_ID")
        api_key = os.environ.get("MESSENGER_AGENT_API_KEY")
        done = False
        if account_id and api_key and os.environ.get("PRINT_LEDGER_SHEET_ID"):
            try:
                with message_lock:
                    done = send_daily_report(api_key, account_id)
            except (LedgerUnavailable, URLError, OSError) as error:
                self.log_error("Daily report failed (%s)", type(error).__name__)
        if not done:
            self.send_error(503)
            return
        self.send_response(204)
        self.end_headers()

    def do_POST(self):
        if self.path == "/daily":
            self.daily()
            return
        if self.path.startswith("/site/"):
            self.site_post()
            return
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
            or sender is None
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
        if sender not in ALLOWED_SENDERS:
            self.answer_designer(message, event_key, sender, api_key, account_id)
        else:
            with message_lock:
                self.answer(message, event_key, sender, api_key, account_id)
        # After the answer went out, so the page never delays it.
        with message_lock:
            refresh_orders_page()

    def answer_designer(self, message, event_key, sender, api_key, account_id):
        try:
            with message_lock:
                reply = designer_answer(message, event_key, sender)
                if reply is not None:
                    reply = "\n".join([reply, *send_notices(event_key, api_key, account_id)])
                sent = reply is None or send_reply(
                    api_key, account_id, message["conversationId"], message["id"], reply)
        except (LedgerUnavailable, URLError, OSError) as error:
            self.log_error("Designer reply failed (%s)", type(error).__name__)
            sent = False
        if not sent:
            self.send_error(503)
            return
        self.send_response(204 if reply is None else 200)
        self.end_headers()

    def answer(self, message, event_key, sender, api_key, account_id):
        message_id = message["id"]
        balances = None
        try:
            reply = (site_link(sender) if message.get("type") == "text" and isinstance(message.get("text"), str)
                     and normalize_name(message["text"]) in SITE_REQUESTS else None)
            reply = (reply or own_design(message, event_key, sender) or quick_reply(message, event_key, sender)
                     or assistant_reply(message, event_key, sender))
            if reply is None:
                reply, balances = ledger_reply(message, event_key, sender)
        except LedgerUnavailable:
            self.log_error("Print ledger unavailable")
            self.send_error(503)
            return
        if reply is None:
            reply = debt_answer(message, balances)
        try:
            reply = keep_waiting(message, event_key, sender, reply)
        except LedgerUnavailable:
            self.log_error("Print ledger unavailable")
            self.send_error(503)
            return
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
            lines = send_notices(event_key, api_key, account_id)
            reply = "\n".join([reply, *lines])
            sent = send_reply(
                api_key, account_id, message["conversationId"], message_id, reply
            )
        except LedgerUnavailable:
            self.log_error("Print ledger unavailable")
            sent = False
        except (URLError, OSError) as error:
            self.log_error("Reply failed (upstream status %s)", getattr(error, "code", "unavailable"))
            sent = False
        if not sent:
            self.send_error(503)
            return

        self.send_response(200)
        self.end_headers()


class OwnMessage:
    """Stands in for the webhook request, so Handler.answer serves the shop's own chat too."""

    def __init__(self):
        self.status = None

    def send_response(self, status):
        self.status = status

    send_error = send_response

    def end_headers(self):
        pass

    def log_error(self, text, *values):
        print(text % values, flush=True)


def read_own_chat(api_key, account_id):
    """The newest messages of the shop's chat with itself, newest first."""
    request = Request(f"{API_BASE}/accounts/{quote(account_id, safe='')}/conversations/{quote(OWN_CHAT, safe='')}/messages?limit=20",
                      headers={"Authorization": f"Bearer {api_key}"})
    with build_opener(NoRedirect).open(request, timeout=8) as response:
        return json.loads(response.read(1048576)).get("messages", [])


def answer_own_chat(messages, seen, api_key, account_id):
    """Answer what the shop's number wrote to itself. seen: message id -> tries so far, kept between the readings."""
    oldest = datetime.now(ZoneInfo("UTC")) - timedelta(minutes=OWN_MINUTES)
    waiting = []
    for place, message in enumerate(messages):
        text = message.get("text")
        if isinstance(text, str) and text.startswith(OWN_MARK.strip()):
            if not seen:  # just started: what is before the last answer was answered already
                seen.update((old["id"], OWN_TRIES) for old in messages[place:] if isinstance(old.get("id"), str))
                break
            continue
        if (message.get("fromMe") is True and message.get("type") == "text" and isinstance(text, str) and text.strip()
                and isinstance(message.get("id"), str) and seen.get(message["id"], 0) < OWN_TRIES
                and datetime.fromisoformat(message["at"].replace("Z", "+00:00")) >= oldest):
            waiting.append(message)
    seen.setdefault("", 0)
    for message in reversed(waiting):
        event_key = hashlib.sha256(json.dumps([account_id, OWN_CHAT, message["id"]]).encode()).hexdigest()
        request = OwnMessage()
        with message_lock:
            Handler.answer(request, {**message, "conversationId": OWN_CHAT}, event_key, OWN_PHONE, api_key, account_id)
            refresh_orders_page()
        # Nobody delivers these again, so a failed answer is tried again at the next readings.
        seen[message["id"]] = OWN_TRIES if request.status in {200, 204} else seen.get(message["id"], 0) + 1


def watch_own_chat(api_key, account_id):
    seen, pause, told = {}, OWN_SECONDS, None
    while True:
        time.sleep(pause)
        if datetime.now(ZoneInfo("Asia/Jerusalem")).hour not in AWAKE_HOURS:
            continue
        try:
            answer_own_chat(read_own_chat(api_key, account_id), seen, api_key, account_id)
            pause, problem = OWN_SECONDS, "on"
        except Exception as error:  # this thread must go on
            pause, problem = 120, f"failed ({getattr(error, 'code', type(error).__name__)})"
        if problem != told:
            print(f"Own chat {problem}", flush=True)
            told = problem


def stay_awake(url):
    """Visit our own address during working hours, so the site opens at once. True if it was visited."""
    if datetime.now(ZoneInfo("Asia/Jerusalem")).hour not in AWAKE_HOURS:
        return False
    try:
        with urlopen(url, timeout=60) as response:
            response.read(1024)
    except (OSError, ValueError) as error:
        print(f"Stay-awake visit failed ({type(error).__name__})", flush=True)
    return True


def keep_awake(url):
    while True:
        time.sleep(AWAKE_SECONDS)
        stay_awake(url)


if __name__ == "__main__":
    spreadsheet_id = os.environ.get("PRINT_LEDGER_SHEET_ID")
    if spreadsheet_id:
        try:
            records = sheet_ledger(spreadsheet_id).read()
            print(f"Print ledger ready ({len(records)} structured records)", flush=True)
        except LedgerUnavailable:
            print("Print ledger unavailable at startup", flush=True)
    refresh_orders_page()
    print(f"Claude conversation {'on' if os.environ.get('ANTHROPIC_API_KEY') else 'off'}", flush=True)
    if os.environ.get("RENDER_EXTERNAL_URL"):
        Thread(target=keep_awake, args=(os.environ["RENDER_EXTERNAL_URL"],), daemon=True).start()
        if os.environ.get("MESSENGER_AGENT_API_KEY") and os.environ.get("PRINT_WHATSAPP_ACCOUNT_ID"):
            Thread(target=watch_reminders, args=(os.environ["MESSENGER_AGENT_API_KEY"], os.environ["PRINT_WHATSAPP_ACCOUNT_ID"]),
                   daemon=True).start()
            Thread(target=watch_own_chat, args=(os.environ["MESSENGER_AGENT_API_KEY"], os.environ["PRINT_WHATSAPP_ACCOUNT_ID"]),
                   daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "10000"))), Handler).serve_forever()
