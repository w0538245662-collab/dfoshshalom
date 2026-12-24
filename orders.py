"""Order cards: fixed WhatsApp wording for stages, payment, delivery note and summary."""

import re
from datetime import date, timedelta

from ledger import (CANCELLED, DELIVERED, JOB_STATUSES, Entry, describe, is_open, job_line, order_label,
                    order_number, order_work, parse_amount, parse_due, project)

STATUS_WORDS = {status: status for status in JOB_STATUSES} | {
    "قيد العمل": "تنفيذ", "للتصميم": "تصميم", "التصميم": "تصميم", "للتنفيذ": "تنفيذ", "التنفيذ": "تنفيذ",
    "تسلم": DELIVERED, "تم التركيب": DELIVERED, "ركبناه": DELIVERED, "تركب": DELIVERED, "انلغي": CANCELLED, "الغاء": CANCELLED,
}
STATUS_PATTERN = "|".join(sorted(STATUS_WORDS, key=len, reverse=True))
CARD = re.compile(r"(?:بطاقة|طلب|حالة طلب)\s+(?:رقم\s+)?(\d+)")
NOTE = re.compile(r"(?:سند تسليم|سند|ارسالية)\s+(?:رقم\s+)?(\d+)")
STATUS = re.compile(rf"طلب\s+(?:رقم\s+)?(\d+)\s+({STATUS_PATTERN})")
PAID = re.compile(r"طلب\s+(?:رقم\s+)?(\d+)\s+(?:مدفوع|دفع كامل|دفع الباقي)")
PAYMENT = re.compile(r"طلب\s+(?:رقم\s+)?(\d+)\s+(?:دفع|قبضنا|استلمنا)\s+(.+)")
PAY_DATE = re.compile(r"طلب\s+(?:رقم\s+)?(\d+)\s+موعد(?: الدفع| دفع)?\s+(\S+)")
LISTS = {
    "خطة التحصيل": "collect", "التحصيل": "collect", "قائمة التحصيل": "collect", "مواعيد الدفع": "collect",
    "ملخص": "summary", "ملخص الشغل": "summary", "ملخص اليوم": "summary", "وضع الشغل": "summary",
    "طلبات متاخرة": "late", "الطلبات المتاخرة": "late", "الشغل المتاخر": "late",
    "طلبات اليوم": "today", "تسليم اليوم": "today", "طلبات غدا": "tomorrow", "تسليم غدا": "tomorrow",
    "طلبات بكرا": "tomorrow", "تسليم بكرا": "tomorrow",
    "طلبات غير مدفوعة": "unpaid", "الطلبات غير المدفوعة": "unpaid",
    "طلبات التصميم": "تصميم", "طلبات التنفيذ": "تنفيذ", "طلبات جاهزة": "جاهز", "الطلبات الجاهزة": "جاهز",
}


def find_order(view, number):
    return next((job for job in view["jobs"] if order_number(job) == int(number)), None)


def pending(job, view):
    """The work itself is not finished: neither delivered nor cancelled."""
    return is_open(job, view) and view["statuses"][job.key] != DELIVERED


def card(job, view):
    status = view["statuses"][job.key]
    lines = [f"طلب رقم {order_number(job)} — {job.name}", f"الشغل: {order_work(job)}",
             f"السعر: {job.amount:,} ₪"]
    if status != CANCELLED:
        lines.append(f"الباقي على الطلب: {view['dues'][job.key]:,} ₪")
    if job.due:
        lines.append(f"موعد التسليم: {job.due}")
    lines.append(f"الحالة: {status}" + ("" if is_open(job, view) or status == CANCELLED else " — مغلق ومدفوع"))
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
    unpaid = [job for job in jobs if view["statuses"][job.key] == DELIVERED]
    groups = {
        "late": ("متأخر عن الموعد", [job for job in working if job.due and job.due < today]),
        "today": ("تسليم اليوم", [job for job in working if job.due == today]),
        "tomorrow": ("تسليم غدًا", [job for job in working if job.due == tomorrow]),
        "unpaid": ("تم التسليم ولم يُدفع كاملًا", unpaid),
    }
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
    parts = [f"خطة التحصيل {today}\nإجمالي ديون الزبائن: {total:,} ₪"]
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
    return query in LISTS or any(pattern.fullmatch(query) for pattern in (CARD, NOTE, STATUS, PAID, PAY_DATE, PAYMENT))


DESIGN_DONE = re.compile(r"(?:(?:طلب|تصميم)\s+)?(?:رقم\s+)?(\d{1,5})?\s*(?:التصميم\s+)?(?:جاهز|خلص|خلصت|خلصته)"
                         r"(?:\s+(?:التصميم|تصميم))?(?:\s+(?:طلب\s+)?(?:رقم\s+)?(\d{1,5}))?")
DESIGNER_QUESTION = re.compile(r".*(?:رقم|هاتف|تلفون|طلب|بطاقة|زبون)\D*(\d{1,5})\D*")


def customer_phone(job, view, normalize):
    phone = view["phones"].get(normalize(job.name))
    return f"هاتف الزبون: 0{phone[4:]}" if phone else "هاتف الزبون: غير مسجّل، اطلبه من مدير العمال"


def designer_reply(query, view, normalize):
    """What the designer may see about one order: the work and the contact, never money."""
    job = find_order(view, DESIGNER_QUESTION.fullmatch(query)[1])
    if job is None or not pending(job, view):
        return "لا يوجد طلب مفتوح بهذا الرقم."
    return (f"طلب رقم {order_number(job)}\nالزبون: {job.name}\n{customer_phone(job, view, normalize)}\n"
            f"الشغل: {order_work(job)}\nالمرحلة: {view['statuses'][job.key]}"
            + (f"\nموعد التسليم: {job.due}" if job.due else ""))


def design_done(query, ledger, view, event_key, sender, today, normalize):
    """The designer finished: the order moves on to production. Changes nothing else."""
    if event_key not in view["results"]:
        match = DESIGN_DONE.fullmatch(query)
        number = match[1] or match[2]
        waiting = [job for job in view["jobs"] if order_number(job) and view["statuses"][job.key] == "تصميم"]
        chosen = [job for job in waiting if not number or order_number(job) == int(number)]
        if len(chosen) != 1:
            listed = "\n".join(f"{order_label(job)} — {job.name}" for job in waiting[-20:]) or "لا يوجد"
            return f"لم أحدد الطلب. الطلبات التي عندك للتصميم:\n{listed}\nاكتب مثلًا: طلب 5 جاهز"
        ledger.append(Entry(event_key, today, "status", chosen[0].name, 0, f"تنفيذ | {chosen[0].detail}", "", sender))
    entry = next(entry for entry in ledger.read() if entry.key == event_key)
    number = entry.detail.split(" | ")[1]
    return f"شكرًا. التصميم للطلب {number} ({entry.name}) جاهز، وانتقل الطلب إلى التنفيذ."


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


def notices(entries, view, designers, normalize, production):
    """Messages that follow from just-saved entries: (entry, phone or None, text, who)."""
    result = []
    for entry in entries:
        if entry.kind == "order":
            text = (f"مطبعة السلام — طلب جديد للتصميم\nطلب رقم {order_number(entry)}\nالزبون: {entry.name}\n"
                    f"{customer_phone(entry, view, normalize)}\nالشغل: {order_work(entry)}" + (f"\nموعد التسليم: {entry.due}" if entry.due else ""))
            for name in designers:
                if view["phones"].get(normalize(name)) == entry.source:
                    continue  # opened by the designer
                result.append((entry, view["phones"].get(normalize(name)), text, f"المصمم {name}"))
        if entry.kind == "status" and entry.detail.startswith("تنفيذ | ") and entry.source != production:
            detail = entry.detail.partition(" | ")[2]
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == detail
                        and normalize(job.name) == normalize(entry.name)), None)
            if job and view["statuses"][job.key] == "تنفيذ":
                number = order_number(job)
                text = (f"مطبعة السلام — طلب جاهز للتنفيذ\nطلب رقم {number}\nالزبون: {job.name}\n"
                        f"{customer_phone(job, view, normalize)}\nالشغل: {order_work(job)}"
                        + (f"\nموعد التسليم: {job.due}" if job.due else "")
                        + f"\nالباقي للدفع: {view['dues'][job.key]:,} ₪\nعند الانتهاء اكتب: طلب {number} جاهز")
                result.append((entry, production, text, "مدير العمال"))
        if entry.kind == "status" and entry.detail.startswith("جاهز | "):
            detail = entry.detail.partition(" | ")[2]
            job = next((job for job in view["jobs"] if job.kind == "order" and job.detail == detail
                        and normalize(job.name) == normalize(entry.name)), None)
            if job is None or view["statuses"][job.key] != "جاهز":
                continue
            due = view["dues"][job.key]
            text = (f"مرحبًا {job.name}،\nطلبكم رقم {order_number(job)} من مطبعة السلام جاهز: {order_work(job)}.\n"
                    + (f"المبلغ الباقي: {due:,} ₪.\n" if due else "الطلب مدفوع بالكامل.\n") + "شكرًا لكم.")
            result.append((entry, view["phones"].get(normalize(job.name)), text, f"الزبون {job.name}"))
    return result


def refusal(job, view, status=None):
    """Why this order cannot take the requested change, or None."""
    current = view["statuses"][job.key]
    if current == CANCELLED:
        return f"الطلب {order_number(job)} ملغي. لم يتغير شيء."
    if status is None and not view["dues"][job.key]:
        return f"الطلب {order_number(job)} مدفوع بالكامل. لم يُسجّل شيء."
    if status == current:
        return f"الطلب {order_number(job)} حالته الآن: {current}."
    return None


def order_reply(query, ledger, view, event_key, sender, today, normalize):
    """Answer or save one fixed order message. Call only when is_order_command() is true."""
    if LISTS.get(query) == "collect":
        return collection_list(view, today)
    if query in LISTS:
        return order_list(LISTS[query], view, today)
    match = next(found for pattern in (CARD, NOTE, STATUS, PAID, PAY_DATE, PAYMENT) if (found := pattern.fullmatch(query)))
    job = find_order(view, match[1])
    if job is None:
        return f"لا يوجد طلب برقم {int(match[1])}."
    if match.re is CARD:
        return card(job, view)
    if match.re is NOTE:
        return delivery_note(job, view, today)
    if event_key not in view["results"]:
        if match.re is PAY_DATE:
            try:
                entry = Entry(event_key, today, "promise", job.name, 0, "", parse_due(match[2]), sender)
            except ValueError as error:
                return str(error)
            ledger.append(entry)
            return describe(entry, project(ledger.read(), normalize)["results"][event_key])
        status = STATUS_WORDS[match[2]] if match.re is STATUS else None
        problem = refusal(job, view, status)
        if problem:
            return problem
        if status:
            entry = Entry(event_key, today, "status", job.name, 0, f"{status} | {job.detail}", "", sender)
        else:
            due = view["dues"][job.key]
            try:
                amount = due if match.re is PAID else parse_amount(match[2])
            except ValueError as error:
                return str(error)
            if amount > due:
                return f"الباقي على الطلب {order_number(job)} هو {due:,} ₪ فقط. لم يُسجّل شيء."
            entry = Entry(event_key, today, "receipt", job.name, amount,
                          f"طلب رقم {order_number(job)}", "", sender)
        ledger.append(entry)
        view = project(ledger.read(), normalize)
        return describe(entry, view["results"][event_key])
    saved = next(entry for entry in ledger.read() if entry.key == event_key)
    return describe(saved, view["results"][event_key])
