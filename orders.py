"""Order cards: fixed WhatsApp wording for stages, payment, delivery note and summary."""

import re
from datetime import date, timedelta

from ledger import (COLLECTOR_PHONE, COLLECTORS, collector_name, payment_text, received_entry, order_entries, deal_parts, CANCELLED, DELIVERED, JOB_STATUSES, ORDER_RECEIPT, REPAIR, SHOP, Entry, describe, first_stage, free, free_text, is_open, job_line, order_label, edited_parts, parse_phone,
                    order_number, order_work, parse_amount, parse_due, project, stage_text, task_parts, why_frozen, WHY_FROZEN)

# The people who run the shop; anyone else is a customer or a worker.
ALLOWED_SENDERS = {"+972508885806", "+972542777732", "+972509968991", "+972586838391"}  # the last one is also the designer
PRODUCTION_PHONE = "+972509968991"  # runs the workers
STATUS_WORDS = {status: status for status in JOB_STATUSES} | {
    "قيد العمل": "تنفيذ", "للتصميم": "تصميم", "التصميم": "تصميم", "للتنفيذ": "تنفيذ", "التنفيذ": "تنفيذ",
    "للطباعة": "طباعة", "الطباعة": "طباعة", "للتحضير": "تحضير", "التحضير": "تحضير", "للتركيب": "تركيب", "التركيب": "تركيب",
    "تسلم": DELIVERED, "تم التركيب": DELIVERED, "ركبناه": DELIVERED, "تركب": DELIVERED, "انلغي": CANCELLED, "الغاء": CANCELLED,
    "מוכן": "جاهز", "מוכנה": "جاهز", "הותקן": DELIVERED, "הותקנה": DELIVERED, "נמסר": DELIVERED, "נמסרה": DELIVERED,
}
STATUS_PATTERN = "|".join(sorted(STATUS_WORDS, key=len, reverse=True))
N = r"(?:طلب|הזמנה)\s+(?:(?:رقم|מספר)\s+)?(\d+)"
CARD = re.compile(r"(?:بطاقة|طلب|حالة طلب)\s+(?:رقم\s+)?(\d+)")
NOTE = re.compile(r"(?:سند تسليم|سند|ارسالية)\s+(?:رقم\s+)?(\d+)")
STATUS = re.compile(rf"{N}\s+({STATUS_PATTERN})")
METHODS = {"كاش": "نقدا", "نقدا": "نقدا", "نقدي": "نقدا", "במזומן": "نقدا", "מזומן": "نقدا", "cash": "نقدا",
           "تحويل": "تحويل بنكي", "بتحويل": "تحويل بنكي", "بالتحويل": "تحويل بنكي", "تحويل بنكي": "تحويل بنكي", "حوالة": "تحويل بنكي",
           "בהעברה": "تحويل بنكي", "העברה": "تحويل بنكي", "בהעברה בנקאית": "تحويل بنكي", "העברה בנקאית": "تحويل بنكي",
           "בביט": "بيت", "ביט": "بيت", "אצלי": "المبلغ مع المستلم", "הכסף אצלי": "المبلغ مع المستلم",
           "معي": "المبلغ مع المستلم", "عندي": "المبلغ مع المستلم", "المبلغ معي": "المبلغ مع المستلم"}
METHOD = "|".join(sorted(METHODS, key=len, reverse=True))
BY = rf"(?:,?\s+(?P<method>{METHOD}))?\.?"
CUSTOMER = r"(?:الزبون|زبون|הלקוח|הלקוחה|לקוח)"
ALL = r"(?:كامل|الباقي|كل الباقي|الكل|كل المبلغ|المبلغ كامل|הכל|כל התשלום|את הכל|את כל התשלום|כל הסכום|את כל הסכום)"
PAYS = r"(?:دفع|دفعت|שילם|שילמה)"
SUM = r"(?P<sum>[\d,.٬]*\d)(?:\s*(?:₪|شيكل|شكل|שקל|שקלים|ש[\"״']?ח))?"
PAID = re.compile(rf"{N}\s+(?:مدفوع|(?:{CUSTOMER}\s+)?{PAYS}\s+{ALL}|שולם|שולמה){BY}")
# "The customer paid 50 in cash", said by whoever has the order; the number is needed only with several orders.
# "I charged the customer 50 in cash" is money received only when it says how; without that it may be a debt.
CHARGED = re.compile(rf"(?:{N}\s+)?(?:חייבתי|גביתי|קיבלתי|قبضت|استلمت)\s+(?:את\s+ה|מה|من\s+ال)?(?:לקוח|הלקוח|زبون)\s+"
                     rf"{SUM},?\s+(?P<method>{METHOD})\.?(?:\s+(?:على\s+|על\s+)?{N})?")
OWN_PAYMENT = re.compile(rf"{CUSTOMER}\s+{PAYS}\s+(?:{ALL}|{SUM}){BY}(?:\s+(?:على\s+|על\s+)?{N})?")
# Closing says both things at once: the work is with the customer and all the money was received.
CLOSE = re.compile(rf"{N}\s+(?:مغلق|اغلاق|سكر|سكرنا|تسكر|تسكير|סגור|סגורה|נסגר|נסגרה|לסגור|סגירה){BY}")
# "I have the money of order 5": the collector confirms what someone else took; otherwise the whole rest was paid.
GOT = r"(?:استلمت|تم استلام|تاكيد استلام|اكدت استلام|وصلني|وصل)\s+(?:الدفع|الدفعة|المبلغ|المصاري|الفلوس)"
RECEIVED = re.compile(rf"{N}\s+(?:{GOT}|تم الدفع){BY}|{GOT}\s+(?:(?:من|عن|على|علي|ل)\s+)?{N}")
DELIVERY_DATE = re.compile(rf"{N}\s+(?:تسليم|موعد التسليم|موعد تسليم|מסירה)\s+(\S+)")
# "طلب 5 تجميد | السبب", or the reason said right after it.
FREEZE = re.compile(rf"(?:{N}\s+(?:تجميد|مجمد|جمد|جمده|توقيف مؤقت)|(?:تجميد|جمد)\s+{N})(?:(?:\s*\|\s*|\s+(?=لان|بسبب|الزبون\s))(?P<why>.{{2,300}}))?")
UNFREEZE = re.compile(rf"{N}\s+(?:رجوع للعمل|ارجاع للعمل|رجع للعمل|فك التجميد|الغاء التجميد)|(?:فك تجميد|الغاء تجميد)\s+{N}")
FOLLOW = r"(?:המשך טיפול|استمرار متابعة|استمرار المتابعة|متابعة مع|متابعة عند)"
TRANSFERS = (
    re.compile(rf"{N}\s+(?:{FOLLOW}|متابعة|تحويل|حول|حوله|להעביר|העבר|טיפול|לטיפול)\s+(?P<who>[^\d|]{{2,40}})"),
    re.compile(rf"(?:تحويل|حول|להעביר|העבר)\s+(?:את\s+ה)?{N}\s+(?P<who>[^\d|]{{2,40}})"),
    re.compile(rf"{FOLLOW}\s+(?P<who>[^\d|]{{2,40}}?)(?:\s+{N})?"),
)
PAYMENT = re.compile(rf"{N}\s+(?:{CUSTOMER}\s+)?(?:{PAYS}|قبضنا|استلمنا)\s+(?:{SUM}{BY}|.+)")
PAY_DATE = re.compile(rf"{N}\s+موعد(?: الدفع| دفع)?\s+(\S+)")
FIXED = (CARD, NOTE, STATUS, FREEZE, UNFREEZE, PAID, RECEIVED, CLOSE, DELIVERY_DATE, PAY_DATE, *TRANSFERS, PAYMENT, OWN_PAYMENT, CHARGED)
DESIGNER_ORDER = (PAID, RECEIVED, CLOSE, DELIVERY_DATE, PAY_DATE, *TRANSFERS, PAYMENT, OWN_PAYMENT, CHARGED)
LISTS = {
    "خطة التحصيل": "collect", "التحصيل": "collect", "قائمة التحصيل": "collect", "مواعيد الدفع": "collect",
    "ملخص": "summary", "ملخص الشغل": "summary", "ملخص اليوم": "summary", "وضع الشغل": "summary",
    "طلبات متاخرة": "late", "الطلبات المتاخرة": "late", "الشغل المتاخر": "late",
    "طلبات اليوم": "today", "تسليم اليوم": "today", "طلبات غدا": "tomorrow", "تسليم غدا": "tomorrow",
    "طلبات بكرا": "tomorrow", "تسليم بكرا": "tomorrow",
    "طلبات غير مدفوعة": "unpaid", "الطلبات غير المدفوعة": "unpaid",
    "طلبات الطباعة": "طباعة", "طلبات التحضير": "تحضير", "طلبات التركيب": "تركيب",
    "طلبات مجمدة": "frozen", "الطلبات المجمدة": "frozen",
    "طلبات التصميم": "تصميم", "طلبات التنفيذ": "تنفيذ", "طلبات جاهزة": "جاهز", "الطلبات الجاهزة": "جاهز",
}


HEBREW = str.maketrans("בדהזחטכךלמםנןסעפףצץקרשתג", "بدهزحطككلممننسعففصصقرشتج")


def skeleton(name):
    """Consonants only, so that a Hebrew or Arabic spelling of the same name compares equal."""
    return "".join(char for char in name.translate(HEBREW) if "\u0621" <= char <= "\u064a" and char not in "ءاويىةئؤ")


def designer_names(workers, normalize):
    return [name for name, role in workers if normalize(role) == "مصمم"]


def staff_phones(view, designers, normalize):
    """Name -> number for the people an order can be given to: the managers, the designer, and any worker whose number
    is registered. Numbers are only registered for these and for customers. A second name on a number is a nickname."""
    names = {normalize(name) for name in designers}
    return {key: phone for key, phone in view["phones"].items() if key in names or key not in view["balances"]}


def find_staff(person, staff):
    spellings = {person, person.removeprefix("الي "), person.removeprefix("אל ")}
    spellings |= {name[1:] for name in spellings if name[0] in "لל"}
    wanted = {skeleton(name) for name in spellings}
    phones = {phone for name, phone in staff.items() if skeleton(name) in wanted}
    if not phones:  # the first name alone, when only one person has it
        words = [set(map(skeleton, name.split())) for name in spellings]
        phones = {phone for name, phone in staff.items() if any(
            part and "" not in part and part <= set(map(skeleton, name.split())) for part in words)}
    # A nickname leads to the name registered first for that number.
    return next(name for name, phone in staff.items() if phone in phones) if len(phones) == 1 else None


def can_approve(phone, holder=None):
    """Who turns a possible deal into an order: the managers, except the one who runs the workers unless it was handed to them."""
    return phone in ALLOWED_SENDERS and (phone != PRODUCTION_PHONE or phone == holder)


def deal_holder(number, view, designers, normalize):
    """The phone of the manager who follows this possible deal, if it was handed to anyone."""
    return staff_phones(view, designers, normalize).get(normalize(view["deal_holders"].get(number, "")))


def hand_deal(deal, person, phone, view, key, day, sender, normalize):
    """The row that makes one of the managers responsible for a possible deal."""
    number = deal_parts(deal)[0]
    if phone not in ALLOWED_SENDERS:
        raise ValueError("الصفقة المحتملة تُحوَّل إلى أحد المسؤولين فقط.")
    if normalize(view["deal_holders"].get(number, "")) == normalize(person):
        raise ValueError(f"الصفقة عند {person} الآن.")
    return Entry(key, day, "deal_holder", deal.name, 0, f"{number} | {person}", "", sender)


def approve_entries(deal, view, price, deposit, due, key, day, sender, normalize, match, holder=None):
    """The rows that open the order of an approved deal and close the deal, written together."""
    if not can_approve(sender, holder):
        raise ValueError("الموافقة على صفقة محتملة عند سالم وإدارة المطبعة والمصمم، أو عند المسؤول عنها.")
    if price < 1:
        raise ValueError("اكتب السعر المتفق عليه، حتى يُفتح الطلب.")
    _, phone, work = deal_parts(deal)
    wanted = normalize(deal.name)
    if wanted == normalize(SHOP):
        raise ValueError("شغل المطبعة نفسها يُفتح من صفحة طلب جديد.")
    name = view["balances"].get(wanted, (deal.name, 0))[0]
    close = [] if wanted in view["balances"] else match(wanted, [known for known, _ in view["balances"].values()])
    if close:
        raise ValueError(f"يوجد زبون مسجّل باسم قريب: {close[0]}. عدّل اسم الزبون في الصفقة أولًا: كما هو مسجّل إذا كان هو نفسه، أو باسم يميّزه.")
    due = parse_due(due) if due else ""
    if due and due < day:
        raise ValueError("اختر من الرزنامة تاريخ اليوم أو تاريخًا بعده.")
    if view["phones"].get(wanted):
        phone = ""  # a registered customer keeps the number they have
    return [*order_entries(key, day, name, price, work, deposit, due, sender, view, phone),
            Entry(key + "+deal", day, "deal_approved", deal.name, 0, deal.detail, "", sender)]


def is_crew(phone, view, designers, normalize):
    """A worker: neither a manager nor the designer. Workers never see money."""
    return bool(phone) and phone not in ALLOWED_SENDERS and phone not in {
        view["phones"].get(normalize(name)) for name in designers}


MONEY = re.compile(r"₪|شيكل|ש[\"״']?ח|سعر|أسعار|مبلغ|عربون|دفع|الباقي")


def without_money(text):
    """The sentences of a description or a note that say nothing about money."""
    return " ".join(part for part in re.split(r"(?<=\.)\s+|\n", text) if not MONEY.search(part))


def responsible(job, view, staff, designers, normalize):
    """(phone, name) of whoever follows this order now; the production manager when nobody was named."""
    name = view["handlers"].get(job.key)
    design = {normalize(designer) for designer in designers}
    if name and view["statuses"][job.key] == DELIVERED and is_crew(staff.get(normalize(name)), view, designers, normalize):
        name = None  # the worker is done; collecting the money is the production manager's
    # Handed over for design, an order moves on when that is done; handed over later, it stays until it is paid.
    if name and (view["statuses"][job.key] == "تصميم" or normalize(name) not in design or view["given"][job.key] != "تصميم"):
        return staff.get(normalize(name)), name
    if view["statuses"][job.key] == "تصميم":
        return next(((staff.get(name), name) for name in design), (None, "المصمم"))
    return PRODUCTION_PHONE, next((name for name, phone in staff.items() if phone == PRODUCTION_PHONE), "مدير العمال")


def transfer_entry(job, person, view, staff, designers, key, day, sender, normalize):
    name = find_staff(normalize(person), staff)
    if not name:
        known = "، ".join(staff) or "لا أحد"
        raise ValueError(f"«{person}» غير مسجّل بين المسؤولين. المسجّلون: {known}. لتسجيله: رقم | الاسم | 05...")
    if not is_open(job, view):
        raise ValueError(f"الطلب {order_number(job)} مغلق أو ملغي. لم يتغير شيء.")
    if job.key in view["frozen"]:
        raise ValueError(f"الطلب {order_number(job)} مجمّد. أرجعوه إلى العمل أولًا، ثم حوّلوه.")
    stage = view["statuses"][job.key]
    if stage == "تصميم" and name not in {normalize(designer) for designer in designers}:
        stage = "تنفيذ"
    if responsible(job, view, staff, designers, normalize)[0] == staff[name] and stage == view["statuses"][job.key]:
        raise ValueError(f"الطلب {order_number(job)} موجود عند {name} الآن.")
    return Entry(key, day, "handler", job.name, 0, f"{stage} | {name} | {job.detail}", "", sender)


def freeze_entries(job, view, freeze, key, day, sender, why=""):
    """The rows that stop the work on an order until further notice, with the reason, or bring it back to the same stage."""
    number = order_number(job)
    if not is_open(job, view) or view["statuses"][job.key] == DELIVERED:
        raise ValueError(f"الطلب {number} مسلّم أو مغلق أو ملغي. لم يتغير شيء.")
    if freeze == (job.key in view["frozen"]):
        raise ValueError(f"الطلب {number} مجمّد من قبل." if freeze else f"الطلب {number} ليس مجمّدًا. لم يتغير شيء.")
    why = " ".join(why.split())[:300]
    return [Entry(key, day, "frozen" if freeze else "unfrozen", job.name, 0, job.detail, "", sender)] + (
        [Entry(key + "+why", day, "note", job.name, 0, f"طلب رقم {number}: {WHY_FROZEN}{why}", "", sender)] if freeze and why else [])


def edit_entries(job, view, name, phone, work, amount, due, key, day, sender, normalize, match):
    """The rows that correct an order's customer, phone, work, price and date. Texts are the full new values;
    an empty phone means no change. match finds registered names that are close to a new one."""
    number, before = order_number(job), normalize(job.name)
    if view["statuses"][job.key] == CANCELLED:
        raise ValueError(f"الطلب {number} ملغي. لم يتغير شيء.")
    name, work = (" ".join(text.replace("|", "/").split()) for text in (name, work))
    repair = REPAIR if free(job) and order_work(job).startswith(REPAIR) else ""
    if work == " ".join(order_work(job).removeprefix(repair).replace("|", "/").split()):
        work = order_work(job).removeprefix(repair)  # kept as it was written
    if not 2 <= len(name) <= 120:
        raise ValueError("اكتب اسم الزبون الكامل.")
    if not 1 <= len(work) <= 500:
        raise ValueError("اكتب تفاصيل الشغل، حتى 500 حرف.")
    after = normalize(name)
    if after != before:
        if normalize(SHOP) in {before, after}:
            raise ValueError("شغل المطبعة نفسها لا يُنقل إلى زبون، ولا العكس. افتحوا طلبًا جديدًا.")
        if after in view["balances"]:
            name = view["balances"][after][0]
        else:
            close = match(after, [known for other, (known, _) in view["balances"].items() if other != before])
            if close:
                raise ValueError(f"يوجد اسم قريب مسجّل: {close[0]}. إذا كان هو المقصود فاكتبه كما هو مسجّل، وإلا فاكتب اسمًا يميّز بينهما.")
    if free(job):
        amount = 0
    else:
        paid = job.amount - view["dues"][job.key]
        if amount < 1:
            raise ValueError("اكتب السعر بالأرقام بالشيكل.")
        if amount < paid:
            raise ValueError(f"دفع الزبون {paid:,} ₪ على هذا الطلب، فلا يمكن أن يكون السعر أقل من ذلك. لم يتغير شيء.")
    due = parse_due(due) if due else ""
    if due and due != job.due and due < day:
        raise ValueError("اختر من الرزنامة تاريخ اليوم أو تاريخًا بعده.")
    rows, known = [], view["phones"].get(after)
    if (name, repair + work, amount, due) != (job.name, order_work(job), job.amount, job.due):
        rows.append(Entry(key, day, "edited", job.name, amount, f"{number} | {name} | {repair}{work}", due, sender))
    if phone:
        parsed = parse_phone(phone)
        if not parsed:
            raise ValueError("اكتب رقم الهاتف هكذا: 0501234567")
        # Moving the order to a customer with a number of their own leaves that number alone.
        if parsed != known and not (after != before and known and parsed == view["phones"].get(before)):
            rows.append(Entry(key + "+phone" if rows else key, day, "phone", name, 0, parsed, "", sender))
    if not rows:
        raise ValueError("لم يتغير شيء في معلومات الطلب.")
    return rows


def daily_tasks(view, designers, today, normalize):
    """Phone -> the morning message about the orders that person has now, the designer included."""
    staff, groups = staff_phones(view, designers, normalize), {}
    for job in view["jobs"]:
        if job.kind == "order" and is_open(job, view) and job.key not in view["frozen"]:
            phone, _ = responsible(job, view, staff, designers, normalize)
            if phone:
                groups.setdefault(phone, []).append(job)
    messages, quick = {}, {}
    taken = [paid for paid, _ in view["awaiting"].values()]
    for sale, person, done in view["quick"].values():
        phone = None if done else staff.get(normalize(person))
        if phone:
            work = without_money(sale.detail) if is_crew(phone, view, designers, normalize) else sale.detail
            quick.setdefault(phone, []).append(f"• {work} — {sale.name}")
    for phone, lines in quick.items():
        quick[phone] = f"شغل سريع عندك ({len(lines)}):\n" + "\n".join(lines[:20]) + "\nعند الانتهاء: من الموقع."
        messages[phone] = "صباح الخير. " + quick[phone]
    for phone, jobs in groups.items():
        lines, crew = [], is_crew(phone, view, designers, normalize)
        for job in jobs[:20]:
            due, promise = view["dues"].get(job.key, 0), view["promises"].get(normalize(job.name))
            working, design = pending(job, view), view["statuses"][job.key] == "تصميم"
            label = f"طلب {order_number(job)}: {without_money(order_work(job))}" if crew else order_label(job)
            lines.append(f"• {label} — {job.name}\nالحالة: {view['statuses'][job.key]}"
                         + (f"\nموعد التسليم: {job.due or 'غير محدد'}" + (" (فات الموعد)" if job.due and job.due < today else "")
                            if working else "")
                         + ("" if design or crew else "\nدُفع، بانتظار تأكيد الاستلام" if not due and job.key in view["held"] else f"\nالباقي: {due:,} ₪ — موعد الدفع: {promise.due if promise else 'غير محدد'}"
                            + (" (فات الموعد)" if promise and promise.due < today else "") if due else f"\n{free_text(job)}" if free(job) else "\nمدفوع بالكامل"))
        later = [job for job in jobs if view["statuses"][job.key] != "تصميم"]
        number = order_number((later or jobs)[0])
        help_text = (f"أين وصل: طلب {number} طباعة، أو تحضير، أو تركيب، أو تم التركيب\n"
                     f"متى ينتهي: طلب {number} تسليم 30/12/2026\nمتى يدفع الزبون: طلب {number} موعد 30/12/2026\n"
                     f"دفع الزبون: طلب {number} دفع 200 كاش\nدفع كل المبلغ وانتهى: طلب {number} مغلق" if later else
                     f"انتهى التصميم: طلب {number} جاهز\nمتى ينتهي: طلب {number} تسليم 30/12/2026")
        if crew:
            help_text = f"أين وصل: طلب {number} تحضير، أو تركيب\nانتهى الشغل: طلب {number} خلص\nمتى ينتهي: طلب {number} تسليم 30/12/2026"
        messages[phone] = "\n\n".join((
            f"صباح الخير. الطلبات التي عندك للمتابعة ({len(jobs)}):", *lines,
            *([f"و{len(jobs) - 20} غيرها"] if len(jobs) > 20 else []),
            f"حدّث كل طلب اليوم: ماذا أنجزت، ومتى ينتهي؟ أمثلة على الطلب {number}:\n{help_text}\n"
            f"تحويله إلى شخص آخر: طلب {number} متابعة ثم الاسم\nأو من الموقع: اكتب «الموقع» ليصلك الرابط",
            *([quick[phone]] if phone in quick else [])))[:4000]
    if taken:
        text = (f"دفعات أخذها غيرك وتنتظر تأكيدك ({len(taken)}):\n" + "\n".join(f"• {paid.name}: {paid.amount:,} ₪ — {payment_text(paid)[:80]}" for paid in taken[:10])
                + "\nعند استلامها: من الموقع، صفحة «بانتظار الدفع»، زر «استلمت الدفع».")
        for phone in COLLECTORS:
            messages[phone] = (messages[phone][:4000 - len(text) - 2] + "\n\n" if phone in messages else "صباح الخير. ") + text
    held = {}
    for number, deal in view["deals"].items():
        phone = staff.get(normalize(view["deal_holders"].get(number, "")))
        if phone in ALLOWED_SENDERS:
            late = " (اليوم)" if deal.due == today else " (فات الموعد)" if deal.due and deal.due < today else ""
            held.setdefault(phone, []).append(f"• {deal.name}: {deal_parts(deal)[2]}" + (f" — المتابعة {deal.due}{late}" if deal.due else ""))
    for phone, lines in held.items():
        text = f"صفقات محتملة عندك للمتابعة ({len(lines)}):\n" + "\n".join(lines[:10]) + "\nالموافقة عليها أو إخراجها: من الموقع، صفحة «صفقات محتملة»."
        messages[phone] = (messages[phone][:4000 - len(text) - 2] + "\n\n" if phone in messages else "صباح الخير. ") + text
    return messages


def find_order(view, number):
    return next((job for job in view["jobs"] if order_number(job) == int(number)), None)


def pending(job, view):
    """The work itself is to be done now: neither delivered, cancelled nor frozen."""
    return is_open(job, view) and view["statuses"][job.key] != DELIVERED and job.key not in view["frozen"]


def card(job, view):
    status = view["statuses"][job.key]
    lines = [f"طلب رقم {order_number(job)} — {job.name}", f"الشغل: {order_work(job)}",
             free_text(job) if free(job) else f"السعر: {job.amount:,} ₪"]
    if status != CANCELLED and not free(job):
        lines.append(f"الباقي على الطلب: {view['dues'][job.key]:,} ₪")
    if job.due:
        lines.append(f"موعد التسليم: {job.due}")
    lines.append(f"الحالة: {stage_text(job, view)}" + (f"، السبب: {why_frozen(job, view)}" if why_frozen(job, view) else "") + ("" if is_open(job, view) or status == CANCELLED else " — مغلق" if free(job) else " — مغلق ومدفوع"))
    if job.key in view["handlers"] and is_open(job, view):
        lines.append(f"عند: {view['handlers'][job.key]}")
    lines.append("المراحل: " + " ← ".join(f"{stage} {day}" for stage, day in view["history"][job.key]))
    return "\n".join(lines)


def delivery_note(job, view, today):
    delivered = [day for stage, day in view["history"][job.key] if stage == DELIVERED]
    return "\n".join((
        "مطبعة السلام", f"سند تسليم — طلب رقم {order_number(job)}",
        f"التاريخ: {delivered[-1] if delivered else today}", f"الزبون: {job.name}",
        f"الشغل: {order_work(job)}", "استلمتُ الشغل المذكور أعلاه.",
        "اسم المستلم: ____________", "التوقيع: ____________"))


def order_list(kind, view, today):
    jobs = [job for job in view["jobs"] if is_open(job, view)]
    working = [job for job in jobs if pending(job, view)]
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()
    delivered = [job for job in jobs if view["statuses"][job.key] == DELIVERED]
    unpaid = [job for job in delivered if view["dues"].get(job.key)]
    groups = {
        "late": ("متأخر عن الموعد", [job for job in working if job.due and job.due < today]),
        "today": ("تسليم اليوم", [job for job in working if job.due == today]),
        "tomorrow": ("تسليم غدًا", [job for job in working if job.due == tomorrow]),
        "unpaid": ("تم التسليم ولم يُدفع كاملًا", unpaid),
    }
    groups["taken"] = ("دُفع، بانتظار تأكيد الاستلام", [job for job in delivered if job not in unpaid])
    groups["frozen"] = ("الطلبات المجمّدة", [job for job in jobs if job.key in view["frozen"]])
    for stage in dict.fromkeys(view["statuses"][job.key] for job in working):
        groups[stage] = (f"مرحلة: {stage}", [job for job in working if view["statuses"][job.key] == stage])
    if kind != "summary":
        title, chosen = groups.get(kind, (f"مرحلة: {kind}", []))
        return f"{title}:\n" + ("\n".join(job_line(job, view) for job in chosen[-30:]) or "لا يوجد")
    parts = [f"ملخص الشغل {today}\nقيد العمل: {len(working)} — بانتظار الدفع بعد التسليم: {len(unpaid)}"]
    for title, chosen in groups.values():
        if chosen:
            parts.append(f"{title} ({len(chosen)}):\n" + "\n".join(
                f"{order_label(job)} — {job.name}" + (f" — {job.due}" if job.due else "")
                + (f" — الباقي {view['dues'][job.key]:,} ₪" if view["dues"].get(job.key) else "")
                for job in chosen[-15:]))
    return "\n\n".join(parts)


def collection_list(view, today):
    """Every unpaid balance, by agreed payment date; the largest come first when there is no date."""
    late, now, later, undated = [], [], [], []
    total = 0
    for key, (name, balance) in view["balances"].items():
        if not balance:
            continue
        total += balance
        promise = view["promises"].get(key)
        if promise is None:
            undated.append((-balance, f"{name} — {balance:,} ₪"))
            continue
        line = f"{name} — {balance:,} ₪ — {promise.due}" + (f" — {promise.detail}" if promise.detail else "")
        (late if promise.due < today else now if promise.due == today else later).append((promise.due, line))
    for sale in view["unpaid"]:
        line = f"{sale.name} — {sale.amount:,} ₪ — بيع سريع" + (f" — {sale.due}" if sale.due else "")
        (undated if not sale.due else late if sale.due < today else now if sale.due == today else later).append((sale.due or -sale.amount, line))
    parts = [f"خطة التحصيل {today}\nإجمالي ديون الزبائن: {total:,} ₪"
             + (f"\nبيع سريع لم يُدفع بعد: {sum(sale.amount for sale in view['unpaid']):,} ₪" if view["unpaid"] else "")]
    for title, rows in (("فات موعد الدفع", late), ("موعدهم اليوم", now), ("مواعيد قادمة", later),
                        ("بلا موعد دفع، الأكبر أولًا", undated)):
        if rows:
            lines = [line for _, line in sorted(rows)]
            more = f"\nو{len(lines) - 40} غيرهم" if len(lines) > 40 else ""
            parts.append(f"{title} ({len(lines)}):\n" + "\n".join(lines[:40]) + more)
    if undated:
        parts.append("لتحديد موعد: موعد دفع | الاسم | 30/12/2026 | سبب التأخير")
    return "\n\n".join(parts)


def is_order_command(text, query):
    if text.strip().endswith(("؟", "?")) and not (CARD.fullmatch(query) or query in LISTS):
        return False
    return query in LISTS or any(pattern.fullmatch(query) for pattern in FIXED)


WORK_REQUESTS = {"قائمة الشغل", "الشغل المطلوب", "كل الشغل", "كل الشغل المطلوب", "جدول العمل", "جدول الشغل", "قائمة العمل",
                 "شغل اليوم", "المهام", "قائمة المهام"}
TASK_ADD = re.compile(r"\s*(?:شغل|مهمة|مهام)\s*:\s*(\S.*)", re.DOTALL)
TASK_DATE = re.compile(r"(.+?)\s+(?:تسليم\s+|موعد\s+)?(\d{1,2}[/.]\d{1,2}[/.]\d{4})")
NUMBERS = r"(\d{1,5}(?:\s*[,،و]\s*\d{1,5})*)"
FINISHED = r"(?:خلص|خلصنا|خلصت|خلصان|انتهي|تم|جاهز)"
TASK_DONE = re.compile(rf"{FINISHED}\s+شغل\s+{NUMBERS}|شغل\s+{NUMBERS}\s+{FINISHED}")


def is_task_command(text, query):
    return query in WORK_REQUESTS or not text.strip().endswith(("؟", "?")) and bool(
        TASK_ADD.fullmatch(text) or TASK_DONE.fullmatch(query))


def new_task(key, day, text, due, sender, taken):
    """The next free number counts finished tasks too, so a number always means the same work."""
    return Entry(key, day, "task", "شغل", 0, f"{max(taken, default=0) + 1} | {text}", due, sender)


def task_numbers(entries):
    return [task_parts(entry)[0] for entry in entries if entry.kind == "task"]


def task_reply(text, query, ledger, event_key, sender, today, normalize):
    """Add work without an order to the list, one per line, or take finished work off it."""
    entries = ledger.read()
    view = project(entries, normalize)
    lines = []
    if event_key not in view["results"]:
        rows = []
        adding, done = TASK_ADD.fullmatch(text), TASK_DONE.fullmatch(query)
        if adding:
            taken = task_numbers(entries)
            known = {normalize(task_parts(task)[1]): number for number, task in view["tasks"].items()}
            for line in adding[1].splitlines()[:20]:
                line = " ".join(re.sub(r"^[\s•*-]*(?:\d{1,2}[.)]\s+)?", "", line).split())
                if not line:
                    continue
                dated = TASK_DATE.fullmatch(line)
                try:
                    line, due = (dated[1], parse_due(dated[2])) if dated else (line, "")
                except ValueError as error:
                    return str(error)
                if len(line) > 300:
                    return "النص طويل. اكتب كل شغل في سطر قصير."
                if normalize(line) in known:
                    lines.append(f"موجود في القائمة من قبل — شغل {known[normalize(line)]}: {line}")
                    continue
                rows.append(new_task(event_key + (f"+{len(rows)}" if rows else ""), today, line, due, sender, taken))
                taken.append(task_parts(rows[-1])[0])
                known[normalize(line)] = taken[-1]
        else:
            for number in dict.fromkeys(map(int, re.findall(r"\d+", done[1] or done[2]))):
                if number in view["tasks"]:
                    rows.append(Entry(event_key + (f"+{len(rows)}" if rows else ""), today, "task_done", "شغل", 0,
                                      view["tasks"][number].detail, "", sender))
                else:
                    lines.append(f"لا يوجد في القائمة شغل مفتوح برقم {number}.")
        if rows:
            ledger.append(*rows)
            entries = ledger.read()
    saved = [describe(entry, (entry.name, 0, 0, "")) for entry in entries
             if entry.key == event_key or entry.key.startswith(event_key + "+")]
    return "\n".join(saved + lines)


def work_lines(view, today, who):
    """All the work still to do: orders and tasks together, by date."""
    tomorrow = (date.fromisoformat(today) + timedelta(days=1)).isoformat()

    def when(due):
        if not due:
            return ""
        return f" — موعده {due}" + (" (متأخر)" if due < today else {today: " (اليوم)", tomorrow: " (غدًا)"}.get(due, ""))

    def short(text):
        return text if len(text) <= 90 else text[:89] + "…"

    rows = [(job.due or "9999", 0, order_number(job) or 0,
             f"• {short(order_label(job))} — {job.name} — {view['statuses'][job.key]} — عند {who(job)}{when(job.due)}")
            for job in view["jobs"] if pending(job, view)]
    rows += [(task.due or "9999", 1, number, f"• شغل {number}: {short(task_parts(task)[1])}{when(task.due)}")
             for number, task in view["tasks"].items()]
    return [line for *_, line in sorted(rows)]


DESIGN_DONE = re.compile(r"(?:(?:طلب|تصميم)\s+)?(?:رقم\s+)?(\d{1,5})?\s*(?:التصميم\s+)?(?:جاهز|خلص|خلصت|خلصته)"
                         r"(?:\s+(?:التصميم|تصميم))?(?:\s+(?:طلب\s+)?(?:رقم\s+)?(\d{1,5}))?")
DESIGNER_QUESTION = re.compile(r".*(?:رقم|هاتف|تلفون|طلب|بطاقة|زبون)\D*(\d{1,5})\D*")


def money_line(job, view, crew=False):
    return "" if crew else f"\n{free_text(job)}" if free(job) else f"\nالباقي للدفع: {view['dues'][job.key]:,} ₪"


def customer_phone(job, view, normalize):
    if normalize(job.name) == normalize(SHOP):
        return "الشغل للمطبعة نفسها"
    phone = view["phones"].get(normalize(job.name))
    return f"هاتف الزبون: 0{phone[4:]}" if phone else "هاتف الزبون: غير مسجّل، اطلبه من مدير العمال"


def designer_reply(query, view, normalize, crew=False):
    """What the designer may see about one order: the work and the contact, never money."""
    job = find_order(view, DESIGNER_QUESTION.fullmatch(query)[1])
    if job and job.key in view["frozen"]:
        return f"الطلب {order_number(job)} مجمّد الآن. لا شغل عليه حتى يرجعه المسؤولون إلى العمل."
    if job is None or not pending(job, view):
        return "لا يوجد طلب مفتوح بهذا الرقم."
    return (f"طلب رقم {order_number(job)}\nالزبون: {job.name}\n{customer_phone(job, view, normalize)}\n"
            f"الشغل: {without_money(order_work(job)) if crew else order_work(job)}\nالمرحلة: {view['statuses'][job.key]}"
            + (f"\nموعد التسليم: {job.due}" if job.due else ""))


def design_done(query, ledger, view, event_key, sender, today, normalize):
    """The designer finished: the order moves on to production. Changes nothing else."""
    if event_key not in view["results"]:
        match = DESIGN_DONE.fullmatch(query)
        number = match[1] or match[2]
        waiting = [job for job in view["jobs"] if order_number(job) and view["statuses"][job.key] == "تصميم" and job.key not in view["frozen"]]
        chosen = [job for job in waiting if not number or order_number(job) == int(number)]
        if len(chosen) != 1:
            listed = "\n".join(f"{order_label(job)} — {job.name}" for job in waiting[-20:]) or "لا يوجد"
            return f"لم أحدد الطلب. الطلبات التي عندك للتصميم:\n{listed}\nاكتب مثلًا: طلب 5 جاهز"
        ledger.append(Entry(event_key, today, "status", chosen[0].name, 0, f"تنفيذ | {chosen[0].detail}", "", sender))
    entry = next(entry for entry in ledger.read() if entry.key == event_key)
    number = entry.detail.split(" | ")[1]
    return f"شكرًا. التصميم للطلب {number} ({entry.name}) جاهز، وانتقل الطلب إلى التنفيذ."


def designer_order(query, ledger, view, event_key, sender, today, normalize):
    """The designer hands an order on, takes its money or closes it. Shows that order's money only."""
    moving = next((found for pattern in (STATUS, CLOSE, DELIVERY_DATE) if (found := pattern.fullmatch(query))), None)
    job = find_order(view, moving[1]) if moving and event_key not in view["results"] else None
    if job and job.key in view["frozen"]:
        return f"الطلب {order_number(job)} مجمّد الآن. لا شغل عليه حتى يرجعه المسؤولون إلى العمل."
    reply = order_reply(query, ledger, view, event_key, sender, today, normalize)
    entry = next((entry for entry in ledger.read() if entry.key == event_key), None)
    if entry and entry.kind == "receipt" and not CLOSE.fullmatch(query):
        number = int(ORDER_RECEIPT.fullmatch(entry.detail)[1])
        view = project(ledger.read(), normalize)
        return (f"سُجّل قبض {entry.amount:,} ₪ على الطلب {number}. "
                f"الباقي على الطلب: {view['dues'][find_order(view, number).key]:,} ₪." + closed_line(view, event_key, number))
    if entry and entry.kind == "promise":
        return f"{entry.name} — موعد الدفع: {entry.due}."
    return reply


def follow_up(entries, view, today, normalize):
    """Ask for the money, or for a payment date, once the work is with the customer."""
    lines = []
    for job in view["jobs"]:
        due = view["dues"].get(job.key)
        if not due or view["statuses"][job.key] != DELIVERED:
            continue
        number = order_number(job)
        if not any(entry.kind == "status" and entry.detail.endswith(f" | {job.detail}")
                   or entry.kind == "receipt" and normalize(entry.name) == normalize(job.name) for entry in entries):
            continue
        promise = view["promises"].get(normalize(job.name))
        if promise and promise.due >= today:
            continue
        lines.append(f"الطلب {number} يبقى مفتوحًا: الباقي {due:,} ₪. هل دفع الزبون؟\nدفع كل المبلغ: طلب {number} مدفوع\n"
                     f"دفع جزءًا: طلب {number} دفع 200\nلم يدفع، ما تاريخ الدفع؟ طلب {number} موعد 30/12/2026")
    return lines


def notices(entries, view, designers, normalize, known=None, former=frozenset()):
    """Messages that follow from just-saved entries: (entry, phone or None, text, who).
    known: normalized names that had business with the shop before these entries; anyone else is welcomed.
    former: customers from before automatic messages, who get none."""
    result = []
    staff = staff_phones(view, designers, normalize)
    for entry in entries:
        if entry.kind in {"sale_moved", "sale_done"}:
            sale, person, done = view["quick"].get(entry.detail.partition(" | ")[0], (None, "", False))
            if sale is None or done != (entry.kind == "sale_done"):
                continue
            by = next((name for name, number in staff.items() if number == entry.source), "")
            owed = sale.key in {item.key for item in view["unpaid"]}
            phone = COLLECTOR_PHONE if done else staff.get(normalize(person))
            if phone == entry.source or done and not owed:
                continue
            crew = is_crew(phone, view, designers, normalize)
            text = ("مطبعة السلام — " + ("خلص شغل سريع، بقي استلام المبلغ" if done else "شغل سريع عندك الآن") + (f"\n{'أنهاه' if done else 'من'}: {by}" if by else "")
                    + f"\nالزبون: {sale.name}\n{customer_phone(sale, view, normalize)}\nالشغل: {without_money(sale.detail) if crew else sale.detail}"
                    + ("" if crew else f"\nالمبلغ: {sale.amount:,} ₪" + ("" if owed else "، مدفوع") + (f"\nموعد الدفع: {sale.due}" if owed and sale.due else ""))
                    + ("\nعند استلام المبلغ سجّله من الموقع، في صفحة الطلبات السريعة." if done else
                       "\nعند الانتهاء، أو لتحويله إلى شخص آخر: افتح الموقع. اكتب «الموقع» ليصلك الرابط."))
            result.append((entry, phone, text, "المسؤول " + next((name for name, number in staff.items() if number == phone), person)))
        if entry.kind == "not_received":
            paid = view["awaiting"].get(entry.detail.partition(" | ")[0], (None,))[0]
            if paid is None or view["missing"].get(paid.key) is not entry:
                continue
            who = next((name for name, number in staff.items() if number == paid.source), "0" + paid.source[4:])
            result.append((entry, paid.source, f"مطبعة السلام — لم يصل هذا المبلغ بعد إلى {next((name for name, number in staff.items() if number == entry.source), 'مسؤول القبض')}\nالزبون: {paid.name}\nالمبلغ: {paid.amount:,} ₪\n"
                           f"عن: {payment_text(paid)}\nسجّلته في {paid.day}. بعد التسليم والموافقة يُغلق الطلب.", f"المسؤول {who}"))
        if entry.key in view["awaiting"]:
            by = next((name for name, number in staff.items() if number == entry.source), "")
            linked = ORDER_RECEIPT.fullmatch(entry.detail) if entry.kind == "receipt" else None
            result += [(entry, phone, f"مطبعة السلام — دفع زبون، أكّد أن المبلغ عندك\nالزبون: {entry.name}\nالمبلغ: {entry.amount:,} ₪\nعن: {payment_text(entry)}"
                           + (f"\nسجّله: {by}" if by else "") + "\nعندما يصبح المبلغ عندك: " + (f"اكتب: طلب {linked[1]} استلمت الدفع\nأو من" if linked else "من")
                           + " الموقع، صفحة «بانتظار الدفع»، زر «استلمت الدفع».",
                        f"المسؤول {next((name for name, number in staff.items() if number == phone), '0' + phone[4:])}") for phone in COLLECTORS]
        if entry.kind == "deal_holder":
            number, _, person = entry.detail.partition(" | ")
            deal, phone = view["deals"].get(int(number)), staff.get(normalize(person))
            if deal is None or view["deal_holders"].get(int(number)) != person or phone == entry.source:
                continue
            by = next((name for name, known_phone in staff.items() if known_phone == entry.source), "")
            called = deal_parts(deal)[1]
            result.append((entry, phone, "مطبعة السلام — صفقة محتملة صارت في مسؤوليتك" + (f"\nمن: {by}" if by else "")
                           + f"\nالاسم: {deal.name}" + (f"\nالهاتف: 0{called[4:]}" if called else "") + f"\nالعرض: {deal_parts(deal)[2]}"
                           + (f"\nالسعر: {deal.amount:,} ₪" if deal.amount else "\nبلا سعر بعد") + (f"\nموعد المتابعة: {deal.due}" if deal.due else "")
                           + "\nتابعها مع صاحبها. إذا تم الاتفاق فوافق عليها من الموقع، صفحة «صفقات محتملة»، فتنتقل إلى التصميم. اكتب «الموقع» ليصلك الرابط.",
                           f"المسؤول {person}"))
        if entry.kind in {"frozen", "unfrozen"}:
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == entry.detail
                        and normalize(job.name) == normalize(entry.name)), None)
            if job is None or (job.key in view["frozen"]) != (entry.kind == "frozen"):
                continue
            phone, person = responsible(job, view, staff, designers, normalize)
            if phone == entry.source:
                continue
            number, stage = order_number(job), view["statuses"][job.key]
            by = next((name for name, known_phone in staff.items() if known_phone == entry.source), "")
            hidden, why = is_crew(phone, view, designers, normalize) or stage == "تصميم", why_frozen(job, view)
            why = without_money(why) if hidden else why
            result.append((entry, phone, (
                f"مطبعة السلام — توقف العمل على طلب {number} حتى إشعار آخر" if entry.kind == "frozen" else f"مطبعة السلام — ارجع إلى العمل على طلب {number}")
                + f"\nالزبون: {job.name}\nالشغل: {without_money(order_work(job)) if hidden else order_work(job)}\nالمرحلة: {stage}"
                + (f"\nالسبب: {why}" if why else "") + (f"\nمن: {by}" if by else "")
                + ("\nعندما يرجع الطلب إلى العمل تصلك رسالة." if entry.kind == "frozen" else f"\nموعد التسليم: {job.due or 'غير محدد'}"), f"المسؤول {person}"))
        if entry.kind == "edited" and entry.key in view["edits"]:
            job = find_order(view, edited_parts(entry)[0])
            phone, person = responsible(job, view, staff, designers, normalize)
            if phone == entry.source or not is_open(job, view):
                continue
            hidden = is_crew(phone, view, designers, normalize) or view["statuses"][job.key] == "تصميم"
            changes = [change for change in view["edits"][entry.key][1] if not hidden or change[0] != "السعر" and (
                change[0] != "الشغل" or without_money(change[1]) != without_money(change[2]))]
            if not changes:
                continue
            by = next((name for name, known_phone in staff.items() if known_phone == entry.source), "")
            result.append((entry, phone, (
                f"مطبعة السلام — عُدّلت معلومات طلب {order_number(job)}\nالزبون: {job.name}\n{customer_phone(job, view, normalize)}\n"
                f"الشغل: {without_money(order_work(job)) if hidden else order_work(job)}\nموعد التسليم: {job.due or 'غير محدد'}"
                + ("" if hidden or free(job) else f"\nالسعر: {job.amount:,} ₪")
                + f"\nما تغيّر: {'، '.join(change[0] for change in changes)}" + (f"\nمن: {by}" if by else "")), f"المسؤول {person}"))
        if entry.kind == "handler":
            stage, person, detail = entry.detail.split(" | ", 2)
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == detail
                        and normalize(job.name) == normalize(entry.name)), None)
            phone = staff.get(normalize(person))
            if job and view["handlers"].get(job.key) == person and phone != entry.source:
                number, crew = order_number(job), is_crew(phone, view, designers, normalize)
                giver = next((name for name, number in staff.items() if number == entry.source), "")
                text = ("مطبعة السلام — تم تحويل طلب إليك" + (f" من {giver}" if giver else "") + f"\nطلب رقم {number}\nالزبون: {job.name}\n"
                        f"{customer_phone(job, view, normalize)}\nالشغل: {without_money(order_work(job)) if crew else order_work(job)}\nالمرحلة: {stage}"
                        + (f"\nموعد التسليم: {job.due}" if job.due else "")
                        + (f"\nعند الانتهاء من التصميم اكتب: طلب {number} جاهز" if stage == "تصميم" else
                           f"\nعند الانتهاء اكتب: طلب {number} خلص" if crew else
                           money_line(job, view) + f"\nعند الانتهاء اكتب: طلب {number} تم التسليم" if free(job) else
                           money_line(job, view) + f"\nعند انتهاء التركيب أو التسليم اكتب: طلب {number} تم التركيب"
                           f"\nيبقى الطلب عندك حتى يُدفع كل المبلغ. عندها اكتب: طلب {number} مغلق")
                        + "\nأو من الموقع: تجده بين الطلبات التي في مسؤوليتك.")
                result.append((entry, phone, text, f"المسؤول {person}"))
        if entry.kind == "order" and first_stage(entry) != "تصميم":
            phone, person = responsible(entry, view, staff, designers, normalize)
            if phone != entry.source:
                number = order_number(entry)
                result.append((entry, phone, f"مطبعة السلام — تصليح جديد بدون دفع\nطلب رقم {number}\nالزبون: {entry.name}\n"
                               f"{customer_phone(entry, view, normalize)}\nالشغل: {order_work(entry).removeprefix(REPAIR)}"
                               + (f"\nالموعد: {entry.due}" if entry.due else "") + f"\nعند الانتهاء اكتب: طلب {number} تم التسليم",
                               f"المسؤول {person}"))
        elif entry.kind == "order":
            text = (f"مطبعة السلام — طلب جديد للتصميم\nطلب رقم {order_number(entry)}\nالزبون: {entry.name}\n"
                    f"{customer_phone(entry, view, normalize)}\nالشغل: {order_work(entry)}" + (f"\nموعد التسليم: {entry.due}" if entry.due else ""))
            for name in designers:
                if view["phones"].get(normalize(name)) == entry.source:
                    continue  # opened by the designer
                result.append((entry, view["phones"].get(normalize(name)), text, f"المصمم {name}"))
            if known is not None and not free(entry) and normalize(entry.name) not in known | former:
                text = (f"مرحبًا {entry.name}،\nأهلًا وسهلًا بكم في مطبعة السلام.\n"
                        f"سجّلنا طلبكم رقم {order_number(entry)} وبدأنا العمل عليه: {order_work(entry)}.\nشكرًا لثقتكم.")
                result.append((entry, view["phones"].get(normalize(entry.name)), text, f"الزبون {entry.name}"))
        if entry.kind == "status" and entry.detail.startswith("تنفيذ | "):
            detail = entry.detail.partition(" | ")[2]
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == detail
                        and normalize(job.name) == normalize(entry.name)), None)
            phone, person = responsible(job, view, staff, designers, normalize) if job else (None, "")
            if job and view["statuses"][job.key] == "تنفيذ" and phone != entry.source:
                number, crew = order_number(job), is_crew(phone, view, designers, normalize)
                text = (f"مطبعة السلام — طلب جاهز للتنفيذ\nطلب رقم {number}\nالزبون: {job.name}\n"
                        f"{customer_phone(job, view, normalize)}\nالشغل: {without_money(order_work(job)) if crew else order_work(job)}"
                        + (f"\nموعد التسليم: {job.due}" if job.due else "")
                        + money_line(job, view, crew) + f"\nعند الانتهاء اكتب: طلب {number} جاهز")
                result.append((entry, phone, text, f"المسؤول {person}"))
        if entry.kind == "status" and entry.detail.startswith(("طباعة | ", "تحضير | ")):
            # Straight from design to a production stage: whoever takes over is told, once.
            stage, _, detail = entry.detail.partition(" | ")
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == detail
                        and normalize(job.name) == normalize(entry.name)), None)
            if job and [name for name, _ in view["history"][job.key][-2:]] == ["تصميم", stage]:
                phone, person = responsible(job, view, staff, designers, normalize)
                if phone != entry.source:
                    number, crew = order_number(job), is_crew(phone, view, designers, normalize)
                    text = (f"مطبعة السلام — انتهى التصميم، والمرحلة الآن: {stage}\nطلب رقم {number}\nالزبون: {job.name}\n"
                            f"{customer_phone(job, view, normalize)}\nالشغل: {without_money(order_work(job)) if crew else order_work(job)}"
                            + (f"\nموعد التسليم: {job.due}" if job.due else "")
                            + money_line(job, view, crew) + f"\nعندما ينتقل إلى التركيب اكتب: طلب {number} تركيب")
                    result.append((entry, phone, text, f"المسؤول {person}"))
        if (entry.kind == "status" and entry.detail.startswith(f"{DELIVERED} | ")
                and is_crew(entry.source, view, designers, normalize)):
            # A worker finished; the money is collected by the production manager.
            detail = entry.detail.partition(" | ")[2]
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == detail
                        and normalize(job.name) == normalize(entry.name)), None)
            if job and view["statuses"][job.key] == DELIVERED and view["dues"][job.key]:
                number = order_number(job)
                by = next((name for name, phone in staff.items() if phone == entry.source), "العامل")
                phone, person = responsible(job, view, staff, designers, normalize)
                result.append((entry, phone, f"مطبعة السلام — خلص الشغل، بقي قبض المبلغ\nطلب رقم {number}\nالزبون: {job.name}\n"
                               f"{customer_phone(job, view, normalize)}\nأنهاه: {by}{money_line(job, view)}\n"
                               f"دفع كل المبلغ: طلب {number} مدفوع\nدفع جزءًا: طلب {number} دفع 200 كاش\n"
                               f"لم يدفع: طلب {number} موعد 30/12/2026", f"المسؤول {person}"))
        if entry.kind == "status" and entry.detail.startswith("جاهز | "):
            detail = entry.detail.partition(" | ")[2]
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == detail
                        and normalize(job.name) == normalize(entry.name)), None)
            if job is None or view["statuses"][job.key] != "جاهز" or normalize(job.name) in former | {normalize(SHOP)}:
                continue
            due = view["dues"][job.key]
            text = (f"مرحبًا {job.name}،\nطلبكم رقم {order_number(job)} من مطبعة السلام جاهز: {order_work(job)}.\n"
                    + (f"المبلغ المتفق عليه: {job.amount:,} ₪.\n" if due else "" if free(job) else "مدفوع كاملًا.\n") + "شكرًا لكم.")
            result.append((entry, view["phones"].get(normalize(job.name)), text, f"الزبون {job.name}"))
    return result


def refusal(job, view, status=None):
    """Why this order cannot take the requested change, or None."""
    current = view["statuses"][job.key]
    if current == CANCELLED:
        return f"الطلب {order_number(job)} ملغي. لم يتغير شيء."
    if status is None and free(job):
        return f"الطلب {order_number(job)} بدون دفع. لم يُسجّل شيء."
    if status is None and not view["dues"][job.key]:
        return f"الطلب {order_number(job)} مدفوع بالكامل. لم يُسجّل شيء."
    if status == current:
        return f"الطلب {order_number(job)} حالته الآن: {current}."
    return None


def transfer(match, ledger, view, event_key, sender, today, normalize):
    if event_key not in view["results"]:
        designers = designer_names(ledger.workers(), normalize)
        staff = staff_phones(view, designers, normalize)
        if match[2 if match.re is TRANSFERS[2] else 1]:
            number = match[2 if match.re is TRANSFERS[2] else 1]
            job = find_order(view, number)
            if job is None:
                return f"لا يوجد طلب برقم {int(number)}."
        else:
            job, question = own_order(ledger, view, sender, normalize)
            if job is None:
                return question + "طلب 5 متابعة ثم الاسم"
        try:
            ledger.append(transfer_entry(job, match["who"], view, staff, designers, event_key, today, sender, normalize))
        except ValueError as error:
            return str(error)
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, (saved.name, 0, 0, ""))


def own_order(ledger, view, sender, normalize, wanted=lambda job: True):
    """The only open order this person follows: (order, None), or (None, a question with the list)."""
    designers = designer_names(ledger.workers(), normalize)
    staff = staff_phones(view, designers, normalize)
    own = [job for job in view["jobs"] if job.kind == "order" and is_open(job, view) and wanted(job)
           and responsible(job, view, staff, designers, normalize)[0] == sender]
    if len(own) == 1:
        return own[0], None
    listed = "\n".join(f"{order_label(job)} — {job.name}" for job in own[-20:]) or "لا يوجد"
    return None, f"لم أحدد الطلب. الطلبات التي عندك:\n{listed}\nاكتب رقم الطلب، مثلًا: "


def confirm_taken(paid, view, event_key, today, sender, have=True):
    """The row with which the collector confirms having a payment that someone else took."""
    if sender not in COLLECTORS:
        raise ValueError(f"تأكيد استلام الدفعات عند {collector_name(view['phones'])} فقط.")
    if paid is None or paid.key not in view["awaiting"]:
        raise ValueError("هذه الدفعة ليست بانتظار التأكيد الآن.")
    return received_entry(event_key, today, paid, sender, have)


def closed_line(view, event_key, number):
    if event_key + "+closed" in view["results"] and find_order(view, number).key in view["held"]:
        return f"\nالطلب {number} يُغلق عندما يؤكد {collector_name(view['phones'])} استلام المبلغ."
    return (f"\nالطلب {number} مغلق: تم التسليم والدفع بالكامل. إذا بقي شغل، اكتب: طلب {number} تنفيذ"
            if event_key + "+closed" in view["results"] else "")


def pay(match, ledger, view, event_key, sender, today, normalize):
    """Record money for one order. The last payment closes it, unless its stage says that work remains."""
    if event_key not in view["results"]:
        given = (match[match.re.groups] if match.re is OWN_PAYMENT else
                 match[1] or match[match.re.groups] if match.re in (CHARGED, RECEIVED) else match[1])
        if given:
            job = find_order(view, given)
            if job is None:
                return f"لا يوجد طلب برقم {int(given)}."
        else:
            job, question = own_order(ledger, view, sender, normalize, lambda job: view["dues"][job.key])
            if job is None:
                return question + "طلب 5 دفع 200 كاش"
        problem = refusal(job, view)
        if problem:
            return problem
        due, number = view["dues"][job.key], order_number(job)
        everything = match.re in (PAID, RECEIVED) or match.re is OWN_PAYMENT and not match["sum"]
        if not everything and not match["sum"]:
            return f"اكتب المبلغ بالأرقام، وبعده كاش أو تحويل. مثلًا: طلب {number} دفع 200 كاش"
        try:
            amount = due if everything else parse_amount(match["sum"])
        except ValueError as error:
            return str(error)
        if amount > due:
            return f"الباقي على الطلب {number} هو {due:,} ₪ فقط. لم يُسجّل شيء."
        method = METHODS.get(match["method"])
        rows = [Entry(event_key, today, "receipt", job.name, amount,
                      f"طلب رقم {number}" + (f" | {method}" if method else ""), "", sender)]
        if amount == due and job.key not in view["frozen"] and view["statuses"][job.key] not in {"تصميم", "طباعة", "تحضير", "تركيب", DELIVERED}:
            rows.append(Entry(event_key + "+closed", today, "status", job.name, 0, f"{DELIVERED} | {job.detail}", "", sender))
        ledger.append(*rows)
        view = project(ledger.read(), normalize)
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, view["results"][event_key]) + closed_line(view, event_key, ORDER_RECEIPT.fullmatch(saved.detail)[1])


def close(job, ledger, view, event_key, sender, today, method, normalize):
    """Record the rest of the price as received and the work as delivered, in one request."""
    keys, number = (event_key, event_key + "+closed"), order_number(job)
    if event_key not in view["results"]:
        if not is_open(job, view):
            return f"الطلب {number} مغلق أو ملغي من قبل. لم يتغير شيء."
        due, rows = view["dues"][job.key], []
        if due:
            rows.append(("receipt", due, f"طلب رقم {number}" + (f" | {method}" if method else "")))
        if view["statuses"][job.key] != DELIVERED:
            rows.append(("status", 0, f"{DELIVERED} | {job.detail}"))
        if not rows:
            return f"الطلب {number} دُفع كاملًا، ويُغلق عندما يؤكد {collector_name(view['phones'])} استلام المبلغ. لم يتغير شيء."
        ledger.append(*(Entry(key, today, kind, job.name, amount, detail, "", sender)
                        for key, (kind, amount, detail) in zip(keys, rows)))
    if free(job):
        return f"الطلب {number} — {job.name} مغلق."
    entries = ledger.read()
    paid = sum(entry.amount for entry in entries if entry.key in keys)
    view = project(entries, normalize)
    if job.key in view["held"]:
        return (f"الطلب {number} — {job.name}: تم التسليم." + (f" سُجّل قبض {paid:,} ₪." if paid else "")
                + f" يُغلق عندما يؤكد {collector_name(view['phones'])} استلام المبلغ.")
    return (f"الطلب {number} — {job.name} مغلق: تم التسليم والدفع بالكامل."
            + (f" سُجّل قبض {paid:,} ₪." if paid else ""))


def order_reply(query, ledger, view, event_key, sender, today, normalize):
    """Answer or save one fixed order message. Call only when is_order_command() is true."""
    if LISTS.get(query) == "collect":
        return collection_list(view, today)
    if query in LISTS:
        return order_list(LISTS[query], view, today)
    match = next(found for pattern in FIXED if (found := pattern.fullmatch(query)))
    if match.re in TRANSFERS:
        return transfer(match, ledger, view, event_key, sender, today, normalize)
    if match.re is RECEIVED:
        job = find_order(view, match[1] or match[match.re.groups])
        taken = [paid for paid, covered in view["awaiting"].values() if job and job.key in covered] if sender in COLLECTORS else []
        if taken and event_key not in view["results"]:
            ledger.append(*(confirm_taken(paid, view, event_key + (f"-{index}" if index else ""), today, sender) for index, paid in enumerate(taken)))
        entries = ledger.read()
        rows = [entry for entry in entries if entry.kind == "received" and (entry.key == event_key or entry.key.startswith(event_key + "-"))]
        if rows:
            results = project(entries, normalize)["results"]
            return "\n".join(describe(row, results[row.key]) for row in rows)
    if match.re in (PAID, RECEIVED, PAYMENT, OWN_PAYMENT, CHARGED):
        return pay(match, ledger, view, event_key, sender, today, normalize)
    number = match[1] or match[2]
    job = find_order(view, number)
    if job is None:
        return f"لا يوجد طلب برقم {int(number)}."
    if match.re is CARD:
        return card(job, view)
    if match.re is NOTE:
        return delivery_note(job, view, today)
    if match.re is CLOSE:
        return close(job, ledger, view, event_key, sender, today, METHODS.get(match["method"]), normalize)
    if event_key not in view["results"]:
        if match.re in (FREEZE, UNFREEZE):
            try:
                rows = freeze_entries(job, view, match.re is FREEZE, event_key, today, sender, match.groupdict().get("why") or "")
            except ValueError as error:
                return str(error)
            ledger.append(*rows)
            view = project(ledger.read(), normalize)
            return describe(rows[0], view["results"][event_key]) + (f" السبب: {why_frozen(job, view)}." if why_frozen(job, view) else "")
        if match.re is DELIVERY_DATE:
            if not pending(job, view):
                return f"الطلب {order_number(job)} {'مجمّد' if job.key in view['frozen'] else 'مسلّم أو ملغي'}. لم يتغير شيء."
            try:
                entry = Entry(event_key, today, "reschedule", job.name, 0, job.detail, parse_due(match[2]), sender)
            except ValueError as error:
                return str(error)
            ledger.append(entry)
            return describe(entry, project(ledger.read(), normalize)["results"][event_key])
        if match.re is PAY_DATE:
            try:
                entry = Entry(event_key, today, "promise", job.name, 0, "", parse_due(match[2]), sender)
            except ValueError as error:
                return str(error)
            ledger.append(entry)
            return describe(entry, project(ledger.read(), normalize)["results"][event_key])
        status = STATUS_WORDS[match[2]]
        problem = refusal(job, view, status)
        if problem:
            return problem
        entry = Entry(event_key, today, "status", job.name, 0, f"{status} | {job.detail}", "", sender)
        ledger.append(entry)
        view = project(ledger.read(), normalize)
        return describe(entry, view["results"][event_key])
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, view["results"][event_key])
