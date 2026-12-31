"""The owner's daily WhatsApp report, built from the ledger without Claude."""

import re
from datetime import date, timedelta

from ledger import deal_parts, same_order, changes_text, edited_parts, CASH, CANCELLED, DELIVERED, free, free_text, is_open, order_label, order_number, order_work, sales_total, stage_text, task_parts, why_frozen
from orders import pending, work_lines

SALES_REQUESTS = {"المبيعات", "الطلبات السريعة", "طلبات سريعة", "مبيعات", "مبيعات اليوم", "مبيعات الشهر", "البيع اليومي", "البيع الشهري", "البيع السريع", "كم مبيعات اليوم", "كم مبيعات الشهر", "كم بعنا اليوم", "كم بعنا هذا الشهر"}
CASH_REQUESTS = {"الصندوق", "الصندوق الصغير", "صندوق", "كم في الصندوق", "كم بالصندوق", "رصيد الصندوق", "المصروفات", "مصروفات اليوم", "קופה קטנה", "קופה"}
REPORT_REQUESTS = {"التقرير اليومي", "تقرير اليوم", "تقرير يومي", "التقرير"}
EVENING_REQUESTS = {"ملخص اليوم", "انجازات اليوم", "شو انجزنا اليوم", "تحديثات اليوم"}
DAYS_AHEAD = 21
TOP = 8


def whole(value):
    """Read 14000, "14,000" or "-38,000" from a sheet cell; None when it is not a number."""
    match = re.fullmatch(r"(-?)\s*(\d[\d,]*)(?:\.0+)?\s*₪?", str(value).strip().replace("\u200e", ""))
    return int(match[1] + match[2].replace(",", "")) if match else None


def unpaid_lines(view):
    """The quick sales that still wait for their money."""
    held = {key: person for key, (_, person, done) in view["quick"].items() if not done}
    return [f"• {sale.name} — {sale.detail}: {sale.amount:,} ₪" + (f" — الشغل عند {held[sale.key]}" if sale.key in held else "") + (f" — موعد الدفع {sale.due}" if sale.due else "") for sale in view["unpaid"]]


def unpaid_title(view):
    return f"بيع سريع لم يُدفع بعد ({len(view['unpaid'])}): {sum(sale.amount for sale in view['unpaid']):,} ₪"


def sales_text(view, today):
    """Today's quick sales, and the totals of the day and the month."""
    now = today.isoformat()
    sold = [sale for sale in view["sales"] if sale.day == now]
    lines = [f"• {sale.detail.rpartition(' | ')[0]}: {sale.amount:,} ₪ {sale.detail.rpartition(' | ')[2]}" for sale in sold]
    lines = [f"و{len(lines) - 30} قبلها"] + lines[-30:] if len(lines) > 30 else lines
    return (f"*البيع السريع اليوم ({len(sold)}): {sales_total(view, now):,} ₪*\n" + ("\n".join(lines) or "لا يوجد")
            + f"\n\nمنذ أول الشهر: {sales_total(view, now[:7]):,} ₪"
            + (f"\n\n*{unpaid_title(view)}*\n" + "\n".join(unpaid_lines(view)[:30]) if view["unpaid"] else ""))


def spent(view, start):
    return sum(entry.amount for entry in view["expenses"] if entry.day.startswith(start))


def cash_text(view, today):
    """What the petty cash holds now, and the expenses of the day and the month."""
    now = today.isoformat()
    lines = [f"• {entry.detail}: {entry.amount:,} ₪" for entry in view["expenses"] if entry.day == now][-30:]
    return (f"*{CASH}: {view['cash']:,} ₪*\nصُرف اليوم: {spent(view, now):,} ₪" + "".join("\n" + line for line in lines)
            + f"\nصُرف هذا الشهر: {spent(view, now[:7]):,} ₪"
            + f"\nنُقل إلى الصندوق الرئيسي هذا الشهر: {sum(entry.amount for entry in view['returned'] if entry.day.startswith(now[:7])):,} ₪")


def next_day(today, day):
    """The next date, today included, that falls on this day of the month."""
    for offset in range(62):
        candidate = today + timedelta(days=offset)
        if candidate.day == day:
            return candidate
    return None


def supplier_payments(payables, months):
    """Return (dated payments, first lines of schedules that hold no readable date)."""
    found, unread = [], []
    pattern = re.compile(rf"(\d{{1,2}}) ({'|'.join(months)}) (\d{{4}})")
    for text in dict.fromkeys(payables.values()):
        supplier, any_date = text.splitlines()[0].split(" — ", 1)[0], False
        for line in text.splitlines():
            when, amount = pattern.search(line), re.search(r"([\d,]+) ₪", line)
            if when and amount:
                any_date = True
                try:
                    day = date(int(when[3]), months.index(when[2]) + 1, int(when[1]))
                except ValueError:
                    continue
                found.append((day, supplier, int(amount[1].replace(",", ""))))
        if not any_date:
            unread.append(text.splitlines()[0])
    return found, unread


def section(title, lines):
    return f"*{title}*\n" + ("\n".join(lines) or "لا يوجد")


def daily_report(ledger, view, today, payables, months, who):
    now = today.isoformat()
    working = [job for job in view["jobs"] if pending(job, view)]
    status = view["statuses"]

    def jobs(chosen):
        return [f"• {order_label(job)} — {job.name}" + (f" — تسليم {job.due}" if job.due else "")
                for job in chosen[:15]] + ([f"و{len(chosen) - 15} غيرها"] if len(chosen) > 15 else [])

    header, *rows = ledger.payroll() or [[]]
    pay = next((i for i, title in enumerate(header) if "الراتب" in str(title)), None)
    pay_day = next((i for i, title in enumerate(header) if "يوم الصرف" in str(title)), None)
    staff = [[str(cell).strip() for cell in row] + [""] * (len(header) - len(row)) for row in rows if row and row[0]]

    upcoming, unread = supplier_payments(payables, months)
    salaries = {}
    for row in staff if pay is not None and pay_day is not None else ():
        amount, day = whole(row[pay]), whole(row[pay_day])
        when = next_day(today, day) if amount and day else None
        if when:
            salaries[when] = salaries.get(when, 0) + amount
    upcoming += [(when, "رواتب العمال", amount) for when, amount in salaries.items()]
    bank = []
    for row in ledger.bank()[1:]:
        cells = [str(cell).strip() for cell in row] + [""] * 4
        amount, monthly = whole(cells[3]), re.match(r"(\d{1,2}) من كل شهر", cells[0])
        if amount is None:
            continue
        if monthly:
            upcoming.append((next_day(today, int(monthly[1])), cells[1], amount))
        else:
            bank.append(f"{cells[1]}: {amount:,} ₪ (مسجّل بتاريخ {cells[0]})")
    soon = sorted(item for item in upcoming if item[0] and today <= item[0] <= today + timedelta(days=DAYS_AHEAD))

    debts = {key: item for key, item in view["balances"].items() if item[1]}
    promised = sorted((view["promises"][key].due, name, balance) for key, (name, balance) in debts.items()
                      if key in view["promises"] and view["promises"][key].due <= now)
    undated = sorted(((balance, name) for key, (name, balance) in debts.items()
                      if key not in view["promises"]), reverse=True)
    calls = [f"• {name} — {balance:,} ₪ — كان موعده {due}" for due, name, balance in promised[:TOP]]
    calls += [f"• {name} — {balance:,} ₪ — بلا موعد دفع" for balance, name in undated[:max(0, TOP - len(calls))]]

    followed = [f"• {order_label(job)} — {job.name} — عند {who(job)} — {status[job.key]}"
                + (f" — الباقي {view['dues'][job.key]:,} ₪" if view["dues"].get(job.key) else " — دُفع، بانتظار تأكيد الاستلام" if job.key in view["held"] else "")
                + f" — آخر تحديث {view['updates'].get(job.key, job.day)}"
                for job in view["jobs"] if job.kind == "order" and status[job.key] != "تصميم"
                and (pending(job, view) or is_open(job, view) and status[job.key] == DELIVERED)]
    received = sum(row.amount for row in view["receipts"]
                   if row.kind == "receipt" and row.day >= (today - timedelta(days=1)).isoformat())
    received += sum(sale.amount for sale in view["sales"] if sale.day >= (today - timedelta(days=1)).isoformat())

    late = [job for job in working if job.due and job.due < now]
    due_today = [job for job in working if job.due == now]
    yesterday = (today - timedelta(days=1)).isoformat()
    new = [job for job in view["jobs"] if job.day >= yesterday and pending(job, view)]
    unpaid = [job for job in view["jobs"] if status[job.key] == DELIVERED and view["dues"].get(job.key)]

    actions = []
    if late:
        actions.append(f"• إنهاء {len(late)} من الطلبات المتأخرة، أو الاتفاق على موعد جديد")
    if due_today:
        actions.append(f"• تسليم {len(due_today)} من طلبات اليوم وقبض الباقي عند التسليم")
    if unpaid:
        actions.append(f"• قبض {sum(view['dues'][job.key] for job in unpaid):,} ₪ عن شغل تم تسليمه")
    if undated:
        actions.append(f"• تحديد موعد دفع لـ{len(undated)} من الزبائن")
    work = work_lines(view, now, who)
    if not work:
        actions.append("• تسجيل الشغل الجاري كطلبات، ليظهر هنا")

    money = [f"المقبوض منذ أمس: {received:,} ₪", f"ديون الزبائن: {sum(item[1] for item in debts.values()):,} ₪"] + bank
    if sales_total(view, now[:7]):
        money.insert(1, f"{CASH}: {view['cash']:,} ₪")
        money.insert(1, f"البيع السريع هذا الشهر: {sales_total(view, now[:7]):,} ₪")
    money += [f"• {when.isoformat()} — {name}: {amount:,} ₪" for when, name, amount in soon]
    if soon:
        money.append(f"المطلوب دفعه خلال {DAYS_AHEAD} يومًا: {sum(item[2] for item in soon):,} ₪")
    money += [f"• دفعة بلا تاريخ مقروء: {line}" for line in unread]

    return "\n\n".join((
        f"صباح الخير. تقرير مطبعة السلام {now}",
        section("المطلوب اليوم", actions),
        section(f"كل الشغل المطلوب ({len(work)})", work[:25] + ([f"و{len(work) - 25} غيرها. اكتب: قائمة الشغل"] if len(work) > 25 else [])),
        section("تسليم اليوم", jobs(due_today)),
        section("متأخر عن الموعد", jobs(late)),
        section("طلبات جديدة منذ أمس", jobs(new)),
        section("متابعة الطلبات حتى الإغلاق", followed[:15]),
        *([section(f"الطلبات المجمّدة ({len(view['frozen'])})", [f"• {order_label(job)} — {job.name}" + (f" — السبب: {why_frozen(job, view)}" if why_frozen(job, view) else "")
                                                                  for job in view["jobs"] if job.key in view["frozen"]][:15])] if view["frozen"] else []),
        section("اتصالات التحصيل اليوم", calls),
        *([section(unpaid_title(view), unpaid_lines(view)[:10])] if view["unpaid"] else []),
        section("المال", money),
    ))


def evening_report(entries, view, today, who, person=lambda source: ""):
    """What was recorded today and what is still open. Built from the ledger without Claude."""
    now, tomorrow = today.isoformat(), (today + timedelta(days=1)).isoformat()
    status, dues = view["statuses"], view["dues"]
    saved = {entry.key: entry for entry in entries if entry.day == now}
    gone = {entry.detail.partition(" | ")[0] for entry in entries if entry.kind == "receipt_void"}
    saved = [entry for key, entry in saved.items() if key not in gone]  # a payment that was not received is no income

    def short(text, size=160):
        text = " ".join(text.split())
        return text if len(text) <= size else text[:size - 1] + "…"

    def limited(lines, size=12):
        return lines[:size] + ([f"و{len(lines) - size} غيرها"] if len(lines) > size else [])

    def money(kind):
        return [f"• {entry.name}: {entry.amount:,} ₪" for entry in saved if entry.kind == kind]

    # Who recorded the last step of each order: the order's text ends both kinds of row.
    recorded = [(entry.name, entry.detail.split(" | ", 1 if entry.kind == "status" else 2)[-1], person(entry.source))
                for entry in saved if entry.kind in {"status", "handler"}]
    moved = []
    for job in view["jobs"]:
        stages = [stage for stage, day in view["history"][job.key] if day == now]
        if job.day == now:
            stages = stages[1:]  # opening it is listed under the new orders
        if not stages:
            continue
        label = f"• {short(order_label(job))} — {job.name} — "
        if status[job.key] == CANCELLED:
            moved.append(label + "أُلغي")
        elif not is_open(job, view):
            moved.append(label + ("خلص، بدون دفع" if free(job) else "مغلق: تم التسليم والدفع بالكامل" if job.kind == "order" else DELIVERED))
        else:
            moved.append(label + f"وصل إلى: {status[job.key]}")
        by = next((who for name, detail, who in reversed(recorded) if same_order(detail, job) and (order_number(job) or name == job.name)), "")
        if by:
            moved[-1] += f" — سجّله {by}"

    for entry in saved:
        if entry.kind == "task_done":
            by = person(entry.source)
            moved.append(f"• شغل {task_parts(entry)[0]}: {short(task_parts(entry)[1])} — خلص" + (f" — سجّله {by}" if by else ""))

    new = [f"• {short(order_label(job))} — {job.name} — " + (free_text(job) if free(job) else f"{job.amount:,} ₪")
           for job in view["jobs"] if job.day == now]
    received = money("receipt")
    sold = sales_total(view, now)
    total = sum(entry.amount for entry in saved if entry.kind == "receipt") + sold
    if sold:  # first, so that a long list never hides it
        received.insert(0, f"• بيع سريع ({sum(sale.day == now for sale in view['sales'])}): {sold:,} ₪، ومنذ أول الشهر {sales_total(view, now[:7]):,} ₪")
    updates = [line + " (دين جديد)" for line in money("debt")]
    updates += [line + " (شيك مستلم)" for line in money("check")]
    updates += [f"• {entry.name}: صُحّح الرصيد إلى {entry.amount:,} ₪" for entry in saved if entry.kind == "adjustment"]
    updates += [f"• {entry.name}: خلص الشغل السريع — {entry.detail.partition(' | ')[2]}" for entry in saved if entry.kind == "sale_done"]
    updates += [f"• {entry.name}: تأكّد استلام {entry.amount:,} ₪" for entry in saved if entry.kind == "received"]
    updates += [f"• {entry.name}: طلب {entry.detail.split(' | ')[0]} " + ("انتقل إلى بانتظار الدفع" if entry.kind == "pay_later" else "رجع إلى انتظار الموافقة") for entry in saved if entry.kind in {"pay_later", "pay_review"}]
    updates += [f"• {entry.name}: حُذفت دفعة {entry.amount:,} ₪ لم تُستلم" for entry in saved if entry.kind == "receipt_void"]
    updates += [f"• {entry.name}: لم يصل بعد {entry.amount:,} ₪ إلى مسؤول القبض" for entry in saved if entry.kind == "not_received"]
    updates += [f"• {entry.detail.replace(' | ', '، ')}: {entry.amount:,} ₪ من المال الذي مع {person(entry.source) or 'مسؤول القبض'}" for entry in saved
                if entry.kind == "purse_out" and any(entry.key in lines for lines in view["purses"].values())]
    updates += [f"• {entry.name}: موعد الدفع {entry.due}" for entry in saved if entry.kind in {"promise", "sale_date"}]
    updates += [f"• {entry.name}: موعد التسليم {entry.due}" for entry in saved if entry.kind == "reschedule"]
    updates += [f"• {entry.name}: طلب {entry.detail.split(' | ')[0]} " + ("جُمّد" if entry.kind == "frozen" else "رجع إلى العمل") for entry in saved if entry.kind in {"frozen", "unfrozen"}]
    updates += [f"• طلب {edited_parts(entry)[0]} — {edited_parts(entry)[1]}: عُدّل — {short(changes_text(view['edits'][entry.key][1]))}"
                for entry in saved if entry.kind == "edited" and entry.key in view["edits"]]
    updates += [f"• {entry.name}: عُدّل بيع سريع — {short(changes_text(view['edits'][entry.key][1]))}"
                for entry in saved if entry.kind == "sale_edited" and entry.key in view["edits"]]
    updates += [f"• {entry.name}: " + {"deal": "صفقة محتملة جديدة", "deal_edited": "عُدّلت صفقة محتملة", "deal_approved": "تمت الموافقة على الصفقة، وصارت طلبًا",
                                      "deal_dropped": "صفقة محتملة لم تتم"}[entry.kind] + f" — {short(deal_parts(entry)[2])}"
                for entry in saved if entry.kind in {"deal", "deal_edited", "deal_approved", "deal_dropped"}]
    for entry in saved:
        if entry.kind == "stock":
            before, after, unit, spec = entry.detail.split(" | ", 3)
            updates.append(f"• المخزون — {entry.name}{f' ({spec})' if spec else ''}: " + (f"كان {before}، والآن {after} {unit}" if before else f"صنف جديد، {after} {unit}"))
    updates += [f"• {entry.name}: صفقة محتملة صارت عند {entry.detail.partition(' | ')[2]}" for entry in saved if entry.kind == "deal_holder"]
    updates += [f"• {entry.name}: أُضيف ملف تصميم" for entry in saved if entry.kind == "design"]
    updates += [f"• {entry.name}: زبون جديد" for entry in saved if entry.kind == "customer"]
    updates += [f"• شغل {task_parts(entry)[0]}: {short(task_parts(entry)[1])} (أُضيف إلى القائمة)"
                for entry in saved if entry.kind == "task"]
    updates += [f"• {entry.name}: {short(entry.detail)}" for entry in saved if entry.kind == "note"]

    waiting = [job for job in view["jobs"] if is_open(job, view)]
    still = [f"• {short(order_label(job))} — {job.name} — {stage_text(job, view)} — عند {who(job)}"
             + (f" — تسليم {job.due}" if job.due else "")
             + (f" — الباقي {dues[job.key]:,} ₪" if dues.get(job.key) else " — دُفع، بانتظار تأكيد الاستلام" if job.key in view["held"] else "")
             + ("" if view["updates"].get(job.key, job.day) == now or job.key in view["frozen"] else " — بلا تحديث اليوم")
             for job in waiting]
    still += [f"• شغل {number}: {short(task_parts(task)[1])}" + (f" — موعده {task.due}" if task.due else "")
              for number, task in view["tasks"].items()]
    due = [f"• {short(order_label(job))} — {job.name}" for job in waiting
           if job.due == tomorrow and pending(job, view)]

    parts = [f"مساء الخير. ملخص مطبعة السلام {now}",
             section("إنجازات اليوم", limited(moved, 25)),
             section("طلبات جديدة اليوم", limited(new)),
             section("المقبوض اليوم" + (f": {total:,} ₪" if total else ""), limited(received)),
             *([section(CASH, [f"فيه الآن: {view['cash']:,} ₪"] + limited(
                 [f"• صُرف — {short(entry.detail)}: {entry.amount:,} ₪" for entry in view["expenses"] if entry.day == now]
                 + [f"• نُقل إلى الصندوق الرئيسي: {entry.amount:,} ₪" for entry in view["returned"] if entry.day == now]))]
               if view["cash"] or view["expenses"] or view["sales"] else []),
             *([section(unpaid_title(view), limited(unpaid_lines(view)))] if view["unpaid"] else []),
             section("تحديثات أخرى", limited(updates)),
             section("ما زال مفتوحًا", limited(still, 25)),
             section("تسليم غدًا", limited(due))]
    if not saved:
        parts.append("لم يُسجَّل شيء اليوم. إذا أُنجز شغل أو قُبض مبلغ، اكتبوه هنا.")
    return "\n\n".join(parts)


PAGE_HEADER = ["رقم الطلب", "الزبون", "الشغل", "المرحلة", "عند", "موعد التسليم", "تنبيه",
               "السعر ₪", "الباقي ₪", "هاتف الزبون", "تاريخ الفتح", "آخر تحديث", "تفاصيل وملاحظات"]
PAGE_WIDTHS = [75, 150, 260, 85, 100, 105, 80, 85, 85, 110, 95, 95, 380]


def orders_page(entries, view, today, who, normalize):
    """Rows of the open-orders tab, without the title: unfinished work by due date, then unpaid deliveries."""
    now, tomorrow = today.isoformat(), (today + timedelta(days=1)).isoformat()

    def alert(job):
        if view["statuses"][job.key] == DELIVERED:
            return "بانتظار الدفع" if view["dues"].get(job.key) else "بانتظار تأكيد الاستلام"
        if job.key in view["frozen"]:
            return "مجمّد"
        if not job.due:
            return "بلا موعد"
        return "متأخر" if job.due < now else {now: "اليوم", tomorrow: "غدًا"}.get(job.due, "")

    def details(job):
        about = re.compile(rf"طلب رقم {order_number(job)}(?!\d)\s*:?\s*") if order_number(job) else None
        notes = [about.sub("", entry.detail, count=1) for entry in entries
                 if about and entry.kind == "note" and about.search(entry.detail)]
        return "\n".join(f"• {note}" for note in reversed(notes))[:1000]  # the newest note first

    rows = []
    for job in sorted((job for job in view["jobs"] if is_open(job, view)),
                      key=lambda job: (not pending(job, view), job.due or "9999", order_number(job) or 0)):
        phone = view["phones"].get(normalize(job.name))
        rows.append([order_number(job) or "", job.name, order_work(job), view["statuses"][job.key], who(job),
                     job.due, alert(job), *(("بدون دفع", "") if free(job) else (job.amount, view["dues"].get(job.key, ""))),
                     f"0{phone[4:]}" if phone else "", job.day, view["updates"].get(job.key, job.day), details(job)])
    return rows
