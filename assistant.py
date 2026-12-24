"""Free-form WhatsApp conversation over the print-shop ledger, answered by Claude.

Claude decides what the message means. Every write goes through the checks in
Session, and the confirmation lines for saved data are produced here, not by the model.
"""

import hashlib
import json
import sys
from datetime import date
from functools import lru_cache

from ledger import Entry, describe, project

MODEL = "claude-opus-5-6"
MAX_TURNS = 6
HISTORY_MESSAGES = 12
RECENT_ENTRIES = 150
REPLY_LIMIT = 4000
CUSTOMER_KINDS = {"customer", "debt", "receipt", "check", "job"}
KIND_NAMES = {
    "customer": "زبون جديد", "debt": "دين", "receipt": "مقبوض", "check": "شيك مستلم",
    "job": "طلب شغل", "price": "سعر", "note": "ملاحظة", "adjustment": "تصحيح رصيد",
    "historical_receipt": "مقبوض سابق (محسوب في الرصيد الافتتاحي)",
}

RULES = """أنت مساعد «مطبعة السلام» على واتساب. تتحدث مع أحد ثلاثة مسؤولين مصرّح لهم، وترد بالعربية البسيطة وباختصار يناسب واتساب، بلا جداول ولا تنسيق Markdown. خاطبهم بصيغة محايدة.

الإجابة عن الأسئلة:
- أجب من «بيانات المطبعة» أدناه ومن المحادثة فقط. لا تخمّن اسمًا أو مبلغًا أو تاريخًا. إذا كانت المعلومة غير موجودة فقل ذلك بوضوح.
- إذا كان الاسم غير مطابق ويوجد اسم قريب، فاذكر القريب واسأل إن كان هو المقصود.
- للمسؤولين الثلاثة صلاحية كاملة على كل البيانات، ومنها الرواتب والأرصدة البنكية. الخانة الفارغة تعني أن المعلومة غير مسجّلة.
- «قبضة» العامل أو معاشه تعني راتبه.

حفظ البيانات:
- كل معلومة جديدة عن المطبعة يرسلها المسؤول احفظها فورًا بالأداة المناسبة، دون طلب إذن، ما دامت واضحة. إذا احتوت الرسالة على عدة معلومات فاحفظها كلها.
- السؤال ليس معلومة للحفظ. «فلان دفع 100؟» سؤال، و«فلان دفع 100» معلومة.
- save_record للزبائن والديون والمقبوضات والشيكات المستلمة وطلبات الشغل والأسعار. add_product لصنف جديد في المنيو. set_balance لتصحيح رصيد خاطئ فقط. save_note لأي معلومة أخرى مفيدة، مثل موعد أو توضيح أن اسمين لجهة واحدة.
- المبالغ بالشيكل وبأعداد صحيحة. النقطة أو الفاصلة قبل ثلاثة أرقام فاصل آلاف: 22.400 تعني 22400. إذا كان المبلغ غامضًا أو فيه أغورات فاسأل قبل الحفظ.
- إذا كان الاسم غير مسجّل، فلا تضع new_customer=true إلا إذا قال المسؤول إنه زبون جديد أو أكّد ذلك. غير ذلك اسأل أولًا.
- «باقي عليه كذا» لزبون مسجّل يصف رصيده وليس دينًا إضافيًا. قارنه بالرصيد، وإذا اختلف فاسأل هل هو دين إضافي أم تصحيح.
- لا تستخدم set_balance إلا إذا طلب المسؤول التصحيح صراحة وذكر الرصيد الصحيح.
- إذا رفضت الأداة الحفظ فاشرح السبب واسأل عما ينقص.
- لا تقل إنك حفظت شيئًا إلا إذا نجحت الأداة. النظام يضيف سطر تأكيد لكل ما حُفظ قبل ردك، فلا تكرّر التأكيد. إذا لم يبقَ ما تقوله بعد الحفظ فاكتب فقط: تم.
- لا يمكنك حذف سجل، ولا إرسال رسائل لأشخاص آخرين، ولا تذكير أحد لاحقًا. لا تَعِد بذلك."""


def tool(name, description, properties):
    return {
        "name": name, "description": description, "strict": True,
        "input_schema": {"type": "object", "properties": properties,
                         "required": list(properties), "additionalProperties": False},
    }


TEXT = {"type": "string"}
TOOLS = [
    tool("save_record", "يحفظ حركة واحدة في سجل المطبعة.", {
        "kind": {"type": "string", "enum": ["customer", "debt", "receipt", "check", "job", "price"],
                 "description": "customer زبون بلا مبلغ، debt دين على زبون، receipt مبلغ دفعه زبون، "
                                "check شيك مستلم، job طلب شغل، price سعر بند"},
        "name": {**TEXT, "description": "اسم الزبون الكامل كما هو مسجّل، أو اسم البند للسعر"},
        "amount": {"type": "integer", "description": "المبلغ بالشيكل، أو 0 مع customer"},
        "detail": {**TEXT, "description": "تفاصيل الطلب أو الحركة، أو نص فارغ. مطلوب مع job"},
        "due": {**TEXT, "description": "تاريخ التسليم أو الاستحقاق YYYY-MM-DD، أو نص فارغ"},
        "new_customer": {"type": "boolean",
                         "description": "true فقط إذا صرّح المسؤول أنه زبون جديد أو أكّد ذلك"},
    }),
    tool("set_balance", "يصحّح رصيد زبون مسجّل بعد طلب صريح من المسؤول.", {
        "name": TEXT,
        "current_balance": {"type": "integer", "description": "الرصيد المسجّل الآن في البيانات"},
        "new_balance": {"type": "integer", "description": "الرصيد الصحيح"},
        "reason": TEXT,
    }),
    tool("add_product", "يضيف صنفًا جديدًا إلى المنيو.", {
        "name": TEXT,
        "unit": {**TEXT, "description": "وحدة البيع، مثل قطعة أو متر مربع"},
        "price": {"type": "integer", "description": "السعر بالشيكل للوحدة"},
    }),
    tool("save_note", "يحفظ معلومة عامة لا تناسب الأدوات الأخرى.", {
        "subject": {**TEXT, "description": "الاسم أو الموضوع باختصار"},
        "text": TEXT,
    }),
]


class AssistantUnavailable(Exception):
    pass


@lru_cache(maxsize=1)
def claude_client(api_key):
    import anthropic

    return anthropic.Anthropic(api_key=api_key, timeout=45.0, max_retries=1)


def clean(value, low, high, label):
    value = " ".join(value.split())
    if not low <= len(value) <= high:
        raise ValueError(f"{label}: النص ناقص أو طويل جدًا.")
    return value


def check_amount(value, low=1):
    if type(value) is not int or not low <= value <= 100_000_000:
        raise ValueError("المبلغ غير صالح.")
    return value


class Session:
    """Validated writes for one WhatsApp message."""

    def __init__(self, ledger, event_key, sender, day, normalize, match):
        self.ledger = ledger
        self.event_key = event_key
        self.sender = sender
        self.day = day
        self.normalize = normalize
        self.match = match
        self.saved = []

    def key(self, *operation):
        # The same operation in a redelivered message maps to the same row.
        digest = hashlib.sha256(json.dumps(operation, ensure_ascii=False).encode()).hexdigest()
        return f"{self.event_key}-{digest[:12]}"

    def confirm(self, line):
        if line not in self.saved:
            self.saved.append(line)
        return "حُفظ. التأكيد الذي سيظهر للمسؤول: " + line

    def write(self, entry):
        self.ledger.append(entry)
        result = project(self.ledger.read(), self.normalize)["results"].get(entry.key)
        if result is None:
            raise ValueError("لم يظهر السجل بعد الحفظ. أخبر المسؤول أن الحفظ غير مؤكد.")
        return self.confirm(describe(entry, result))

    def save_record(self, kind, name, amount, detail, due, new_customer):
        name = clean(name, 2, 120, "الاسم")
        detail = clean(detail, 1 if kind == "job" else 0, 500, "التفاصيل")
        if kind == "customer":
            amount = 0
        else:
            check_amount(amount)
        if due:
            try:
                due = date.fromisoformat(due).isoformat()
            except ValueError as error:
                raise ValueError("اكتب التاريخ بصيغة سنة-شهر-يوم.") from error
        view = project(self.ledger.read(), self.normalize)
        existing = view["balances"].get(self.normalize(name)) if kind in CUSTOMER_KINDS else None
        if existing:
            name = existing[0]
        entry = Entry(self.key(kind, self.normalize(name), amount, detail, due), self.day,
                      kind, name, amount, detail, due, self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        if existing and (new_customer or kind == "customer"):
            raise ValueError(f"{name} مسجّل مسبقًا والرصيد المتبقي {existing[1]} شيكل. لم يُحفظ شيء. "
                             "اسأل: هل المبلغ دين إضافي أم وصف للرصيد نفسه؟")
        if kind in CUSTOMER_KINDS and not existing:
            names = [item[0] for item in view["balances"].values()]
            close = self.match(self.normalize(name), names)
            if close:
                raise ValueError(f"يوجد اسم قريب مسجّل: {'، '.join(close)}. لم يُحفظ شيء. "
                                 "اسأل أيهما المقصود، واطلب اسمًا يميّز الزبون الجديد.")
            if not new_customer:
                raise ValueError(f"«{name}» غير مسجّل. لم يُحفظ شيء. اسأل هل هو زبون جديد.")
        return self.write(entry)

    def set_balance(self, name, current_balance, new_balance, reason):
        check_amount(new_balance, 0)
        reason = clean(reason, 2, 500, "السبب")
        view = project(self.ledger.read(), self.normalize)
        existing = view["balances"].get(self.normalize(name))
        if not existing:
            raise ValueError("الاسم غير مسجّل. لم يتغير شيء.")
        entry = Entry(self.key("adjustment", self.normalize(name), new_balance), self.day,
                      "adjustment", existing[0], new_balance, reason, "", self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        if existing[1] != current_balance:
            raise ValueError(f"الرصيد المسجّل الآن {existing[1]} شيكل. لم يتغير شيء.")
        return self.write(entry)

    def add_product(self, name, unit, price):
        name = clean(name, 2, 120, "الاسم")
        unit = clean(unit, 1, 45, "الوحدة")
        check_amount(price)
        line = f"{name} في المنيو بسعر {price:,} ₪ لكل {unit}، بدون تركيب."
        for row in self.ledger.menu():
            if len(row) >= 3 and self.normalize(str(row[0])) == self.normalize(name):
                if self.normalize(str(row[1])) == self.normalize(unit) and row[2] == price:
                    return self.confirm(line)
                raise ValueError(f"{row[0]} موجود في المنيو: {row[2]} شيكل لكل {row[1]}. لم يتغير شيء.")
        self.ledger.append_product(name, unit, price)
        return self.confirm(line)

    def save_note(self, subject, text):
        subject = clean(subject, 2, 120, "الموضوع")
        text = clean(text, 2, 1000, "الملاحظة")
        entry = Entry(self.key("note", subject, text), self.day, "note", subject, 0, text, "", self.sender)
        view = project(self.ledger.read(), self.normalize)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        return self.write(entry)

    def run(self, block):
        handlers = {"save_record": self.save_record, "set_balance": self.set_balance,
                    "add_product": self.add_product, "save_note": self.save_note}
        try:
            content, failed = handlers[block.name](**block.input), False
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            content, failed = str(error) or "طلب غير صالح.", True
        return {"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": failed}


def table(rows):
    return "\n".join(" | ".join(str(cell) for cell in row) for row in rows if row) or "لا يوجد"


def snapshot(ledger, entries, view, now, payables):
    """Shop data for one answer. All allowed senders may see all of it, salaries included."""
    moves = [entry for entry in entries if entry.kind != "opening"]
    heading = "الحركات المسجّلة"
    if len(moves) > RECENT_ENTRIES:
        heading += f" (آخر {RECENT_ENTRIES} من أصل {len(moves)}؛ الأقدم غير معروض)"
    balances = list(view["balances"].values())
    return "\n\n".join((
        f"بيانات المطبعة\nالوقت الآن: {now:%Y-%m-%d %H:%M}",
        "أرصدة الزبائن المتبقية بالشيكل:\n" + table(balances),
        f"إجمالي ديون الزبائن: {sum(balance for _, balance in balances)}\n"
        f"إجمالي المقبوضات المسجّلة: {sum(entry.amount for entry in view['receipts'])}",
        f"{heading} — التاريخ | النوع | الاسم | المبلغ | التفاصيل | التسليم:\n" + table(
            (entry.day, KIND_NAMES.get(entry.kind, entry.kind), entry.name, entry.amount,
             entry.detail, entry.due) for entry in moves[-RECENT_ENTRIES:]),
        "المنيو — الصنف | الوحدة | السعر | التوصيل | خيارات التوصيل | التركيب:\n" + table(ledger.menu()),
        "المخزون:\n" + table(ledger.inventory()),
        "العمال والرواتب:\n" + table(ledger.payroll()),
        "الأرصدة البنكية:\n" + table(ledger.bank()),
        "الدفعات المستحقة على المطبعة للموردين:\n" + payables,
    ))


def ask_claude(client, session, system, messages):
    """Run the tool loop and return Claude's final text."""
    for _ in range(MAX_TURNS):
        try:
            response = client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                output_config={"effort": "medium"},
                system=system,
                tools=TOOLS,
                messages=messages,
            )
        except Exception as error:  # Any API or SDK failure falls back to the fixed replies.
            print(f"Claude request failed ({type(error).__name__}, "
                  f"status {getattr(error, 'status_code', 'none')})", file=sys.stderr, flush=True)
            raise AssistantUnavailable from error
        if response.stop_reason == "end_turn":
            return "\n".join(block.text for block in response.content if block.type == "text").strip()
        if response.stop_reason != "tool_use":
            print(f"Claude stopped early ({response.stop_reason})", file=sys.stderr, flush=True)
            raise AssistantUnavailable
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": [
            session.run(block) for block in response.content if block.type == "tool_use"]})
    raise AssistantUnavailable


def respond(client, ledger, text, event_key, sender, now, history, payables, normalize, match):
    """Answer one message. Raises AssistantUnavailable only when nothing was saved for it."""
    entries = ledger.read()
    view = project(entries, normalize)
    session = Session(ledger, event_key, sender, now.date().isoformat(), normalize, match)
    earlier = [describe(entry, view["results"][entry.key])
               for entry in entries if entry.key.startswith(event_key + "-")]
    data = snapshot(ledger, entries, view, now, payables)
    if earlier:
        data += "\n\nحُفظ من الرسالة الأخيرة نفسها في محاولة سابقة، فلا تحفظه مجددًا:\n" + "\n".join(earlier)
    messages = []
    for question, answer in history[-HISTORY_MESSAGES:]:
        messages += [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
    messages.append({"role": "user", "content": text})
    system = [{"type": "text", "text": RULES}, {"type": "text", "text": data}]
    try:
        answer = ask_claude(client, session, system, messages)
    except AssistantUnavailable:
        if not earlier and not session.saved:
            raise
        answer = "تعذّر إكمال الرد. إذا احتوت الرسالة على شيء آخر فأرسله من جديد."
    lines = earlier + [line for line in session.saved if line not in earlier]
    if lines and answer.strip(" .") == "تم":
        answer = ""
    reply = "\n\n".join(part for part in ("\n".join(lines), answer) if part)
    if not reply:
        raise AssistantUnavailable
    if len(reply) > REPLY_LIMIT:
        reply = reply[:REPLY_LIMIT].rsplit("\n", 1)[0] + "\n… الرد طويل. اطلب جزءًا محددًا."
    return reply
