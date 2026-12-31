"""Durable structured print-shop records backed by the existing Google Sheet."""

import os
import re
from dataclasses import astuple, dataclass, replace
from datetime import date

TAB = "'حركات المطبعة'"
MENU_TAB = "'منيو المطبعة'"
WORKERS_TAB = "'العمال والرواتب'"
BANK_TAB = "'الأرصدة البنكية'"
INVENTORY_TAB = "'مخزون المطبعة'"
CHATS_TITLE = "محادثات واتساب"
CHATS_TAB = f"'{CHATS_TITLE}'"
ORDERS_TITLE = "الطلبات الجارية"
ORDERS_SHEET_ID = 20261227
CHATS_HEADER = ["معرف الرسالة", "الوقت", "المرسل", "الرسالة", "الرد"]
OPERATIONS = {
    "زبون جديد": "customer",
    "دين جديد": "debt",
    "مقبوض": "receipt",
    "دفعة مستلمة": "receipt",
    "شيك مستلم": "check",
    "شغل جديد": "order",
    "طلب جديد": "order",
    "تسجيل سعر": "price",
    "موعد دفع": "promise",
    "رقم": "phone",
    "تصليح": "repair",
    "بدون سعر": "free",
    "بيع سريع": "sale",
    "مصروف": "cash_out",
    "الي الصندوق الرئيسي": "cash_main",
}
QUICK = "زبون سريع"  # the name on a quick sale when none is given
LATER = "لم يدفع بعد"  # the payment method of a quick sale that waits for its money
CASH = "الصندوق الصغير"  # the cash in the shop: quick sales paid in cash, less office expenses
TO_MAIN = "إلى الصندوق الرئيسي"
SHOP = "المطبعة"  # the name on orders for the shop's own work
WHY_FROZEN = "سبب التجميد: "  # how the note with the reason starts, after the order's number
REPAIR = "تصليح: "  # how the work of a repair starts
DELIVERED, CANCELLED = "تم التسليم", "ملغي"
JOB_STATUSES = ("جديد", "تصميم", "تنفيذ", "طباعة", "تحضير", "جاهز", "تركيب", DELIVERED, CANCELLED)
# An "order" is a numbered card, stored as detail "number | work"; its price is charged to the
# customer. The older "job" kind has no number and never changed a balance.
ORDER_DETAIL = re.compile(r"(\d+) \| (.+)", re.DOTALL)
# The payment method may follow: "طلب رقم 5 | نقدا".
ORDER_RECEIPT = re.compile(r"طلب رقم (\d+)(?: \| .+)?", re.DOTALL)
AMOUNT = re.compile(r"([0-9٠-٩۰-۹]+|[0-9٠-٩۰-۹]{1,3}(?:[,٬.][0-9٠-٩۰-۹]{3})+)(?:\s*(?:₪|شيكل|شكل))?")
PAYMENT = re.compile(r"(.+?)\s+(?:دفع|دافع|دافِع)\s+(.+)")
# Plain wording such as "سجل <name> زبون جديد باقي حساب عليه 22.400" or "زبون جديد <name>".
NEW_CUSTOMER = re.compile(
    r"(?:السلام عليكم\s+)?(?:(?P<verb>سجل|سجلي|ضيف|أضف|اضف)\s+)?"
    r"(?:زبون جديد\s+(?:(?:اسمه|اسمها|الاسم)\s+)?(?P<after>.{2,120}?)|(?P<before>.{2,120}?)\s+زبون جديد)"
    r"(?:(?:\s+(?:باقي|الباقي|حساب|حسابه|دين|مبلغ|رصيد|رصيده|عليه|عليها))+\s+"
    r"(?P<amount>[0-9٠-٩۰-۹][0-9٠-٩۰-۹,٬.]*(?:\s*(?:₪|شيكل|شكل))?))?(?:\s+سجل جديد)?"
)


# Only customers registered from this day on get automatic messages.
CUSTOMER_MESSAGES_FROM = "2026-12-27"
# All the money of the shop ends with the owner or the management. What anyone else takes since this day waits until one of them confirms having it.
COLLECTOR_PHONE = "+972508885806"
COLLECTORS = (COLLECTOR_PHONE, "+972542777732")
CONFIRM_FROM = "2026-12-31"

DESIGNS_TITLE = "ربط التصاميم"


class LedgerUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Entry:
    key: str
    day: str
    kind: str
    name: str
    amount: int
    detail: str = ""
    due: str = ""
    source: str = ""


def parse_amount(value):
    match = AMOUNT.fullmatch(value.strip())
    if not match:
        raise ValueError("اكتب المبلغ بالأرقام بالشيكل.")
    amount = int(match[1].replace(",", "").replace("٬", "").replace(".", ""))
    if not 0 < amount <= 100_000_000:
        raise ValueError("أدخل مبلغًا موجبًا بالشيكل.")
    return amount


def parse_new_customer(text):
    """Parse free-form "new customer" messages into (kind, name, amount)."""
    text = " ".join(text.split())
    if "زبون جديد" not in text or "|" in text or text.endswith(("؟", "?")):
        return None
    match = NEW_CUSTOMER.fullmatch(text.rstrip("."))
    if match:
        name = match["after"] or match["before"]
        clear_name = not re.search(r"\d|\b(?:عليه|عليها|دفع)\b", name)
        if clear_name and match["amount"]:
            return "debt", name, parse_amount(match["amount"])
        if clear_name and (match["after"] or match["verb"]):
            return "customer", name, 0
    raise ValueError("لم أحفظ الزبون. اكتب مثلًا: زبون جديد أحمد محمد عليه 500")

def parse_phone(value):
    """Return an Israeli mobile number as +9725XXXXXXXX, or None."""
    digits = re.sub(r"[\s\-+()\u200e\u202a\u202c]", "", value)
    match = re.fullmatch(r"(?:972|0)?(5[0-9]{8})", digits)
    return "+972" + match[1] if match else None


def parse_due(value):
    """Accept 2026-12-30 or 30/12/2026 (also with dots)."""
    match = re.fullmatch(r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})", value)
    try:
        return (date(int(match[3]), int(match[2]), int(match[1])) if match
                else date.fromisoformat(value)).isoformat()
    except ValueError as error:
        raise ValueError("اكتب التاريخ هكذا: 30/12/2026") from error


def order_number(job):
    match = ORDER_DETAIL.fullmatch(job.detail) if job.kind == "order" else None
    return int(match[1]) if match else None


def order_work(job):
    match = ORDER_DETAIL.fullmatch(job.detail) if job.kind == "order" else None
    return match[2] if match else job.detail


def same_order(detail, job):
    """Whether a row's detail is about this order, also when the order was edited since: its number never changes."""
    match = ORDER_DETAIL.fullmatch(detail)
    return detail == job.detail or bool(match) and int(match[1]) == order_number(job)


def edited_parts(entry):
    """An edited order is stored under the customer it had before, as "number | customer now | work now"."""
    number, name, work = entry.detail.split(" | ", 2)
    return int(number), name, work


def reminder_parts(entry):
    """A reminder is stored as "number | HH:MM | phone | text"; its day is the due date."""
    number, at, phone, text = entry.detail.split(" | ", 3)
    return int(number), at, phone, text


def design_parts(entry):
    """(key of the order or quick sale, id of the file in Google Drive, its name)"""
    return tuple(entry.detail.split(" | ", 2))


def deal_parts(entry):
    """A possible deal is stored as "number | phone or nothing | work"; its amount is 0 while no price was named."""
    number, phone, work = entry.detail.split(" | ", 2)
    return int(number), phone, work


def deal_entry(key, day, name, phone, work, amount, due, source, view, old=None):
    """A new possible deal with the next free number, or with old the corrected values of one."""
    name, work = (" ".join(text.replace("|", "/").split()) for text in (name, work))
    if not 2 <= len(name) <= 120:
        raise ValueError("اكتب اسم صاحب العرض.")
    if not 2 <= len(work) <= 450:
        raise ValueError("اكتب تفاصيل العرض، حتى 450 حرفًا.")
    if phone and not parse_phone(phone):
        raise ValueError("اكتب رقم الهاتف هكذا: 0501234567")
    due = parse_due(due) if due else ""
    if due and due < day and due != (old.due if old else ""):
        raise ValueError("اختر تاريخ اليوم أو تاريخًا بعده.")
    number = deal_parts(old)[0] if old else view["last_deal"] + 1
    entry = Entry(key, day, "deal_edited" if old else "deal", name, amount, f"{number} | {parse_phone(phone) or ''} | {work}", due, source)
    if old and (entry.name, entry.amount, entry.detail, entry.due) == (old.name, old.amount, old.detail, old.due):
        raise ValueError("لم يتغير شيء في معلومات الصفقة.")
    return entry


def changes_text(changes):
    return "، ".join(f"{label}: {new or 'بدون'}" + (f" (كان: {old})" if old else "") for label, old, new in changes)


def free(job):
    """An order without a price: a repair, or the shop's own work. It never changes a balance."""
    return job.kind == "order" and not job.amount


def free_text(job):
    return "تصليح بدون دفع" if order_work(job).startswith(REPAIR) else "بدون دفع"


def first_stage(job):
    """Every new order goes to the designer first, except a repair."""
    return "تنفيذ" if free(job) and order_work(job).startswith(REPAIR) else "تصميم"


def order_label(job):
    number = order_number(job)
    return f"طلب {number}: {order_work(job)}" if number else job.detail


def task_parts(entry):
    """A task is work without an order: a repair, or the shop's own work. Its detail is "number | text"."""
    number, _, text = entry.detail.partition(" | ")
    return int(number), text


def former_customers(entries, normalize):
    """Normalized names of customers from before automatic customer messages; they get none."""
    former = {normalize(entry.name) for entry in entries if entry.day < CUSTOMER_MESSAGES_FROM and entry.kind in {
        "opening", "customer", "debt", "receipt", "historical_receipt", "check", "job", "order"}}
    seen = set()
    for entry in entries:
        if entry.kind == "edited" and normalize(entry.name) in former and normalize(edited_parts(entry)[1]) not in seen:
            former.add(normalize(edited_parts(entry)[1]))  # the same customer, whose name was corrected
        seen.add(normalize(entry.name))
    return former


def order_entries(key, day, name, amount, work, deposit, due, source, view, phone=""):
    """The rows that open one order card, with the next free number."""
    if deposit > amount:
        raise ValueError("العربون أكبر من سعر الطلب.")
    number = max((order_number(job) or 0 for job in view["jobs"]), default=0) + 1
    entries = [Entry(key, day, "order", name, amount, f"{number} | {work}", due, source)]
    if deposit:
        entries.append(Entry(key + "+deposit", day, "receipt", name, deposit, f"طلب رقم {number}", "", source))
    if phone:
        entries.append(Entry(key + "+phone", day, "phone", name, 0, phone, "", source))
    return entries


def sale_entry(key, day, work, amount, method, name, source, due=""):
    """Work done and paid on the spot, or with LATER still waiting for its money. It opens no order and changes no balance."""
    work, name = (" ".join(text.replace("|", "/").split()) for text in (work, name))
    if not 2 <= len(work) <= 300:
        raise ValueError("اكتب ماذا بِيع باختصار.")
    if name and not 2 <= len(name) <= 120:
        raise ValueError("اكتب اسم الزبون الكامل، أو اتركه فارغًا.")
    if method == LATER:
        if not name:
            raise ValueError("اكتب اسم الزبون الذي لم يدفع بعد.")
        return Entry(key, day, "sale_due", name, amount, work, due, source)
    return Entry(key, day, "sale", name or QUICK, amount, f"{work} | {'تحويل' if 'تحويل' in method else 'كاش'}", "", source)


def quick_entry(key, day, sale, person, source):
    """The work of a quick sale is with this person now, or finished when no person is given."""
    return Entry(key, day, "sale_moved" if person else "sale_done", sale.name, 0,
                 " | ".join(filter(None, (sale.key, person, sale.detail))), "", source)


def sale_date_entry(key, day, sale, due, source):
    """The customer of a waiting quick sale will pay on this day."""
    return Entry(key, day, "sale_date", sale.name, 0, f"{sale.key} | {sale.detail}", due, source)


def sale_edit_entry(key, day, sale, name, work, amount, due, source):
    """Corrects a quick sale that still waits for its money: every value as it is now."""
    fixed = sale_entry(key, day, work, amount, LATER, name, source, parse_due(due) if due else "")
    if due and due != sale.due and due < day:
        raise ValueError("اختر موعد الدفع: اليوم أو بعده، أو اتركه فارغًا.")
    if (fixed.name, fixed.detail, fixed.amount, fixed.due) == (sale.name, sale.detail, sale.amount, sale.due):
        raise ValueError("لم يتغير شيء في معلومات البيع.")
    return replace(fixed, kind="sale_edited", detail=f"{sale.key} | {fixed.detail}")


def sale_paid_entry(key, day, sale, amount, method, source):
    """The money of a waiting quick sale arrived: from now on it is a sale of this day. Less than the price is a discount."""
    if amount > sale.amount:
        raise ValueError(f"السعر المسجّل {sale.amount:,} ₪ فقط. اكتب المبلغ الذي استلمته، بدون زيادة على السعر.")
    less = f" (السعر {sale.amount:,} ₪، خصم {sale.amount - amount:,} ₪)" if amount < sale.amount else ""
    return Entry(key, day, "sale_paid", sale.name, amount, f"{sale.key} | {sale.detail}{less} | {'تحويل' if 'تحويل' in method else 'كاش'}", "", source)


def received_entry(key, day, paid, source, have=True):
    """The collector has the money of a payment that someone else took, or says that it did not arrive yet."""
    return Entry(key, day, "received" if have else "not_received", paid.name, paid.amount, f"{paid.key} | {paid.detail}", "", source)


WAGE, STOCK_BUY, OTHER_COST = "قبضة عامل", "شراء للمخزون", "مصروف للمطبعة"


def in_hand(detail):
    """Whether a customer's payment is money in the hand; a transfer goes to the bank."""
    return "تحويل" not in detail and "بيت" not in detail.split(" | ")


def purse_total(view, phone):
    return sum(amount for _, amount in view["purses"].get(phone, {}).values())


def purse_entry(key, day, what, about, amount, source, view):
    """Money that a collector paid out of what they hold: a worker's wage, a purchase for the stock, or something else."""
    about, held = " ".join(about.replace("|", "/").split())[:300], purse_total(view, source)
    if source not in COLLECTORS:
        raise ValueError("هذا الخصم لمن يستلم الدفعات فقط.")
    if what not in {WAGE, STOCK_BUY, OTHER_COST} or len(about) < 2:
        raise ValueError("اكتب لمن القبضة." if what == WAGE else "اكتب على ماذا صُرف المبلغ.")
    if amount > held:
        raise ValueError(f"المسجّل معك {held:,} ₪ فقط. لم يُخصم شيء. إذا كان معك أكثر فصحّح المبلغ أولًا في صفحة «المال معي».")
    return Entry(key, day, "purse_out", about if what == WAGE else what, amount, f"{what} | {about}", "", source)


def not_taken_entry(key, day, paid, source, view):
    """The collector never got this payment: it leaves their money, and the customer owes it again."""
    if paid is None or paid.kind not in {"receipt", "sale", "sale_paid"}:
        raise ValueError("هذا المبلغ ليس في القائمة الآن.")
    held = purse_total(view, source)
    if paid.amount > held:
        raise ValueError(f"المتبقي معك {held:,} ₪ فقط، لأن جزءًا من المال خُصم. ألغِ الخصم أولًا، ثم احذف هذا المبلغ.")
    if paid.kind != "receipt":
        return void_entry(key, day, replace(paid, kind="sale"), source)
    name = next((job.name for job in view["jobs"] if job.key in view["covers"].get(paid.key, (0, {}))[1]), paid.name)  # the name may have been edited since
    return Entry(key, day, "receipt_void", name, paid.amount, f"{paid.key} | {paid.detail}", "", source)


def payment_text(paid):
    """What a payment was for, and how it was paid."""
    return paid.detail.partition(" | ")[2] if paid.kind == "sale_paid" else paid.detail or "دفعة على الحساب"


def collector_name(phones):
    names = [next((name for name, phone in phones.items() if phone == collector), "") for collector in COLLECTORS]
    return " أو ".join(filter(None, names)) or "مسؤول القبض"


def void_entry(key, day, sale, source):
    """Takes back a quick sale or an expense recorded by mistake; both rows stay in the ledger."""
    return Entry(key, day, "sale_void" if sale.kind in {"sale", "sale_due"} else "cash_void", sale.name, sale.amount, f"{sale.key} | {sale.detail}", "", source)


def expense_entry(key, day, reason, amount, source, view, to_main=False):
    """Money taken from the petty cash for the office, or handed over to the main cash."""
    reason = TO_MAIN if to_main else reason
    reason = " ".join(reason.replace("|", "/").split())
    if not 2 <= len(reason) <= 300:
        raise ValueError("اكتب لماذا صُرف المبلغ باختصار.")
    if amount > view["cash"]:
        raise ValueError(f"المسجّل في الصندوق {view['cash']:,} ₪ فقط. إذا كان الموجود فعلًا أكثر، يصحّح أحد المسؤولين المبلغ أولًا في صفحة الطلبات السريعة.")
    return Entry(key, day, "cash_main" if to_main else "cash_out", CASH, amount, reason, "", source)


FOR_GOOD = "2099-12-31"  # as a last day: stopped until someone brings them back


ABSENT, CAME = "لم يحضر", "حضر"  # instead of the hours


def attendance_entry(key, day, name, who, worked, start, end, source, absent=False):
    """One worker's day: with hours, without them, or not at work. The end may be missing while they are still there."""
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", worked) or parse_due(worked) > day:
        raise ValueError("اختر يومًا حتى اليوم، وليس يومًا قادمًا.")
    if absent:
        return Entry(key, day, "attended", name, 0, f"{who} | {ABSENT}", worked, source)
    if not start and not end:
        return Entry(key, day, "attended", name, 0, f"{who} | {CAME}", worked, source)
    clock = r"([01]\d|2[0-3]):[0-5]\d"
    if not re.fullmatch(clock, start) or end and not re.fullmatch(clock, end):
        raise ValueError("اكتب ساعة الدخول، مثل 08:00.")
    if end and end <= start:
        raise ValueError("ساعة الانتهاء يجب أن تكون بعد ساعة الدخول.")
    return Entry(key, day, "attended", name, 0, f"{who} | {start}" + (f" | {end}" if end else ""), worked, source)


def attended_hours(entry):
    """(start, end or "", minutes worked); nothing for a day without hours."""
    start, _, end = entry.detail.split(" | ", 1)[1].partition(" | ")
    if start in {ABSENT, CAME}:
        return "", "", 0
    minutes = [int(clock[:2]) * 60 + int(clock[3:]) for clock in (start, end) if clock]
    return start, end, minutes[1] - minutes[0] if end else 0


def away_text(until):
    return "متوقف عن العمل حتى إشعار آخر" if until >= FOR_GOOD else f"في إجازة حتى نهاية {until[8:]}/{until[5:7]}/{until[:4]}"


def on_holiday(view, phone, today):
    """(name, last day, the phone that gets the messages instead or "") while this person gets none, else None."""
    entry = view["quiet"].get(phone)
    return (entry.name, entry.due, entry.detail.partition(" | ")[2]) if entry and entry.day <= today <= entry.due else None


def sales_total(view, start):
    """The quick sales of one day, or of a month when start is "2026-12"."""
    return sum(sale.amount for sale in view["sales"] if sale.day.startswith(start))


def parse_command(text, normalize):
    """Return (kind, name, amount, detail, due, natural payment, deposit[, phone]), or None."""
    parts = [part.strip() for part in text.split("|")]
    prefix = normalize(parts[0])
    kind = OPERATIONS.get(prefix)
    if kind is None:
        payment = PAYMENT.fullmatch(text.strip().rstrip("."))
        if payment and AMOUNT.fullmatch(payment[2]):
            name = payment[1].strip()
            if not 2 <= len(name) <= 120:
                raise ValueError("اكتب اسم الزبون الكامل.")
            return ("receipt", name, parse_amount(payment[2]), "", "", True, 0)
        return None
    if kind == "sale":
        if not 3 <= len(parts) <= 5:
            raise ValueError("اكتب: بيع سريع | ماذا بِيع | المبلغ | كاش")
        method = next((part for part in parts[3:] if normalize(part) in {"كاش", "نقدا", "تحويل", "لم يدفع", LATER}), "")
        name = next((part for part in parts[3:] if part and part != method), "")
        sale = sale_entry("", "", parts[1], parse_amount(parts[2]), LATER if "يدفع" in normalize(method) else method, name, "")
        return sale.kind, sale.name, sale.amount, sale.detail, "", False, 0
    if kind == "cash_out":
        if len(parts) != 3 or not 2 <= len(parts[1]) <= 300:
            raise ValueError("اكتب: مصروف | لماذا | المبلغ")
        return kind, CASH, parse_amount(parts[2]), parts[1], "", False, 0
    if kind == "cash_main":
        if len(parts) != 2:
            raise ValueError("اكتب: إلى الصندوق الرئيسي | المبلغ")
        return kind, CASH, parse_amount(parts[1]), TO_MAIN, "", False, 0
    if len(parts) < 2 or not 2 <= len(parts[1]) <= 120:
        raise ValueError("اكتب الاسم بعد علامة |.")
    name = parts[1]
    if kind == "customer" and len(parts) == 2:
        return kind, name, 0, "", "", False, 0
    if kind in {"debt", "receipt", "check", "price"} and len(parts) == 3:
        return kind, name, parse_amount(parts[2]), "", "", False, 0
    if kind == "phone" and len(parts) == 3:
        phone = parse_phone(parts[2])
        if not phone:
            raise ValueError("اكتب رقم الهاتف هكذا: 0501234567")
        return kind, name, 0, phone, "", False, 0
    if kind == "promise" and len(parts) in {3, 4}:
        return kind, name, 0, (parts[3:] or [""])[0][:500], parse_due(parts[2]), False, 0
    if kind in {"repair", "free"} and 3 <= len(parts) <= 5 and 1 <= len(parts[2]) <= 480:
        due, phone = "", ""
        for extra in filter(None, parts[3:]):
            phone, due = (parse_phone(extra), due) if parse_phone(extra) else (phone, parse_due(extra))
        return "order", name, 0, (REPAIR if kind == "repair" else "") + parts[2], due, False, 0, phone
    if kind == "order" and 4 <= len(parts) <= 7 and 1 <= len(parts[2]) <= 500:
        amount, due, deposit, phone = parse_amount(parts[3]), "", 0, ""
        for extra in filter(None, parts[4:]):
            if extra.startswith("عربون"):
                deposit = parse_amount(extra.removeprefix("عربون"))
            elif parse_phone(extra):
                phone = parse_phone(extra)
            else:
                due = parse_due(extra)
        if deposit > amount:
            raise ValueError("العربون أكبر من سعر الطلب.")
        return kind, name, amount, parts[2], due, False, deposit, phone
    raise ValueError("البيانات ناقصة. اكتب «طريقة التسجيل» لعرض الصيغ.")


def project(entries, normalize):
    balances = {}
    results = {}
    receipts = []
    checks = []
    jobs = []
    prices = {}
    statuses = {}
    history = {}
    promises = {}  # customer key -> latest agreed payment date and reason
    phones = {}  # name key -> latest number, for customers and workers alike
    handlers = {}  # order key -> who follows the order until it is paid
    given = {}  # order key -> its stage when it was handed to that person
    reminders, last_reminder = {}, 0  # number -> reminder still to be sent; the highest number given so far
    memos = {}  # number -> (reminder, the day it was sent or nothing), until its owner crosses it out
    deal_holders = {}  # number -> the manager who follows that possible deal
    deals, last_deal = {}, 0  # number -> possible deal that waits for an answer; the highest number given so far
    designs = {}  # key of an order or a quick sale -> its design files, the newest first
    editors = {}  # key of an order or a quick sale -> the entry that edited it last
    edits = {}  # key of the entry that edited an order -> (order key, [(what, before, now)])
    updates = {}  # order key -> day of the last change
    reasons = {}  # key of the entry that froze an order -> why
    frozen = {}  # order key -> the entry that froze it; any later stage brings it back to work
    tasks = {}  # number -> open task
    sales = {}  # key -> quick sale that was not taken back
    quick = {}  # key of a quick sale recorded before its money -> [entry, who has the work now, is the work finished]
    unpaid, settled = {}, {}  # quick sales waiting for their money; key of the payment -> the sale it paid
    expenses = {}  # key -> petty cash expense that was not taken back
    returned = {}  # key -> amount handed over from the petty cash to the main cash
    attendance = {}  # (phone or name, day worked) -> entry
    quiet = {}  # phone -> who is on holiday: the last day, and the phone that gets the messages instead
    counted, moved = 0, {}  # the petty cash when it was last counted, and what went in or out since
    awaiting = {}  # key of a payment -> (the payment, the orders it paid), until the collector confirms having the money
    later = {}  # order key -> the entry with which a collector moved it from their approval to the waiting-for-payment page
    missing = {}  # key of such a payment -> the entry with which the collector said that the money did not arrive
    purses, wired = {}, []  # collector -> {key: (entry, amount in or out)} since the last count; payments that went to the bank
    covers = {}  # key of a customer's payment -> (what it took off the balance, {order key: what it took off that order})
    dues = {}  # order key -> unpaid part of its price; a customer's dues never exceed the balance

    def settle(name_key, balance):
        """Payments that name no order cover the customer's other debt first, then the oldest order."""
        own = [job for job in jobs if job.kind == "order" and normalize(job.name) == name_key]
        extra = sum(dues[job.key] for job in own) - balance
        for job in own:
            part = min(max(extra, 0), dues[job.key])
            dues[job.key] -= part
            extra -= part

    for entry in entries:
        if entry.key in results:
            continue
        key = normalize(entry.name)
        existing_name, previous = balances.get(key, (entry.name, 0))
        balance = previous
        before = dict(dues)
        touched, confirmed = None, []
        if entry.kind in {"opening", "adjustment"}:
            balance = entry.amount
        if entry.kind in {"debt", "order"}:
            balance += entry.amount
        if entry.kind == "receipt":
            balance = max(0, previous - entry.amount)
            linked = ORDER_RECEIPT.fullmatch(entry.detail)
            for job in jobs if linked else ():
                if order_number(job) == int(linked[1]) and normalize(job.name) == key:
                    dues[job.key] = max(0, dues[job.key] - entry.amount)
        if entry.kind == "receipt_void" and entry.detail.partition(" | ")[0] in covers:
            gone = entry.detail.partition(" | ")[0]
            back, parts = covers.pop(gone)
            for job in jobs:
                if job.key not in parts:
                    continue
                if statuses[job.key] == CANCELLED:  # nothing is owed for a cancelled order
                    back -= parts[job.key]
                    continue
                dues[job.key] = min(job.amount, dues[job.key] + parts[job.key])
                if statuses[job.key] == DELIVERED:
                    later[job.key] = entry
            balance += back
            receipts = [row for row in receipts if row.key != gone]
            awaiting.pop(gone, None)
            for lines in purses.values():
                lines.pop(gone, None)
        if entry.kind in {"receipt", "historical_receipt"}:
            receipts.append(entry)
        if entry.kind == "check":
            checks.append(entry)
        if entry.kind in {"job", "order"}:
            jobs.append(entry)
            statuses[entry.key] = first_stage(entry) if entry.kind == "order" else JOB_STATUSES[0]
            history[entry.key] = [(statuses[entry.key], entry.day)]
            if entry.kind == "order":
                dues[entry.key] = entry.amount
        if entry.kind == "status":
            # detail is "status | job detail"; it applies to the latest such job so far.
            status, _, detail = entry.detail.partition(" | ")
            job = next((job for job in reversed(jobs)
                        if normalize(job.name) == key and job.detail == detail), None)
            if job and statuses[job.key] != CANCELLED:
                frozen.pop(job.key, None)
                statuses[job.key] = status
                history[job.key].append((status, entry.day))
                touched = job
                if status == CANCELLED and job.kind == "order":
                    # Only the unpaid part is taken off; money already received stays recorded.
                    balance = max(0, previous - dues[job.key])
                    dues[job.key] = 0
        if entry.kind in {"handler", "reschedule"}:
            # handler detail: "stage | person | order detail"; reschedule detail: the order detail.
            stage, person, detail = (entry.detail.split(" | ", 2) if entry.kind == "handler"
                                     else ("", "", entry.detail))
            index = next((i for i, job in enumerate(jobs) if job.kind == "order" and job.detail == detail
                          and normalize(job.name) == key), None)
            if index is not None:
                job = jobs[index]
                updates[job.key] = entry.day
                if entry.kind == "reschedule":
                    jobs[index] = replace(job, due=entry.due)
                else:
                    handlers[job.key], given[job.key] = person, stage
                    if stage != statuses[job.key]:
                        statuses[job.key] = stage
                        history[job.key].append((stage, entry.day))
        if entry.kind == "edited":
            number, name, work = edited_parts(entry)
            index = next((i for i, job in enumerate(jobs) if order_number(job) == number and normalize(job.name) == key
                          and statuses[job.key] != CANCELLED), None)
            if index is not None:
                old = jobs[index]
                touched = jobs[index] = replace(old, name=name, amount=entry.amount, detail=f"{number} | {work}", due=entry.due)
                editors[old.key] = entry
                edits[entry.key] = old.key, [change for change in (
                    ("الزبون", old.name, name), ("الشغل", order_work(old), work),
                    ("السعر", f"{old.amount:,} ₪", f"{entry.amount:,} ₪"), ("موعد التسليم", old.due, entry.due)) if change[1] != change[2]]
                # What was paid stays paid; the balance follows the rest of the price, to the other customer too.
                owed = dues[old.key]
                dues[old.key] = max(0, entry.amount - (old.amount - owed))
                if normalize(name) == key:
                    balance = previous - owed + dues[old.key]
                else:
                    balance = max(0, previous - owed)
                    known, other = balances.get(normalize(name), (name, 0))
                    balances[normalize(name)] = known, other + dues[old.key]
                    if key in promises and normalize(name) not in promises and not balance:
                        promises[normalize(name)] = promises[key]
        if entry.kind == "note" and entry.key.endswith("+why") and WHY_FROZEN in entry.detail:
            reasons[entry.key.removesuffix("+why")] = entry.detail.partition(WHY_FROZEN)[2]
        if entry.kind in {"frozen", "unfrozen"}:
            job = next((job for job in jobs if job.kind == "order" and job.detail == entry.detail and normalize(job.name) == key), None)
            if job:
                updates[job.key] = entry.day
                frozen.pop(job.key, None)
                if entry.kind == "frozen":
                    frozen[job.key] = entry
        if entry.kind in {"pay_later", "pay_review"}:
            job = next((job for job in jobs if job.kind == "order" and job.detail == entry.detail and normalize(job.name) == key), None)
            if job:
                updates[job.key] = entry.day
                later.pop(job.key, None)
                if entry.kind == "pay_later":
                    later[job.key] = entry
        if entry.kind == "price":
            prices[key] = entry
        if entry.kind == "task":
            tasks[task_parts(entry)[0]] = entry
        if entry.kind in {"task_done", "task_moved"}:
            tasks.pop(task_parts(entry)[0], None)
        if entry.kind == "sale":
            sales[entry.key] = entry
            if entry.detail.endswith(" | كاش"):
                moved[entry.key] = entry.amount
        if entry.kind == "sale_due":
            unpaid[entry.key], quick[entry.key] = entry, [entry, "", True]
        if entry.kind in {"sale_moved", "sale_done"} and entry.detail.partition(" | ")[0] in quick:
            work = quick[entry.detail.partition(" | ")[0]]
            work[1:] = [entry.detail.split(" | ")[1], False] if entry.kind == "sale_moved" else [work[1], True]
        if entry.kind == "sale_date" and entry.detail.partition(" | ")[0] in unpaid:
            due_key = entry.detail.partition(" | ")[0]
            unpaid[due_key] = quick[due_key][0] = replace(unpaid[due_key], due=entry.due)
        if entry.kind == "deal":
            last_deal = max(last_deal, deal_parts(entry)[0])
            deals[deal_parts(entry)[0]] = entry
        if entry.kind == "deal_edited" and deal_parts(entry)[0] in deals:
            number, old_deal = deal_parts(entry)[0], deals[deal_parts(entry)[0]]
            editors[f"deal {number}"] = entry
            edits[entry.key] = f"deal {number}", [change for change in (
                ("الاسم", old_deal.name, entry.name), ("الهاتف", *(f"0{phone[4:]}" if phone else "" for phone in (deal_parts(old_deal)[1], deal_parts(entry)[1]))),
                ("العرض", deal_parts(old_deal)[2], deal_parts(entry)[2]),
                ("السعر", *(f"{amount:,} ₪" if amount else "" for amount in (old_deal.amount, entry.amount))), ("موعد المتابعة", old_deal.due, entry.due)) if change[1] != change[2]]
            deals[number] = replace(entry, day=old_deal.day, source=old_deal.source)
        if entry.kind == "reminder":
            last_reminder = max(last_reminder, reminder_parts(entry)[0])
            reminders[reminder_parts(entry)[0]] = entry  # the same number again: a new time or text
            memos[reminder_parts(entry)[0]] = entry, ""
        if entry.kind == "reminder_sent" and reminders.pop(int(entry.detail), None):
            memos[int(entry.detail)] = memos[int(entry.detail)][0], entry.day
        if entry.kind == "reminder_off":
            reminders.pop(int(entry.detail), None)
            memos.pop(int(entry.detail), None)
        if entry.kind == "design":
            designs.setdefault(design_parts(entry)[0], []).insert(0, entry)
        if entry.kind == "deal_holder":
            number, _, person = entry.detail.partition(" | ")
            deal_holders[int(number)] = person
        if entry.kind in {"deal_approved", "deal_dropped"}:
            deals.pop(deal_parts(entry)[0], None)
        if entry.kind == "sale_edited" and entry.detail.partition(" | ")[0] in unpaid:
            due_key, _, work = entry.detail.partition(" | ")
            old, editors[due_key] = unpaid[due_key], entry
            edits[entry.key] = due_key, [change for change in (
                ("الزبون", old.name, entry.name), ("الشغل", old.detail, work), ("المبلغ", f"{old.amount:,} ₪", f"{entry.amount:,} ₪"),
                ("موعد الدفع", old.due, entry.due)) if change[1] != change[2]]
            unpaid[due_key] = quick[due_key][0] = replace(old, name=entry.name, detail=work, amount=entry.amount, due=entry.due)
        if entry.kind == "sale_paid":
            due_key, _, detail = entry.detail.partition(" | ")
            if due_key in unpaid:  # never counted twice
                settled[entry.key] = unpaid.pop(due_key)
                if entry.source not in COLLECTORS and entry.day >= CONFIRM_FROM:
                    awaiting[entry.key] = entry, []
                sales[entry.key] = replace(entry, kind="sale", detail=detail)
                if detail.endswith(" | كاش") and entry.day < CONFIRM_FROM:
                    moved[entry.key] = entry.amount  # since that day it goes to the collector who receives it
                if detail.endswith(" | كاش") and entry.day >= CONFIRM_FROM and entry.source in COLLECTORS:
                    purses.setdefault(entry.source, {})[entry.key] = entry, entry.amount
        if entry.kind == "cash_out":
            expenses[entry.key], moved[entry.key] = entry, -entry.amount
        if entry.kind == "cash_main":
            returned[entry.key], moved[entry.key] = entry, -entry.amount
        if entry.kind == "attended":
            attendance[entry.detail.partition(" | ")[0], entry.due] = entry  # the last one said about a day counts
        if entry.kind == "quiet":
            quiet[entry.detail.partition(" | ")[0]] = entry
        if entry.kind in {"sale_void", "cash_void"}:
            # Something from before the last count is already in the counted amount.
            gone = entry.detail.partition(" | ")[0]
            for held in (sales, unpaid, quick, expenses, returned, moved, awaiting):
                held.pop(gone, None)
            for lines in purses.values():
                lines.pop(gone, None)
            if gone in settled:  # only the payment was a mistake: the sale waits for its money again
                waiting = settled.pop(gone)
                unpaid[waiting.key] = waiting
        if entry.kind == "cash_count":
            counted, moved = entry.amount, {}
        if entry.kind == "promise":
            promises[key] = entry
            updates.update({job.key: entry.day for job in jobs if normalize(job.name) == key})
        if entry.kind == "phone":
            phones[key] = entry.detail
        if entry.kind in {"opening", "adjustment", "customer", "debt", "receipt", "receipt_void", "check", "job", "order"} or touched:
            balances[key] = (existing_name, balance)
            settle(key, balance)
        if entry.kind == "receipt":
            covers[entry.key] = previous - balance, {job_key: owed - dues[job_key] for job_key, owed in before.items() if dues[job_key] != owed}
        if entry.kind == "receipt" and entry.source not in COLLECTORS and entry.day >= CONFIRM_FROM:
            awaiting[entry.key] = entry, [job_key for job_key, owed in before.items() if dues[job_key] != owed]
        if entry.kind == "not_received" and entry.detail.partition(" | ")[0] in awaiting:
            missing[entry.detail.partition(" | ")[0]] = entry
        purse, got = purses.setdefault(entry.source, {}) if entry.source in COLLECTORS else {}, None
        if entry.kind == "received":
            paid, confirmed = awaiting.pop(entry.detail.partition(" | ")[0], (None, []))
            if paid and (in_hand(paid.detail) if paid.kind == "receipt" else paid.detail.endswith(" | كاش")):
                purse[paid.key] = paid, paid.amount  # under the payment's own key, so that taking the payment back takes it from here
            elif paid and paid.kind == "receipt":
                wired.append(paid)
        if entry.kind == "purse_in" and entry.detail in moved and entry.detail in sales:  # from the petty cash to the collector
            moved.pop(entry.detail)
            purse[entry.detail] = sales[entry.detail], entry.amount
        if entry.kind == "receipt" and entry.source in COLLECTORS and entry.day >= CONFIRM_FROM:
            got = entry.detail
        if got is not None and in_hand(got):
            purse[entry.key] = entry, entry.amount
        elif got is not None:
            wired.append(entry)
        if entry.kind == "purse_out":
            purse[entry.key] = entry, -entry.amount
        if entry.kind == "purse_count":
            purse.clear()
            purse[entry.key] = entry, entry.amount
        if entry.kind == "purse_void":
            purse.pop(entry.detail.partition(" | ")[0], None)
        held = {job_key for _, covered in awaiting.values() for job_key in covered}
        notes = [changes_text(edits[entry.key][1]) + "."] if entry.key in edits else []
        for job in jobs:
            if job.key in confirmed and not dues[job.key] and job.key not in held and statuses[job.key] == DELIVERED:
                updates[job.key] = entry.day
                notes.append(f"الطلب {order_number(job)} مغلق: تم التسليم والدفع بالكامل.")
            if job.kind != "order" or not (job is touched or job.key in before and before[job.key] != dues[job.key]):
                continue
            number = order_number(job)
            updates[job.key] = entry.day
            if statuses[job.key] == CANCELLED:
                paid = job.amount - before.get(job.key, 0)
                notes.append(f"الرصيد المتبقي على {existing_name}: {balance:,} ₪."
                             + (f" المقبوض سابقًا على الطلب: {paid:,} ₪." if paid else ""))
            elif dues[job.key]:
                notes.append(f"الباقي على الطلب {number}: {dues[job.key]:,} ₪.")
            elif free(job):
                notes += [f"الطلب {number} مغلق."] if statuses[job.key] == DELIVERED else []
            elif statuses[job.key] == DELIVERED and job.key in held:
                notes.append(f"الطلب {number} دُفع كاملًا، ويُغلق عندما يؤكد {collector_name(phones)} استلام المبلغ.")
            elif statuses[job.key] == DELIVERED:
                notes.append(f"الطلب {number} مغلق: تم التسليم والدفع بالكامل.")
            else:
                notes.append(f"الطلب {number} مدفوع بالكامل.")
        results[entry.key] = (existing_name, previous, balance, " ".join(notes))
    return dict(purses=purses, wired=wired, awaiting=awaiting, missing=missing, later=later, covers=covers, held={job_key for _, covered in awaiting.values() for job_key in covered}, balances=balances, receipts=receipts, checks=checks, jobs=jobs, prices=prices,
                results=results, statuses=statuses, history=history, dues=dues, promises=promises,
                phones=phones, frozen=frozen, reasons=reasons, handlers=handlers, given=given, updates=updates, edits=edits, editors=editors, designs=designs, deals=deals, last_deal=last_deal, deal_holders=deal_holders, reminders=reminders, last_reminder=last_reminder, memos=memos, tasks=tasks, sales=list(sales.values()), unpaid=list(unpaid.values()),
                quick={key: tuple(work) for key, work in quick.items() if key in unpaid or not work[2]},
                expenses=list(expenses.values()), returned=list(returned.values()), quiet=quiet, attendance=attendance, cash=counted + sum(moved.values()))


def is_open(job, view):
    """A delivered order stays open until it is paid and the collector confirmed having the money."""
    status = view["statuses"][job.key]
    return status != CANCELLED and (status != DELIVERED or view["dues"].get(job.key, 0) > 0 or job.key in view["held"])


def open_jobs(view):
    return [job for job in view["jobs"] if is_open(job, view)]


def stage_text(job, view):
    """The stage of an order, and whether it is frozen there."""
    return view["statuses"][job.key] + ("، مجمّد" if job.key in view["frozen"] else "")


def why_frozen(job, view):
    """The reason an order is frozen now, or an empty text."""
    return view["reasons"].get(view["frozen"][job.key].key, "") if job.key in view["frozen"] else ""


def job_line(job, view):
    due = view["dues"].get(job.key)
    return (f"{job.name} — {order_label(job)} — {free_text(job) if free(job) else f'{job.amount:,} ₪'} — الحالة: {stage_text(job, view)}"
            + (f" — سبب التجميد: {why_frozen(job, view)}" if why_frozen(job, view) else "")
            + (f" — التسليم {job.due}" if job.due else "")
            + (f" — الباقي {due:,} ₪" if due else "")
            + (f" — دُفع، بانتظار أن يؤكد {collector_name(view['phones'])} الاستلام" if job.key in view["held"] else "")
            + (f" — عند {view['handlers'][job.key]}" if job.key in view["handlers"] else ""))


def describe(entry, result):
    """Confirmation text for a saved entry; result is project()["results"][entry.key]."""
    name, previous, balance, note = result
    amount = entry.amount
    note = f" {note}" if note else ""
    if entry.kind == "order":
        text = (f"فُتح طلب رقم {order_number(entry)} — {name}: {order_work(entry)} — "
                + ("بدون دفع" if free(entry) else f"السعر {amount:,} ₪")
                + (f" — التسليم {entry.due}" if entry.due else ""))
        if free(entry):
            return f"{text}. المرحلة: {first_stage(entry)}. لا يتغير حساب الزبون."
        return f"{text}. المرحلة: تصميم. الرصيد على الزبون: {balance:,} ₪."
    if entry.kind == "receipt":
        text = (f"{name} — الرصيد قبل القبض: {previous:,} ₪. "
                f"المقبوض المسجّل: {amount:,} ₪. المتبقي: {balance:,} ₪.")
        if amount > previous:
            text += f" المبلغ غير المخصّص لدين: {amount - previous:,} ₪."
        return text + note
    if entry.kind == "debt":
        return f"{name} — سُجّل دين بقيمة {amount:,} ₪. الرصيد المتبقي {balance:,} ₪."
    if entry.kind == "check":
        return f"سُجّل شيك مستلم باسم {name} بقيمة {amount:,} ₪، بانتظار التحصيل."
    if entry.kind == "job":
        return f"سُجّل طلب شغل باسم {name} بسعر {amount:,} ₪."
    if entry.kind == "status":
        status, _, detail = entry.detail.partition(" | ")
        numbered = ORDER_DETAIL.fullmatch(detail)
        if numbered:
            return f"طلب رقم {numbered[1]} — {name} ({numbered[2]}) — الحالة الآن: {status}.{note}"
        return f"شغل {entry.name} ({detail}) — الحالة الآن: {status}."
    if entry.kind in {"frozen", "unfrozen"}:
        return f"طلب رقم {entry.detail.split(' | ')[0]} — {entry.name} — " + (
            "مجمّد الآن. الشغل عليه متوقف حتى يُرجَع إلى العمل، وحساب الزبون لم يتغير." if entry.kind == "frozen" else "رجع إلى العمل، في المرحلة نفسها.")
    if entry.kind == "handler":
        stage, person, detail = entry.detail.split(" | ", 2)
        return f"طلب رقم {detail.split(' | ')[0]} — {entry.name} — انتقل إلى {person} للمتابعة. الحالة: {stage}."
    if entry.kind == "reschedule":
        return f"طلب رقم {entry.detail.split(' | ')[0]} — {entry.name} — موعد التسليم الآن: {entry.due}."
    if entry.kind == "edited":
        return f"طلب رقم {edited_parts(entry)[0]} — {edited_parts(entry)[1]} — عُدّلت معلوماته.{note}"
    if entry.kind == "stock_edited":
        item, old_spec, spec, unit, category = entry.detail.split(" | ")
        return (f"المخزون — {item}" + (f" ({old_spec})" if old_spec else "") + f": صار {entry.name}" + (f" ({spec})" if spec else "")
                + f"، الوحدة: {unit}" + (f"، الفئة: {category}" if category else "") + ". الكمية لم تتغير.")
    if entry.kind == "stock":
        old, new, unit, spec = entry.detail.split(" | ", 3)
        label = entry.name + (f" ({spec})" if spec else "")
        if not old:
            return f"أُضيف إلى المخزون: {label} — {new} {unit}."
        return f"المخزون — {label}: كان {old}، والآن {new} {unit}."
    if entry.kind == "price":
        return f"سُجّل سعر {entry.name}: {amount:,} ₪."
    if entry.kind == "adjustment":
        return f"{name} — صُحّح الرصيد من {previous:,} ₪ إلى {balance:,} ₪."
    if entry.kind == "phone":
        return f"رقم {entry.name}: 0{entry.detail[4:]}"
    if entry.kind == "promise":
        return (f"{name} — موعد الدفع: {entry.due}" + (f" — السبب: {entry.detail}" if entry.detail else "")
                + f". الرصيد المتبقي {balance:,} ₪.")
    if entry.kind == "sale":
        work, _, method = entry.detail.rpartition(" | ")
        return f"بيع سريع — {work}: {amount:,} ₪ {method}" + ("." if entry.name == QUICK else f" — {entry.name}.")
    if entry.kind == "sale_due":
        return f"بيع سريع لم يُدفع بعد — {entry.detail}: {amount:,} ₪ — {entry.name}." + (f" موعد الدفع: {entry.due}." if entry.due else "")
    if entry.kind == "sale_moved":
        _, person, work = entry.detail.split(" | ")
        return f"شغل سريع — {work} — {entry.name}: الآن عند {person}."
    if entry.kind == "deal":
        return (f"صفقة محتملة رقم {deal_parts(entry)[0]} — {entry.name}: {deal_parts(entry)[2]}" + (f" — {amount:,} ₪" if amount else " — بلا سعر بعد")
                + (f" — المتابعة {entry.due}" if entry.due else "") + ". لم يُفتح طلب، ولم يتغير حساب أحد.")
    if entry.kind == "deal_edited":
        return f"صفقة محتملة رقم {deal_parts(entry)[0]} — {entry.name}: عُدّلت.{note}"
    if entry.kind == "reminder":
        number, at, _, text = reminder_parts(entry)
        return f"مذكرة رقم {number} عند {entry.name}: {text}. تصل رسالة واتساب {entry.due} الساعة {at}."
    if entry.kind in {"reminder_sent", "reminder_off"}:
        return f"مذكرة رقم {entry.detail} عند {entry.name}: " + ("أُرسل تذكيرها." if entry.kind == "reminder_sent" else "شُطبت من القائمة.")
    if entry.kind == "deal_holder":
        return "صفقة محتملة رقم {} — {}: المسؤول عنها الآن {}.".format(entry.detail.partition(" | ")[0], entry.name, entry.detail.partition(" | ")[2])
    if entry.kind == "deal_approved":
        return f"تمت الموافقة على الصفقة رقم {deal_parts(entry)[0]} — {entry.name}، وصارت طلبًا."
    if entry.kind == "deal_dropped":
        return f"صفقة محتملة رقم {deal_parts(entry)[0]} — {entry.name}: لم تتم، وخرجت من القائمة."
    if entry.kind == "sale_edited":
        return f"بيع سريع — {entry.name}: عُدّلت معلوماته.{note}"
    if entry.kind == "sale_date":
        return f"بيع سريع لم يُدفع بعد — {entry.detail.partition(' | ')[2]} — {entry.name}: موعد الدفع {entry.due}."
    if entry.kind == "sale_done":
        return f"خلص الشغل السريع — {entry.detail.partition(' | ')[2]} — {entry.name}."
    if entry.kind == "sale_paid":
        _, work, method = entry.detail.split(" | ")
        return f"استُلم ثمن بيع سريع — {work}: {amount:,} ₪ {method} — {entry.name}."
    if entry.kind == "received":
        return f"تأكّد استلام {amount:,} ₪ — {entry.name}.{note}"
    if entry.kind in {"pay_later", "pay_review"}:
        return f"طلب {entry.detail.partition(' | ')[0]} — {entry.name}: " + ("انتقل إلى «بانتظار الدفع». الباقي على الزبون لم يتغير." if entry.kind == "pay_later" else "رجع إلى «انتهت، بانتظار الموافقة».")
    if entry.kind == "not_received":
        return f"لم يصل بعد إلى مسؤول القبض: {amount:,} ₪ — {entry.name}. لم يُغلق شيء."
    if entry.kind == "purse_out":
        what, _, about = entry.detail.partition(" | ")
        return f"خُصم من المال الذي مع مسؤول القبض — {what}، {about}: {amount:,} ₪."
    if entry.kind == "purse_in":
        return f"انتقل من الصندوق الصغير إلى المال الذي مع مسؤول القبض — {entry.name}: {amount:,} ₪."
    if entry.kind == "receipt_void":
        return f"حُذفت دفعة لم تُستلم — {name}: {amount:,} ₪. رجع المبلغ على الزبون، والرصيد الآن {balance:,} ₪." + note
    if entry.kind == "purse_count":
        return f"صُحّح المبلغ الذي مع مسؤول القبض: {amount:,} ₪."
    if entry.kind == "purse_void":
        return f"أُلغي خصم سُجّل بالخطأ — {entry.detail.partition(' | ')[2].replace(' | ', '، ')}: {amount:,} ₪."
    if entry.kind == "sale_void":
        return f"أُلغي بيع سريع سُجّل بالخطأ — {entry.detail.split(' | ')[1]}: {amount:,} ₪."
    if entry.kind == "cash_out":
        return f"صُرف من {CASH} — {entry.detail}: {amount:,} ₪."
    if entry.kind == "cash_main":
        return f"نُقل من {CASH} إلى الصندوق الرئيسي: {amount:,} ₪."
    if entry.kind == "hired":
        return f"أُضيف عامل جديد: {entry.name}" + (f" — {entry.detail}." if entry.detail else ".")
    if entry.kind == "attended":
        worked = f"{entry.due[8:]}/{entry.due[5:7]}/{entry.due[:4]}"
        if entry.detail.endswith(ABSENT):
            return f"{entry.name} — {worked}: {ABSENT}."
        start, end, _ = attended_hours(entry)
        if not start:
            return f"{entry.name} — {worked}: {CAME}."
        return f"{entry.name} — حضور {worked}: من {start}" + (f" إلى {end}." if end else ".")
    if entry.kind == "quiet":
        return f"{entry.name} {away_text(entry.due)}. لا تُرسل إليه رسائل." if entry.due >= entry.day else f"{entry.name} رجع إلى العمل، وعادت الرسائل إليه."
    if entry.kind == "cash_void":
        return f"أُلغي من حساب الصندوق سطر سُجّل بالخطأ — {entry.detail.partition(' | ')[2]}: {amount:,} ₪."
    if entry.kind == "cash_count":
        return f"صُحّح المبلغ في {CASH}: {amount:,} ₪."
    if entry.kind == "task_moved":
        return f"شغل {task_parts(entry)[0]} صار بطاقة طلب: {task_parts(entry)[1]}"
    if entry.kind in {"task", "task_done"}:
        number, text = task_parts(entry)
        return (f"شغل {number} خلص: {text}" if entry.kind == "task_done" else
                f"أُضيف إلى قائمة الشغل — شغل {number}: {text}" + (f" — موعده {entry.due}" if entry.due else ""))
    if entry.kind == "design":
        return f"أُضيف ملف تصميم — {entry.name}: {design_parts(entry)[2]}"
    if entry.kind == "note":
        return f"حُفظت ملاحظة: {entry.name} — {entry.detail}"
    return f"سُجّل الزبون {name}."


def orders_page_requests(widths):
    """The one-time request that adds the open-orders tab, right to left, with a fixed header."""
    def block(first, last, style, fields, columns=(0, len(widths))):
        return {"repeatCell": {
            "range": {"sheetId": ORDERS_SHEET_ID, "startRowIndex": first, "endRowIndex": last,
                      "startColumnIndex": columns[0], "endColumnIndex": columns[1]},
            "cell": {"userEnteredFormat": style}, "fields": f"userEnteredFormat({fields})"}}

    dark, light = {"red": 0.11, "green": 0.27, "blue": 0.53}, {"red": 1, "green": 1, "blue": 1}
    return [
        {"addSheet": {"properties": {
            "sheetId": ORDERS_SHEET_ID, "title": ORDERS_TITLE, "index": 0, "rightToLeft": True,
            "gridProperties": {"rowCount": 300, "columnCount": len(widths), "frozenRowCount": 2}}}},
        block(0, 1, {"textFormat": {"bold": True, "fontSize": 14}}, "textFormat"),
        block(1, 2, {"backgroundColor": dark, "textFormat": {"bold": True, "foregroundColor": light}},
              "backgroundColor,textFormat"),
        block(2, 300, {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"}, "wrapStrategy,verticalAlignment"),
        block(2, 300, {"numberFormat": {"type": "NUMBER", "pattern": "#,##0"}}, "numberFormat", (7, 9)),
    ] + [{"updateDimensionProperties": {
        "range": {"sheetId": ORDERS_SHEET_ID, "dimension": "COLUMNS", "startIndex": index, "endIndex": index + 1},
        "properties": {"pixelSize": width}, "fields": "pixelSize"}} for index, width in enumerate(widths)]


class SheetLedger:
    def __init__(self, spreadsheet_id):
        self.spreadsheet_id = spreadsheet_id
        self.service = None
        self.sheets = None
        self.cells = None
        self.page_ready = False

    def values(self):
        if self.service is None:
            import google_auth_httplib2
            import httplib2
            from google.oauth2 import service_account
            from googleapiclient.discovery import build

            credentials = service_account.Credentials.from_service_account_file(
                os.environ.get("PRINT_LEDGER_CREDENTIALS_FILE", "/etc/secrets/google-credentials.json"),
                scopes=["https://www.googleapis.com/auth/spreadsheets"],
            )
            http = google_auth_httplib2.AuthorizedHttp(credentials, http=httplib2.Http(timeout=8))
            self.service = build("sheets", "v4", http=http, cache_discovery=False)
        if self.cells is None:
            # Built once: every new resource object costs several megabytes in the Google library.
            self.sheets = self.service.spreadsheets()
            self.cells = self.sheets.values()
        return self.cells

    def read(self):
        try:
            response = self.values().get(
                spreadsheetId=self.spreadsheet_id,
                range=f"{TAB}!A2:H",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute()
            entries = []
            for row in response.get("values", []):
                if not row:
                    continue
                fields = row + [""] * (8 - len(row))
                key, day, kind, name, amount, detail, due, source = fields
                if not all(isinstance(field, str) for field in (key, day, kind, name, detail, due, source)):
                    raise ValueError("Invalid ledger row")
                if not key or not name or type(amount) is not int or amount < 0:
                    raise ValueError("Invalid ledger row")
                entries.append(Entry(key, day, kind, name, amount, detail, due, source))
            if not any(entry.kind == "opening" for entry in entries):
                raise ValueError("Opening balances unavailable")
            return entries
        except Exception as error:
            raise LedgerUnavailable from error

    def append(self, *entries):
        """Write the rows in one request, so an order and its deposit are saved together."""
        try:
            self.values().append(
                spreadsheetId=self.spreadsheet_id,
                range=f"{TAB}!A:H",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [list(astuple(entry)) for entry in entries]},
            ).execute()
        except Exception as error:
            raise LedgerUnavailable from error

    def menu(self):
        try:
            return self.values().get(
                spreadsheetId=self.spreadsheet_id,
                range=f"{MENU_TAB}!A2:F",
                valueRenderOption="UNFORMATTED_VALUE",
            ).execute().get("values", [])
        except Exception as error:
            raise LedgerUnavailable from error

    def workers(self):
        """Return (name, role) pairs; salary columns are deliberately not fetched."""
        try:
            rows = self.values().get(
                spreadsheetId=self.spreadsheet_id,
                range=f"{WORKERS_TAB}!A2:B",
            ).execute().get("values", [])
            cells = [[str(cell).strip() for cell in row] + ["", ""] for row in rows]
            return [(name, role) for name, role, *_ in cells if name]
        except Exception as error:
            raise LedgerUnavailable from error

    def append_worker(self, name, role):
        try:
            self.values().append(
                spreadsheetId=self.spreadsheet_id,
                range=f"{WORKERS_TAB}!A:B",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [[name, role]]},
            ).execute()
        except Exception as error:
            raise LedgerUnavailable from error

    def rows(self, cells):
        try:
            return self.values().get(
                spreadsheetId=self.spreadsheet_id, range=cells,
            ).execute().get("values", [])
        except Exception as error:
            raise LedgerUnavailable from error

    def inventory(self):
        return self.rows(f"{INVENTORY_TAB}!A1:H")

    def set_stock(self, row, quantity, day):
        try:
            self.values().batchUpdate(spreadsheetId=self.spreadsheet_id, body={
                "valueInputOption": "RAW",
                "data": [{"range": f"{INVENTORY_TAB}!D{row}", "values": [[quantity]]},
                         {"range": f"{INVENTORY_TAB}!G{row}", "values": [[day]]}]}).execute()
        except Exception as error:
            raise LedgerUnavailable from error

    def edit_stock(self, row, item, category, spec, unit, day):
        """Correct how an item is written; its quantity stays."""
        try:
            self.values().batchUpdate(spreadsheetId=self.spreadsheet_id, body={
                "valueInputOption": "RAW",
                "data": [{"range": f"{INVENTORY_TAB}!A{row}:C{row}", "values": [[item, category, spec]]},
                         {"range": f"{INVENTORY_TAB}!E{row}", "values": [[unit]]},
                         {"range": f"{INVENTORY_TAB}!G{row}", "values": [[day]]}]}).execute()
        except Exception as error:
            raise LedgerUnavailable from error

    def append_stock(self, item, category, spec, quantity, unit, day):
        try:
            self.values().append(
                spreadsheetId=self.spreadsheet_id,
                range=f"{INVENTORY_TAB}!A:H",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [[item, category, spec, quantity, unit, "", day, ""]]},
            ).execute()
        except Exception as error:
            raise LedgerUnavailable from error

    def payroll(self):
        """Return the full workers tab, salaries included, with its header row."""
        return self.rows(f"{WORKERS_TAB}!A1:Z")

    def bank(self):
        return self.rows(f"{BANK_TAB}!A1:Z")

    def chats(self):
        """Return [key, time, sender, question, reply] rows, creating the tab on first use."""
        try:
            self.values()
            sheets = self.sheets
            tabs = sheets.get(spreadsheetId=self.spreadsheet_id,
                              fields="sheets.properties.title").execute().get("sheets", [])
            if CHATS_TITLE not in {tab["properties"]["title"] for tab in tabs}:
                sheets.batchUpdate(spreadsheetId=self.spreadsheet_id, body={
                    "requests": [{"addSheet": {"properties": {"title": CHATS_TITLE}}}]}).execute()
                self.append_chat(CHATS_HEADER)
                return []
            rows = self.values().get(
                spreadsheetId=self.spreadsheet_id, range=f"{CHATS_TAB}!A2:E",
            ).execute().get("values", [])
            return [row for row in rows if len(row) == 5]
        except Exception as error:
            raise LedgerUnavailable from error

    def design_link(self):
        """(address, secret) that the script in the shop's Google account wrote down, or None while it is not connected."""
        try:
            rows = self.values().get(spreadsheetId=self.spreadsheet_id, range=f"'{DESIGNS_TITLE}'!A1:A2").execute().get("values", [])
            return tuple(str(row[0]).strip() for row in rows) if len(rows) == 2 and all(rows) else None
        except Exception as error:
            if getattr(getattr(error, "resp", None), "status", None) == 400:  # no such tab
                return None
            raise LedgerUnavailable from error

    def append_chat(self, row):
        try:
            self.values().append(
                spreadsheetId=self.spreadsheet_id,
                range=f"{CHATS_TAB}!A:E",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [list(row)]},
            ).execute()
        except Exception as error:
            raise LedgerUnavailable from error

    def write_orders_page(self, rows, widths):
        """Replace the open-orders tab, creating it on first use. It is only a view; nothing reads it back."""
        try:
            self.values()
            if not self.page_ready:
                tabs = self.sheets.get(spreadsheetId=self.spreadsheet_id,
                                       fields="sheets.properties.title").execute().get("sheets", [])
                if ORDERS_TITLE not in {tab["properties"]["title"] for tab in tabs}:
                    self.sheets.batchUpdate(spreadsheetId=self.spreadsheet_id, body={
                        "requests": orders_page_requests(widths)}).execute()
                self.page_ready = True
            blank = [[""] * len(widths)] * max(0, 200 - len(rows))  # wipes orders that were closed
            self.values().update(
                spreadsheetId=self.spreadsheet_id, range=f"'{ORDERS_TITLE}'!A1",
                valueInputOption="RAW", body={"values": rows + blank},
            ).execute()
        except Exception as error:
            self.page_ready = False
            raise LedgerUnavailable from error

    def append_product(self, name, unit, amount):
        try:
            self.values().append(
                spreadsheetId=self.spreadsheet_id,
                range=f"{MENU_TAB}!A:F",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [[name, unit, amount, "", "", "غير شامل التركيب"]]},
            ).execute()
        except Exception as error:
            raise LedgerUnavailable from error
