"""Free-form WhatsApp conversation over the print-shop ledger, answered by Claude.

Claude decides what the message means. Every write goes through the checks in
Session, and the confirmation lines for saved data are produced here, not by the model.
"""

import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from ledger import (COLLECTORS, WAGE, STOCK_BUY, OTHER_COST, purse_entry, purse_total, payment_text, collector_name, reminder_parts, deal_entry, deal_parts, free, order_work, JOB_STATUSES, LATER, REPAIR, SHOP, Entry, describe, job_line, open_jobs, order_entries, parse_phone, project, expense_entry, on_holiday, away_text, quick_entry, sale_date_entry, sale_entry, sale_paid_entry, sales_total, task_parts)
from orders import (ALLOWED_SENDERS, approve_entries, deal_holder, hand_deal, confirm_taken, edit_entries, freeze_entries, collection_list, designer_names, find_order, find_staff, pending, new_task, refusal, staff_phones,
                    task_numbers, transfer_entry)

MODEL = "claude-opus-5-6"
MAX_TURNS = 6
HISTORY_MESSAGES = 12
RECENT_ENTRIES = 150
REPLY_LIMIT = 4000
CUSTOMER_KINDS = {"customer", "debt", "receipt", "check", "order"}
KIND_NAMES = {
    "customer": "زبون جديد", "debt": "دين", "receipt": "مقبوض", "check": "شيك مستلم",
    "job": "شغل قديم بلا رقم", "order": "طلب (رقم | التفاصيل)", "price": "سعر", "note": "ملاحظة", "design": "ملف تصميم رُفع في الموقع (رمز الطلب | رمز الملف | اسم الملف)", "adjustment": "تصحيح رصيد", "status": "حالة شغل", "stock": "تعديل مخزون", "stock_edited": "تعديل اسم صنف في المخزون", "promise": "موعد دفع (التفاصيل: سبب التأخير)", "phone": "رقم هاتف",
    "task": "شغل بلا طلب (رقم | الوصف)", "task_done": "شغل بلا طلب خلص", "task_moved": "شغل صار بطاقة طلب", "handler": "تحويل طلب إلى مسؤول", "frozen": "تجميد طلب", "unfrozen": "إرجاع طلب مجمّد إلى العمل", "reschedule": "موعد تسليم جديد", "edited": "تعديل طلب (رقم | الزبون الآن | الشغل الآن؛ والمبلغ والتاريخ هما السعر والموعد بعد التعديل)",
    "sale": "بيع سريع (ماذا بِيع | طريقة الدفع)", "sale_due": "بيع سريع لم يُدفع بعد", "sale_paid": "استلام ثمن بيع سريع", "received": "تأكيد أن مبلغ دفعة صار عند مسؤول القبض", "pay_later": "طلب منتهٍ نُقل إلى بانتظار الدفع", "pay_review": "طلب رجع إلى انتظار موافقة مسؤول القبض", "receipt_void": "حذف دفعة لم تُستلم، ورجع المبلغ على الزبون (رمز الدفعة | عن ماذا)", "purse_in": "بيع سريع انتقل كاشه من الصندوق الصغير إلى مسؤول القبض", "not_received": "مسؤول القبض لم يستلم مبلغ الدفعة بعد", "purse_out": "خصم من المال الذي مع مسؤول القبض (النوع | لمن أو ماذا)", "purse_count": "تصحيح المال الذي مع مسؤول القبض", "purse_void": "إلغاء خصم سُجّل بالخطأ", "sale_date": "موعد دفع بيع سريع", "deal": "صفقة محتملة (رقم | هاتف | العرض)", "deal_edited": "تعديل صفقة محتملة", "deal_holder": "المسؤول عن صفقة محتملة (رقم | الاسم)", "deal_approved": "موافقة على صفقة محتملة", "deal_dropped": "صفقة محتملة لم تتم", "sale_edited": "تعديل بيع سريع لم يُدفع بعد", "sale_moved": "تحويل شغل سريع", "sale_done": "شغل سريع خلص", "sale_void": "إلغاء بيع سريع سُجّل بالخطأ", "cash_out": "مصروف من الصندوق الصغير", "cash_void": "إلغاء مصروف سُجّل بالخطأ", "cash_count": "تصحيح مبلغ الصندوق الصغير", "cash_main": "نقل من الصندوق الصغير إلى الصندوق الرئيسي", "quiet": "إجازة: لا رسائل حتى التاريخ", "attended": "حضور عامل (من | إلى، أو حضر، أو لم يحضر؛ والتاريخ يوم العمل)", "hired": "عامل جديد",
    "historical_receipt": "مقبوض سابق (محسوب في الرصيد الافتتاحي)",
}

RULES = """أنت مساعد «مطبعة السلام» على واتساب. تتحدث مع أحد المسؤولين المصرّح لهم، وترد بالعربية البسيطة وباختصار يناسب واتساب، بلا جداول ولا تنسيق Markdown. خاطبهم بصيغة محايدة.

الإجابة عن الأسئلة:
- أجب من «بيانات المطبعة» أدناه ومن المحادثة فقط. لا تخمّن اسمًا أو مبلغًا أو تاريخًا. إذا كانت المعلومة غير موجودة فقل ذلك بوضوح.
- إذا كان الاسم غير مطابق ويوجد اسم قريب، فاذكر القريب واسأل إن كان هو المقصود.
- للمسؤولين صلاحية كاملة على كل البيانات، ومنها الرواتب والأرصدة البنكية. الخانة الفارغة تعني أن المعلومة غير مسجّلة.
- «قبضة» العامل أو معاشه تعني راتبه.

حفظ البيانات:
- كل معلومة جديدة عن المطبعة يرسلها المسؤول احفظها فورًا بالأداة المناسبة، دون طلب إذن، ما دامت واضحة. إذا احتوت الرسالة على عدة معلومات فاحفظها كلها.
- السؤال ليس معلومة للحفظ. «فلان دفع 100؟» سؤال، و«فلان دفع 100» معلومة.
- save_record للزبائن والديون والمقبوضات والشيكات المستلمة والأسعار. open_order لفتح بطاقة طلب شغل جديد. add_product لصنف جديد في المنيو. set_job_status لنقل الطلب بين المراحل. update_stock لكمية المخزون: وصول كمية أو استهلاكها أو تصحيح العدد أو صنف جديد. set_balance لتصحيح رصيد خاطئ فقط. set_payment_date لموعد وعد به زبون عليه دين، مع سبب التأخير إن ذُكر. save_note لأي معلومة أخرى مفيدة، مثل توضيح أن اسمين لجهة واحدة.
- كل شغل جديد لزبون هو طلب له رقم: افتحه بـ open_order. سعر الطلب يُضاف تلقائيًا إلى رصيد الزبون والعربون يُخصم، فلا تسجّلهما مرة أخرى كدين أو مقبوض. إذا لم يُذكر السعر فاسأل عنه قبل الفتح.
- شغل بلا سعر هو أيضًا طلب له رقم: افتحه بـ open_free_order. التصليح أو التعديل لشغل سابق لزبون: repair=true واسم الزبون، ويذهب إلى التنفيذ. شغل للمطبعة نفسها، مثل تصميم باب المطبعة: repair=false والاسم «المطبعة»، ويبدأ عند المصمم. لا يتغير حساب أحد، ولا تسأل عن السعر. إذا كان شغلًا جديدًا لزبون ولم يُذكر سعره فهو ليس من هذا النوع، فاسأل عن السعر. add_task فقط لمهمة ليست تصليحًا ولا تصميمًا ولا إنتاجًا، مثل شراء مواد، وعند انتهائها finish_task. لا تحفظ شغلًا مطلوبًا كملاحظة. قائمة الشغل تعني الطلبات المفتوحة وهذه المهام معًا.
- البيع السريع: شغل صغير خلص ودُفع كله في الحال، مثل «بعت كروت ب 80 كاش» أو «زبون سريع طباعة 50». سجّله بـ record_sale، ولا تفتح له طلبًا ولا زبونًا ولا تسجّله كمقبوض، ولا تسأل عن الاسم. إذا خلص الشغل ولم يدفع الزبون شيئًا بعد فهو record_sale بطريقة «لم يدفع بعد» مع اسم الزبون وموعد الدفع إن ذُكر، ولا يُحسب في المبيعات حتى يُستلم المبلغ. عندما يدفع زبون مذكور في قائمة «بيع سريع لم يُدفع بعد» استعمل collect_sale وليس مقبوضًا؛ وإذا كان عليه أيضًا دين ولم يتضح عن ماذا دفع فاسأل. شغل سريع لم يخلص بعد: record_sale بطريقة «لم يدفع بعد» مع holder، وهو من عنده الشغل. لتحويله إلى شخص آخر أو لتسجيل أنه خلص update_quick_job، والنظام يرسل الإشعار وحده. إذا دفع جزءًا فقط فهو طلب عادي. إلغاء بيع سُجّل بالخطأ يكون من صفحة الطلبات السريعة في الموقع فقط.
- الصندوق الصغير (קופה קטנה) هو الكاش الموجود في المطبعة: يدخله البيع السريع المدفوع كاش في الحال وحده، دون التحويل ودفعات الطلبات. والبيع السريع الذي كان بانتظار الدفع يدخل كاشه المال الذي مع مسؤول القبض الذي استلمه. ما يُصرف منه لحاجات المكتب، مثل «أخذنا 30 من الصندوق للقهوة»، سجّله بـ record_expense. مصروف لم يُذكر أنه من الصندوق ولا أنه لحاجات المكتب الصغيرة: اسأل من أين دُفع. نقل مبلغ منه إلى الصندوق الرئيسي (קופה ראשית): record_expense مع to_main=true. تصحيح مبلغ الصندوق يكون من صفحة الطلبات السريعة في الموقع فقط.
- من سُجّل في إجازة لا تُرسل إليه رسائل حتى تنتهي. ومثله من هو متوقف عن العمل. تسجيل الإجازة أو التوقيف أو الإرجاع إلى العمل يكون من صفحة العمال في الموقع فقط.
- كل طلب جديد يبدأ عند المصمم، والنظام يرسل له التفاصيل وحده، ويرسل للزبون الجديد مع أول طلب ترحيبًا بأن العمل بدأ إذا كان رقمه مسجّلًا، فلا ترسل ذلك بنفسك. عند «جاهز» يرسل النظام للزبون أن طلبه جاهز والمبلغ المتفق عليه. الزبائن المسجّلون قبل 27/12/2026 لا تصلهم رسائل تلقائية. احفظ رقم هاتف الزبون بـ save_phone إن ذُكر، قبل تغيير الحالة.
- مراحل الطلب: تصميم (عند المصمم)، ثم طباعة، أو تحضير إذا كان الشغل قارمة أو يحتاج تجهيزًا، ثم تركيب (بانتظار التركيب عند الزبون)، ثم تم التسليم (ومنه تم التركيب). «تنفيذ» عند العمال بدون تحديد طباعة أو تحضير. «جاهز» فقط لشغل يستلمه الزبون بنفسه. الطلب يُغلق وحده عندما يُسلَّم ويُدفع كاملًا. «ملغي» فقط عند طلب الإلغاء صراحة. إيقاف الشغل مؤقتًا على طلب ليس إلغاء ولا مرحلة: freeze_order، ويبقى حساب الزبون كما هو، وبه أيضًا يرجع الطلب إلى العمل. اكتب السبب إن ذُكر، ولا تؤخر التجميد للسؤال عنه. النظام يخبر من عنده الطلب وحده.
- كل طلب يتابعه شخص حتى يُدفع كل المبلغ. لتحويله إلى شخص آخر transfer_order، ولتغيير موعد التسليم set_delivery_date. «الطلب مغلق» تعني أنه سُلّم ودُفع كاملًا: سجّل الباقي كمقبوض عليه ثم «تم التسليم». وإذا دفع الزبون كل الباقي وكان الطلب بعد مرحلة التصميم فسجّل المقبوض ثم «تم التسليم» أيضًا.
- صفقة محتملة: عرض أو استفسار لم يُتفق عليه بعد، مثل «فلان سأل عن قارمة» أو «سجّل عرضًا لفلان». سجّله بـ save_deal، ولا تفتح له طلبًا ولا زبونًا ولا دينًا، ولا تسأل عن السعر إن لم يُذكر. عندما يقول المسؤول إن الصفقة تمت أو وافق عليها: approve_deal، فتصير طلبًا في التصميم؛ والسعر المتفق عليه لازم. إذا لم تتم: drop_deal. لجعلها في مسؤولية أحد المسؤولين حتى يتابعها ويوافق عليها: assign_deal، وتصل إليه رسالة. تعديل صفقة يكون من صفحة «صفقات محتملة» في الموقع.
- لتصحيح معلومات طلب موجود (اسم الزبون أو الهاتف أو تفاصيل الشغل أو السعر) edit_order، ولا تفتح طلبًا جديدًا ولا تعدّل الرصيد: حساب الزبون يتغير وحده مع السعر. إذا قيل «أضف كذا» فاكتب التفاصيل كاملة: القديمة مع الإضافة.
- إذا كانت الدفعة عن طلب محدد فضع رقمه في order_number، وطريقة الدفع إن ذُكرت (نقدا، تحويل بنكي) في detail. إذا كان على الزبون أكثر من طلب غير مدفوع ولم يتضح أيها المقصود فاسأل.
- كل الدفعات تنتهي عند مسؤولي القبض المذكورين في البيانات. دفعة سجّلها غيرهم تبقى في قائمة «دفعات بانتظار تأكيد الاستلام»، ولا يُغلق طلبها حتى يؤكد أحدهم أن المبلغ عنده: عندما يقول أحدهم ذلك استعمل confirm_payment، ولا تسجّل مقبوضًا ثانيًا. ما يسجّلونه بأنفسهم لا يحتاج تأكيدًا.
- إذا قال أحد مسؤولي القبض إنه دفع من المال الذي معه قبضة لعامل، أو اشترى موادّ للمخزون: spend_held_money. هذا غير الصندوق الصغير؛ إذا لم يتضح من أين دُفع فاسأل. إذا كان المبلغ أكثر مما معه فسجّله أيضًا: يصير مجموعه سالبًا، أي أنه دفع من جيبه، وتغطيه الدفعات القادمة. شراء مواد لا يغيّر كمية المخزون: استعمل معه update_stock إذا ذُكرت الكمية.
- المبالغ بالشيكل وبأعداد صحيحة. النقطة أو الفاصلة قبل ثلاثة أرقام فاصل آلاف: 22.400 تعني 22400. إذا كان المبلغ غامضًا أو فيه أغورات فاسأل قبل الحفظ.
- إذا كان الاسم غير مسجّل، فلا تضع new_customer=true إلا إذا قال المسؤول إنه زبون جديد أو أكّد ذلك. غير ذلك اسأل أولًا.
- «باقي عليه كذا» لزبون مسجّل يصف رصيده وليس دينًا إضافيًا. قارنه بالرصيد، وإذا اختلف فاسأل هل هو دين إضافي أم تصحيح.
- لا تستخدم set_balance إلا إذا طلب المسؤول التصحيح صراحة وذكر الرصيد الصحيح.
- في المخزون: «وصل» أو «ضيف» تعني add، و«استعملنا» أو «خلص» أو «بعنا» تعني remove، و«صار عندي» أو «تصحيح» أو «العدد الصحيح» تعني set. إذا لم يتضح هل العدد إضافة أم المجموع الموجود فاسأل. إذا كان للصنف أكثر من مقاس ولم يُذكر المقاس فاسأل أيها المقصود.
- إذا رفضت الأداة الحفظ فاشرح السبب واسأل عما ينقص.
- لا تقل إنك حفظت شيئًا إلا إذا نجحت الأداة. النظام يضيف سطر تأكيد لكل ما حُفظ قبل ردك، فلا تكرّر التأكيد. إذا لم يبقَ ما تقوله بعد الحفظ فاكتب فقط: تم.
- send_message ترسل رسالة واتساب الآن إلى شخص رقمه مسجّل. استخدمها فقط إذا طلب المسؤول صراحة في رسالته الأخيرة إرسال شيء إلى شخص محدد. انقل ما طلبه بأمانة ولا تضف مبلغًا أو موعدًا أو وعدًا لم يذكره. إذا كان المستلم زبونًا ولم يكتب المسؤول نص الرسالة، فاعرض النص عليه أولًا وأرسله بعد موافقته.
- موقع متابعة الطلبات له رابط شخصي: يصل لمن يكتب على واتساب كلمة «الموقع» وحدها.
- التذكير بوقت محدد: «ذكّرني بكرا الساعة 8 بكذا» أو «ابعت لي رسالة الصبح». وكذلك المذكرة الشخصية: «سجّل لي مذكرة» أو «لا تخليني أنسى». احفظها بـ set_reminder: تبقى مكتوبة في صفحة «مذكراتي» عند صاحبها وحده حتى يشطبها، وتصله رسالة واتساب في وقتها، بين 7:00 و21:50. إذا لم يُذكر يوم فهو غدًا، وإذا لم تُذكر ساعة فهي 08:00، ولا تسأل عنهما. لتغيير موعد مذكرة موجودة أو نصها، أو للتذكير بها مرة أخرى، أعطِ رقمها. التذكير للمرسل نفسه، إلا إذا طُلب أن يصل إلى شخص آخر من المطبعة. لا تضف معه مهمة إلى قائمة الشغل إلا إذا طُلب ذلك. إذا خلصت المذكرة أو أُلغيت: cancel_reminder. المذكرات خاصة: عندك مذكرات المرسل فقط، وما طلب هو تذكير غيره به. لا يرسل النظام تذكيرًا متكررًا كل يوم.
- لا يمكنك حذف سجل، ولا تغيير الموقع أو البرنامج نفسه. لا تَعِد بذلك."""


def tool(name, description, properties):
    return {
        "name": name, "description": description, "strict": True,
        "input_schema": {"type": "object", "properties": properties,
                         "required": list(properties), "additionalProperties": False},
    }


TEXT = {"type": "string"}
TOOLS = [
    tool("save_record", "يحفظ حركة واحدة في سجل المطبعة.", {
        "kind": {"type": "string", "enum": ["customer", "debt", "receipt", "check", "price"],
                 "description": "customer زبون بلا مبلغ، debt دين على زبون، receipt مبلغ دفعه زبون، "
                                "check شيك مستلم، price سعر بند"},
        "name": {**TEXT, "description": "اسم الزبون الكامل كما هو مسجّل، أو اسم البند للسعر"},
        "amount": {"type": "integer", "description": "المبلغ بالشيكل، أو 0 مع customer"},
        "detail": {**TEXT, "description": "تفاصيل الحركة، أو نص فارغ"},
        "due": {**TEXT, "description": "تاريخ الاستحقاق YYYY-MM-DD، أو نص فارغ"},
        "new_customer": {"type": "boolean",
                         "description": "true فقط إذا صرّح المسؤول أنه زبون جديد أو أكّد ذلك"},
        "order_number": {"type": "integer",
                         "description": "مع receipt: رقم الطلب الذي دُفع عنه، أو 0. ومع غيره 0"},
    }),
    tool("record_sale", "يسجّل بيعًا سريعًا: شغل خلص ودُفع كله الآن، أو لم يُدفع منه شيء بعد. لا يفتح طلبًا ولا يغيّر أي رصيد.", {
        "work": {**TEXT, "description": "ماذا بِيع باختصار"},
        "amount": {"type": "integer", "description": "السعر بالشيكل"},
        "method": {"type": "string", "enum": ["كاش", "تحويل", LATER], "description": "كاش إذا لم تُذكر الطريقة"},
        "name": {**TEXT, "description": "اسم الزبون إن ذُكر، أو نص فارغ. لازم إذا لم يدفع بعد"},
        "due": {**TEXT, "description": "موعد الدفع YYYY-MM-DD إذا لم يدفع بعد وذُكر موعد، أو نص فارغ"},
        "holder": {**TEXT, "description": "من عنده الشغل إذا لم يخلص بعد ولم يُدفع، أو نص فارغ إذا خلص"},
    }),
    tool("update_quick_job", "يحوّل شغلًا سريعًا مفتوحًا إلى شخص آخر، أو يسجّل أنه خلص.", {
        "name": {**TEXT, "description": "اسم الزبون كما في قائمة الشغل السريع المفتوح"},
        "amount": {"type": "integer", "description": "مبلغ هذا الشغل كما في القائمة"},
        "person": {**TEXT, "description": "من يستلم الشغل، أو نص فارغ إذا خلص الشغل"},
    }),
    tool("collect_sale", "يسجّل استلام ثمن بيع سريع كان بانتظار الدفع، ويغلقه.", {
        "name": {**TEXT, "description": "اسم الزبون كما في قائمة البيع السريع الذي لم يُدفع"},
        "price": {"type": "integer", "description": "سعر هذا البيع كما في القائمة"},
        "amount": {"type": "integer", "description": "المبلغ المستلم بالشيكل. أقل من السعر فقط إذا قيل إن الباقي خصم أو إن البيع أُغلق بهذا المبلغ؛ وإلا فاسأل"},
        "method": {"type": "string", "enum": ["كاش", "تحويل"], "description": "كاش إذا لم تُذكر الطريقة"},
    }),
    tool("confirm_payment", "يؤكد أن مبلغ دفعة سجّلها شخص آخر صار عند أحد مسؤولي القبض. متاح لهم وحدهم.", {
        "name": {**TEXT, "description": "اسم الزبون كما في قائمة الدفعات بانتظار تأكيد الاستلام"},
        "amount": {"type": "integer", "description": "المبلغ كما في القائمة"},
    }),
    tool("spend_held_money", "يخصم مبلغًا من المال الذي مع المرسل من دفعات الزبائن. متاح لمسؤولي القبض وحدهم.", {
        "what": {"type": "string", "enum": [WAGE, STOCK_BUY, OTHER_COST]},
        "about": {**TEXT, "description": "مع قبضة عامل: اسم العامل كما هو مسجّل. وإلا: ماذا اشتُري أو على ماذا صُرف"},
        "amount": {"type": "integer", "description": "المبلغ بالشيكل"},
    }),
    tool("record_expense", "يسجّل مبلغًا صُرف من الصندوق الصغير لحاجات المكتب.", {
        "reason": {**TEXT, "description": "لماذا صُرف باختصار، أو نص فارغ مع to_main"},
        "amount": {"type": "integer", "description": "المبلغ بالشيكل"},
        "to_main": {"type": "boolean", "description": "true فقط إذا نُقل المبلغ إلى الصندوق الرئيسي ولم يُصرف"},
    }),
    tool("open_order", "يفتح بطاقة طلب شغل جديد ويضيف سعره إلى رصيد الزبون.", {
        "name": {**TEXT, "description": "اسم الزبون الكامل كما هو مسجّل"},
        "work": {**TEXT, "description": "وصف الشغل: النوع والمقاس والكمية"},
        "price": {"type": "integer", "description": "السعر الكامل بالشيكل"},
        "deposit": {"type": "integer", "description": "العربون المقبوض الآن، أو 0"},
        "due": {**TEXT, "description": "موعد التسليم YYYY-MM-DD، أو نص فارغ"},
        "new_customer": {"type": "boolean",
                         "description": "true فقط إذا صرّح المسؤول أنه زبون جديد أو أكّد ذلك"},
    }),
    tool("save_deal", "يسجّل صفقة محتملة: عرضًا لم يُتفق عليه بعد. لا يفتح طلبًا ولا يغيّر حسابًا.", {
        "name": {**TEXT, "description": "اسم صاحب العرض"},
        "phone": {**TEXT, "description": "رقم هاتفه، أو نص فارغ"},
        "work": {**TEXT, "description": "ماذا يريد: النوع والمقاس والكمية"},
        "price": {"type": "integer", "description": "السعر المعروض، أو 0 إذا لم يُذكر"},
        "day": {**TEXT, "description": "موعد المتابعة معه YYYY-MM-DD، أو نص فارغ"},
    }),
    tool("approve_deal", "يحوّل صفقة محتملة تمت الموافقة عليها إلى طلب في مرحلة التصميم، ويضيف سعرها إلى حساب الزبون.", {
        "number": {"type": "integer", "description": "رقم الصفقة في قائمة الصفقات المحتملة"},
        "price": {"type": "integer", "description": "السعر المتفق عليه، أو 0 لاستعمال السعر المسجّل في الصفقة"},
        "deposit": {"type": "integer", "description": "العربون المقبوض الآن، أو 0"},
        "due": {**TEXT, "description": "موعد التسليم YYYY-MM-DD، أو نص فارغ"},
    }),
    tool("assign_deal", "يجعل صفقة محتملة في مسؤولية أحد المسؤولين، ليتابعها ويوافق عليها. تصل إليه رسالة.", {
        "number": {"type": "integer", "description": "رقم الصفقة"}, "person": {**TEXT, "description": "اسم المسؤول"}}),
    tool("drop_deal", "يُخرج من القائمة صفقة محتملة لم تتم.", {"number": {"type": "integer", "description": "رقم الصفقة"}}),
    tool("open_free_order", "يفتح بطاقة طلب بلا سعر: تصليح لزبون، أو شغل للمطبعة نفسها. لا يغيّر أي رصيد.", {
        "name": {**TEXT, "description": "اسم الزبون الكامل كما هو مسجّل، أو «المطبعة» لشغل المطبعة نفسها"},
        "work": {**TEXT, "description": "وصف الشغل، ومن سيعمله إن ذُكر"},
        "repair": {"type": "boolean", "description": "true لتصليح أو تعديل شغل سابق لزبون"},
        "due": {**TEXT, "description": "الموعد YYYY-MM-DD، أو نص فارغ"},
        "new_customer": {"type": "boolean",
                         "description": "true فقط إذا صرّح المسؤول أنه زبون جديد أو أكّد ذلك"},
    }),
    tool("set_job_status", "ينقل طلبًا مسجّلًا إلى مرحلة أخرى.", {
        "order_number": {"type": "integer", "description": "رقم الطلب، أو 0 لشغل قديم بلا رقم"},
        "name": {**TEXT, "description": "اسم الزبون كما هو مسجّل"},
        "job_detail": {**TEXT, "description": "لشغل قديم بلا رقم: تفاصيله كما هي مسجّلة حرفيًا. غير ذلك نص فارغ"},
        "status": {"type": "string", "enum": list(JOB_STATUSES)},
    }),
    tool("transfer_order", "ينقل متابعة طلب مفتوح إلى المصمم أو أحد المسؤولين أو عامل مسجّل رقمه (مثل من يصنع القوارم ويركّبها) حتى الدفع، والنظام يرسل له التفاصيل. العامل لا يرى الأسعار، وعندما ينهي الشغل ينتقل قبض المبلغ إلى مدير العمال. لا تتغير المرحلة، إلا أن طلبًا في التصميم يصير في التنفيذ عند نقله لغير المصمم.", {
        "order_number": {"type": "integer"},
        "person": {**TEXT, "description": "اسم من سيتابع الطلب، بالعربية"},
    }),
    tool("freeze_order", "يجمّد طلبًا: يتوقف الشغل عليه مؤقتًا دون إلغائه ودون تغيير حساب الزبون، أو يرجعه إلى العمل في المرحلة نفسها.", {
        "order_number": {"type": "integer"},
        "freeze": {"type": "boolean", "description": "true للتجميد، false للإرجاع إلى العمل"},
        "reason": {**TEXT, "description": "سبب التجميد إن ذُكر، مثل: الزبون أوقف العمل، أو لم يدفع العربون. غير ذلك نص فارغ"},
    }),
    tool("edit_order", "يعدّل معلومات طلب موجود. ما لا يتغير يُترك نصًا فارغًا، والسعر 0. النظام يخبر من عنده الطلب وحده.", {
        "order_number": {"type": "integer"},
        "name": {**TEXT, "description": "اسم الزبون الصحيح، أو نص فارغ"},
        "phone": {**TEXT, "description": "رقم هاتف الزبون، أو نص فارغ"},
        "work": {**TEXT, "description": "تفاصيل الشغل كاملة بعد التعديل، أو نص فارغ"},
        "price": {"type": "integer", "description": "السعر الكامل الجديد، أو 0 إذا لم يتغير"},
        "day": {**TEXT, "description": "موعد التسليم الجديد YYYY-MM-DD، أو نص فارغ"},
    }),
    tool("set_delivery_date", "يغيّر موعد تسليم طلب مفتوح.", {
        "order_number": {"type": "integer"},
        "day": {**TEXT, "description": "YYYY-MM-DD"},
    }),
    tool("save_phone", "يحفظ رقم هاتف زبون مسجّل أو عامل، ويحل محل رقمه السابق.", {
        "name": {**TEXT, "description": "الاسم كما هو مسجّل"},
        "phone": {**TEXT, "description": "رقم الهاتف كما كتبه المسؤول"},
    }),
    tool("set_payment_date", "يسجّل الموعد الذي سيدفع فيه زبون دينه أو ثمن بيع سريع لم يُدفع بعد، ويحل محل الموعد السابق.", {
        "name": {**TEXT, "description": "اسم الزبون كما هو مسجّل"},
        "day": {**TEXT, "description": "موعد الدفع YYYY-MM-DD"},
        "reason": {**TEXT, "description": "سبب التأخير، أو نص فارغ"},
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
    tool("update_stock", "يعدّل كمية صنف في مخزون المطبعة أو يضيف صنفًا جديدًا إليه.", {
        "item": {**TEXT, "description": "اسم الصنف كما هو في المخزون، أو اسم الصنف الجديد"},
        "spec": {**TEXT, "description": "المواصفة أو المقاس كما هو في المخزون، أو نص فارغ"},
        "change": {"type": "string", "enum": ["add", "remove", "set"],
                   "description": "add كمية وصلت، remove كمية خرجت، set العدد الموجود فعليًا الآن"},
        "quantity": {"type": "number"},
        "new_item": {"type": "boolean", "description": "true فقط لصنف أو مقاس غير موجود في المخزون"},
        "unit": {**TEXT, "description": "الوحدة، مثل رول أو قطعة. مطلوبة مع الصنف الجديد"},
        "category": {**TEXT, "description": "فئة الصنف الجديد، أو نص فارغ"},
    }),
    tool("send_message", "يرسل رسالة واتساب من رقم المطبعة إلى زبون أو عامل أو مسؤول رقمه مسجّل.", {
        "name": {**TEXT, "description": "اسم المستلم كما هو مسجّل"},
        "text": {**TEXT, "description": "نص الرسالة كما ستصل إلى المستلم"},
    }),
    tool("set_reminder", "يحفظ مذكرة شخصية للمرسل أو لشخص مسجّل من المطبعة، ويرسل تذكيرًا بها في واتساب في يومها وساعتها، مرة واحدة. ويغيّر مذكرة موجودة.", {
        "person": {**TEXT, "description": "اسم من تصله الرسالة، أو نص فارغ للمرسل نفسه"},
        "day": {**TEXT, "description": "اليوم YYYY-MM-DD، أو نص فارغ لغد"},
        "time": {**TEXT, "description": "الساعة HH:MM بتوقيت القدس، بين 07:00 و21:50، أو نص فارغ للساعة 08:00"},
        "text": {**TEXT, "description": "نص المذكرة كما سيقرأه المستلم"},
        "number": {"type": "integer", "description": "رقم مذكرة موجودة لتغيير موعدها أو نصها، أو 0 لمذكرة جديدة"},
    }),
    tool("cancel_reminder", "يشطب مذكرة خلصت أو أُلغيت، ولا يصل تذكيرها إن لم يُرسل بعد.", {"number": {"type": "integer", "description": "رقم المذكرة في قائمة المذكرات"}}),
    tool("add_task", "يضيف مهمة ليست طلبًا إلى قائمة الشغل اليومية، مثل شراء مواد.", {
        "text": {**TEXT, "description": "وصف الشغل باختصار، مع اسم الزبون ومن سيعمله إن ذُكرا"},
        "due": {**TEXT, "description": "الموعد YYYY-MM-DD، أو نص فارغ"},
    }),
    tool("finish_task", "ينهي شغلًا من قائمة الشغل بلا طلب.", {
        "number": {"type": "integer", "description": "رقم الشغل في القائمة، وليس رقم الطلب"},
    }),
    tool("save_note", "يحفظ معلومة عامة لا تناسب الأدوات الأخرى.", {
        "subject": {**TEXT, "description": "الاسم أو الموضوع باختصار"},
        "text": TEXT,
    }),
]


class AssistantUnavailable(Exception):
    pass


class NoCredit(AssistantUnavailable):
    """The credit or the key is finished: trying again in a minute does not help."""


def out_of_credit(error):
    status, text = getattr(error, "status_code", None), str(error).lower()
    return status in {401, 402} or status == 400 and ("credit balance" in text or "usage limit" in text)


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


def stock_number(value):
    """Return a whole number as int, and None for an empty or unreadable cell."""
    try:
        number = round(float(str(value).replace(",", "")), 3)
    except ValueError:
        return None
    if not 0 <= number <= 1_000_000:
        return None
    return int(number) if number == int(number) else number


class Session:
    """Validated writes for one WhatsApp message."""

    def __init__(self, ledger, event_key, sender, day, normalize, match, send=None):
        self.ledger = ledger
        self.send = send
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

    def write(self, entry, *more):
        self.ledger.append(entry, *more)
        result = project(self.ledger.read(), self.normalize)["results"].get(entry.key)
        if result is None:
            raise ValueError("لم يظهر السجل بعد الحفظ. أخبر المسؤول أن الحفظ غير مؤكد.")
        return self.confirm(describe(entry, result))

    def customer(self, view, name, new_customer, creating=False):
        """Return the registered spelling, or the new name when the sender confirmed it is new."""
        existing = view["balances"].get(self.normalize(name))
        if existing:
            if new_customer or creating:
                raise ValueError(f"{existing[0]} مسجّل مسبقًا والرصيد المتبقي {existing[1]} شيكل. لم يُحفظ شيء. "
                                 "اسأل: هل المبلغ دين إضافي أم وصف للرصيد نفسه؟")
            return existing[0]
        close = self.match(self.normalize(name), [item[0] for item in view["balances"].values()])
        if close:
            raise ValueError(f"يوجد اسم قريب مسجّل: {'، '.join(close)}. لم يُحفظ شيء. "
                             "اسأل أيهما المقصود، واطلب اسمًا يميّز الزبون الجديد.")
        if not new_customer:
            raise ValueError(f"«{name}» غير مسجّل. لم يُحفظ شيء. اسأل هل هو زبون جديد.")
        return name

    def due_date(self, value):
        try:
            return date.fromisoformat(value).isoformat() if value else ""
        except ValueError as error:
            raise ValueError("اكتب التاريخ بصيغة سنة-شهر-يوم.") from error

    def save_record(self, kind, name, amount, detail, due, new_customer, order_number=0):
        name = clean(name, 2, 120, "الاسم")
        detail = clean(detail, 0, 500, "التفاصيل")
        if kind not in {"customer", "debt", "receipt", "check", "price"}:
            raise ValueError("نوع الحركة غير صالح.")
        if kind == "customer":
            amount = 0
        else:
            check_amount(amount)
        due = self.due_date(due)
        view = project(self.ledger.read(), self.normalize)
        if order_number and kind == "receipt":
            detail = f"طلب رقم {order_number}" + (f" | {detail}" if detail else "")
        existing = view["balances"].get(self.normalize(name)) if kind in CUSTOMER_KINDS else None
        if existing:
            name = existing[0]
        entry = Entry(self.key(kind, self.normalize(name), amount, detail, due), self.day,
                      kind, name, amount, detail, due, self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        if kind in CUSTOMER_KINDS:
            self.customer(view, name, new_customer, kind == "customer" and bool(existing))
        if order_number and kind == "receipt":
            job = self.order(view, order_number, name)
            problem = refusal(job, view)
            if problem:
                raise ValueError(problem)
            if amount > view["dues"][job.key]:
                raise ValueError(f"الباقي على الطلب {order_number} هو {view['dues'][job.key]} شيكل فقط. "
                                 "لم يُحفظ شيء. اسأل عن بقية المبلغ.")
        return self.write(entry)

    def collect_sale(self, name, price, amount, method):
        key, entries = self.key("sale_paid", self.normalize(name), price, amount, method), self.ledger.read()
        view = project(entries, self.normalize)
        if key in view["results"]:
            return self.confirm(describe(next(entry for entry in entries if entry.key == key), view["results"][key]))
        found = [sale for sale in view["unpaid"] if self.normalize(sale.name) == self.normalize(name)]
        exact = [sale for sale in found if sale.amount == price]
        if not exact:
            raise ValueError("لا يوجد بيع سريع بهذا الاسم والسعر بانتظار الدفع. لم يُحفظ شيء."
                             + (f" المسجّل: {', '.join(str(sale.amount) for sale in found)} شيكل." if found else ""))
        return self.write(sale_paid_entry(key, self.day, exact[0], check_amount(amount), method, self.sender))

    def confirm_payment(self, name, amount):
        view, key = project(self.ledger.read(), self.normalize), self.key("received", self.normalize(name), amount)
        if key in view["results"]:
            return self.saved_rows(view, key)
        found = [paid for paid, _ in view["awaiting"].values() if self.normalize(paid.name) == self.normalize(name) and paid.amount == amount]
        if len(found) > 1:
            raise ValueError("توجد أكثر من دفعة بهذا الاسم والمبلغ. التأكيد يكون من صفحة «بانتظار الدفع» في الموقع. لم يُحفظ شيء.")
        return self.write(confirm_taken(found[0] if found else None, view, key, self.day, self.sender))

    def spend_held_money(self, what, about, amount):
        view, key = project(self.ledger.read(), self.normalize), self.key("purse", what, self.normalize(about), amount)
        if key in view["results"]:
            return self.saved_rows(view, key)
        if what == WAGE:
            names = [name for name, _ in self.ledger.workers()]
            found = [name for name in names if self.normalize(name) == self.normalize(about)] or self.match(self.normalize(about), names)
            if len(found) != 1:
                raise ValueError(f"لم أحدد العامل. المسجّلون: {'، '.join(names)}. لم يُحفظ شيء.")
            about = found[0]
        return self.write(purse_entry(key, self.day, what, about, check_amount(amount), self.sender, view))

    def person(self, view, person):
        staff = staff_phones(view, designer_names(self.ledger.workers(), self.normalize), self.normalize)
        name = find_staff(self.normalize(person), staff)
        if not name:
            raise ValueError(f"«{person}» غير مسجّل بين العاملين. المسجّلون: {'، '.join(staff)}. لم يُحفظ شيء.")
        return name

    def update_quick_job(self, name, amount, person):
        key, entries = self.key("quick", self.normalize(name), amount, person), self.ledger.read()
        view = project(entries, self.normalize)
        if key in view["results"]:
            return self.confirm(describe(next(entry for entry in entries if entry.key == key), view["results"][key]))
        found = [job for job in view["quick"].values() if self.normalize(job[0].name) == self.normalize(name) and job[0].amount == amount]
        if not found:
            raise ValueError("لا يوجد شغل سريع مفتوح بهذا الاسم والمبلغ. لم يُحفظ شيء.")
        if len(found) > 1:
            raise ValueError("يوجد أكثر من شغل سريع بهذا الاسم والمبلغ. التغيير يكون من الموقع. لم يُحفظ شيء.")
        sale, now, done = found[0]
        to = self.person(view, person) if person else ""
        if not to and done or to and not done and self.normalize(to) == self.normalize(now):
            raise ValueError("هذا هو الوضع المسجّل الآن. لم يتغير شيء.")
        return self.write(quick_entry(key, self.day, sale, to, self.sender))

    def record_sale(self, work, amount, method, name, due, holder):
        entry = sale_entry(self.key("sale", work, amount, method, name), self.day, work, check_amount(amount), method, name, self.sender,
                           self.due_date(due))
        view = project(self.ledger.read(), self.normalize)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        if holder and entry.kind == "sale_due":
            return self.write(entry, quick_entry(entry.key + "-who", self.day, entry, self.person(view, holder), self.sender))
        return self.write(entry)

    def record_expense(self, reason, amount, to_main):
        key, view = self.key("cash_out", reason, amount, to_main), project(self.ledger.read(), self.normalize)
        if key in view["results"]:
            entry = next(entry for entry in self.ledger.read() if entry.key == key)
            return self.confirm(describe(entry, view["results"][key]))
        return self.write(expense_entry(key, self.day, reason, check_amount(amount), self.sender, view, to_main))

    def order(self, view, number, name):
        job = find_order(view, number)
        if job is None or self.normalize(job.name) != self.normalize(name):
            raise ValueError(f"لا يوجد طلب برقم {number} لهذا الزبون. لم يتغير شيء.")
        return job

    def open_order(self, name, work, price, deposit, due, new_customer):
        work = clean(work, 1, 500, "وصف الشغل")
        check_amount(price)
        check_amount(deposit, 0)
        return self.new_order(name, work, price, deposit, due, new_customer)

    def open_free_order(self, name, work, repair, due, new_customer):
        work = clean(work, 1, 480, "وصف الشغل")
        shop = self.normalize(name) == self.normalize(SHOP)
        if repair and not shop:
            work = REPAIR + work.removeprefix(REPAIR)
        return self.new_order(SHOP if shop else name, work, 0, 0, due, new_customer)

    def new_order(self, name, work, price, deposit, due, new_customer):
        name = clean(name, 2, 120, "الاسم")
        due = self.due_date(due)
        key = self.key("order", self.normalize(name), work, price, deposit, due)
        entries = self.ledger.read()
        view = project(entries, self.normalize)
        rows = [entry for entry in entries if entry.key in {key, key + "+deposit"}]
        if not rows:
            name = name if name == SHOP else self.customer(view, name, new_customer)
            rows = order_entries(key, self.day, name, price, work, deposit, due, self.sender, view)
            self.ledger.append(*rows)
            view = project(self.ledger.read(), self.normalize)
        lines = [self.confirm(describe(row, view["results"][row.key])) for row in rows]
        return "\n".join(lines)

    def set_job_status(self, order_number, name, job_detail, status):
        if status not in JOB_STATUSES:
            raise ValueError("الحالة غير صالحة.")
        view = project(self.ledger.read(), self.normalize)
        jobs = [job for job in view["jobs"] if self.normalize(job.name) == self.normalize(name)]
        if order_number:
            job = self.order(view, order_number, name)
        else:
            job = next((job for job in reversed(jobs) if job.detail == job_detail), None)
        if job is None:
            known = "، ".join(job.detail for job in jobs[-5:]) or "لا يوجد"
            raise ValueError(f"لم أجد هذا الشغل. المسجّل لهذا الزبون: {known}. لم يتغير شيء.")
        entry = Entry(self.key("status", job.key, status), self.day, "status", job.name, 0,
                      f"{status} | {job.detail}", "", self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        if order_number:
            problem = refusal(job, view, status)
            if problem:
                raise ValueError(problem)
        return self.write(entry)

    def transfer_order(self, order_number, person):
        view = project(self.ledger.read(), self.normalize)
        key = self.key("handler", order_number, person)
        if key in view["results"]:
            entry = next(entry for entry in self.ledger.read() if entry.key == key)
            return self.confirm(describe(entry, view["results"][key]))
        job = find_order(view, order_number)
        if job is None:
            raise ValueError(f"لا يوجد طلب برقم {order_number}.")
        designers = designer_names(self.ledger.workers(), self.normalize)
        return self.write(transfer_entry(job, person, view, staff_phones(view, designers, self.normalize), designers,
                                         key, self.day, self.sender, self.normalize))

    def freeze_order(self, order_number, freeze, reason):
        view, key = project(self.ledger.read(), self.normalize), self.key("freeze", order_number, bool(freeze))
        if key in view["results"]:
            return self.confirm(describe(next(entry for entry in self.ledger.read() if entry.key == key), view["results"][key]))
        job = find_order(view, order_number)
        if job is None:
            raise ValueError(f"لا يوجد طلب برقم {order_number}.")
        return self.write(*freeze_entries(job, view, bool(freeze), key, self.day, self.sender, reason))

    def deal(self, view, number):
        if number not in view["deals"]:
            raise ValueError(f"لا توجد صفقة محتملة برقم {number}. لم يتغير شيء.")
        return view["deals"][number]

    def saved_rows(self, view, *keys):
        rows = [entry for entry in self.ledger.read() if entry.key in keys]
        return "\n".join(self.confirm(describe(row, view["results"][row.key])) for row in rows)

    def save_deal(self, name, phone, work, price, day):
        check_amount(price, 0)
        view, key = project(self.ledger.read(), self.normalize), self.key("deal", self.normalize(name), work, price, day)
        if key in view["results"]:
            return self.saved_rows(view, key)
        return self.write(deal_entry(key, self.day, name, phone, work, price, self.due_date(day), self.sender, view))

    def approve_deal(self, number, price, deposit, due):
        check_amount(price, 0)
        check_amount(deposit, 0)
        view, key = project(self.ledger.read(), self.normalize), self.key("approve", number)
        if key not in view["results"]:
            deal = self.deal(view, number)
            self.ledger.append(*approve_entries(deal, view, price or deal.amount, deposit, self.due_date(due), key, self.day, self.sender, self.normalize, self.match,
                                                deal_holder(number, view, designer_names(self.ledger.workers(), self.normalize), self.normalize)))
            view = project(self.ledger.read(), self.normalize)
        return self.saved_rows(view, key, key + "+deposit")

    def assign_deal(self, number, person):
        view = project(self.ledger.read(), self.normalize)
        person = self.person(view, person)
        key = self.key("assign", number, person)
        if key in view["results"]:
            return self.saved_rows(view, key)
        staff = staff_phones(view, designer_names(self.ledger.workers(), self.normalize), self.normalize)
        return self.write(hand_deal(self.deal(view, number), person, staff[person], view, key, self.day, self.sender, self.normalize))

    def drop_deal(self, number):
        view, key = project(self.ledger.read(), self.normalize), self.key("drop", number)
        if key in view["results"]:
            return self.saved_rows(view, key)
        deal = self.deal(view, number)
        return self.write(Entry(key, self.day, "deal_dropped", deal.name, 0, deal.detail, "", self.sender))

    def edit_order(self, order_number, name, phone, work, price, day):
        view, key = project(self.ledger.read(), self.normalize), self.key("edit", order_number, name, phone, work, price, day)
        if key in view["results"]:
            return self.confirm(describe(next(entry for entry in self.ledger.read() if entry.key == key), view["results"][key]))
        job = find_order(view, order_number)
        if job is None:
            raise ValueError(f"لا يوجد طلب برقم {order_number}.")
        if price:
            check_amount(price)
            if free(job):
                raise ValueError("هذا الطلب بدون دفع، ولا يُضاف له سعر. الشغل المدفوع يُفتح كطلب جديد.")
        old = order_work(job).removeprefix(REPAIR) if free(job) else order_work(job)
        return self.write(*edit_entries(job, view, name or job.name, phone, work or old, price or job.amount, self.due_date(day) or job.due,
                                        key, self.day, self.sender, self.normalize, self.match))

    def set_delivery_date(self, order_number, day):
        view = project(self.ledger.read(), self.normalize)
        job = find_order(view, order_number)
        if job is None or not pending(job, view):
            raise ValueError(f"لا يوجد طلب قيد العمل برقم {order_number}.")
        if not self.due_date(day):
            raise ValueError("موعد التسليم مطلوب.")
        entry = Entry(self.key("reschedule", job.key, day), self.day, "reschedule", job.name, 0,
                      job.detail, self.due_date(day), self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        return self.write(entry)

    def save_phone(self, name, phone):
        number = parse_phone(phone)
        if not number:
            raise ValueError("رقم الهاتف غير صالح. لم يُحفظ شيء.")
        view = project(self.ledger.read(), self.normalize)
        workers = [worker for worker, _ in self.ledger.workers()]
        known = next((worker for worker in workers if self.normalize(worker) == self.normalize(name)), None)
        if known is None and number in ALLOWED_SENDERS and self.normalize(name) not in view["balances"]:
            known = self.normalize(clean(name, 2, 120, "الاسم"))  # one of the people who run the shop
        name = known or self.customer(view, clean(name, 2, 120, "الاسم"), False)
        entry = Entry(self.key("phone", self.normalize(name), number), self.day, "phone", name, 0,
                      number, "", self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        return self.write(entry)

    def set_payment_date(self, name, day, reason):
        reason = clean(reason, 0, 500, "السبب")
        if not self.due_date(day):
            raise ValueError("موعد الدفع مطلوب. لم يُحفظ شيء.")
        entries = self.ledger.read()
        view = project(entries, self.normalize)
        waiting = [sale for sale in view["unpaid"] if self.normalize(sale.name) == self.normalize(name)]
        if waiting and not view["balances"].get(self.normalize(name), ("", 0))[1]:
            key = self.key("sale_date", self.normalize(name), day)
            if key in view["results"]:
                return self.confirm(describe(next(entry for entry in entries if entry.key == key), view["results"][key]))
            if len(waiting) > 1:
                raise ValueError("لهذا الزبون أكثر من بيع سريع لم يُدفع. تحديد الموعد لكل بيع من صفحة «بانتظار الدفع» في الموقع. لم يُحفظ شيء.")
            return self.write(sale_date_entry(key, self.day, waiting[0], self.due_date(day), self.sender))
        name = self.customer(view, clean(name, 2, 120, "الاسم"), False)
        entry = Entry(self.key("promise", self.normalize(name), day), self.day, "promise", name, 0,
                      reason, self.due_date(day), self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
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

    def stock_rows(self):
        """Return (sheet row number, padded cells) for each stocked item."""
        return [(number, [str(cell).strip() for cell in row] + [""] * (8 - len(row)))
                for number, row in enumerate(self.ledger.inventory(), 1)
                if number > 1 and row and str(row[0]).strip()]

    def find_stock(self, item, spec):
        same = [row for row in self.stock_rows() if self.normalize(row[1][0]) == self.normalize(item)]
        exact = [row for row in same if self.normalize(row[1][2]) == self.normalize(spec)]
        return exact, same

    def apply_stock(self, entry):
        """Bring the inventory tab in line with a stock entry; safe to repeat."""
        if entry.kind == "stock_edited":
            item, old_spec, spec, unit, category = entry.detail.split(" | ")
            exact, _ = self.find_stock(item, old_spec)
            if exact:
                self.ledger.edit_stock(exact[0][0], entry.name, category, spec, unit, entry.day)
            return
        old, new, unit, spec = entry.detail.split(" | ", 3)
        exact, _ = self.find_stock(entry.name, spec)
        if not exact and not old:
            self.ledger.append_stock(entry.name, entry.due, spec, stock_number(new), unit, entry.day)
        elif exact and stock_number(exact[0][1][3]) == stock_number(old) and old != new:
            self.ledger.set_stock(exact[0][0], stock_number(new), entry.day)

    def edit_stock(self, item, spec, name, new_spec, unit, category):
        """Correct the name, size, unit or category of an item. The log row comes first, as with quantities."""
        name, new_spec = clean(name, 2, 120, "الصنف").replace("|", "/"), clean(new_spec, 0, 200, "المواصفة").replace("|", "/")
        unit, category = clean(unit, 1, 45, "الوحدة").replace("|", "/"), clean(category, 0, 120, "الفئة").replace("|", "/")
        exact, _ = self.find_stock(item, spec)
        if len(exact) != 1:
            raise ValueError("هذا الصنف ليس في المخزون الآن. لم يتغير شيء.")
        row, cells = exact[0]
        if (name, new_spec, unit, category) == (cells[0], cells[2], cells[4], cells[1]):
            raise ValueError("لم يتغير شيء في معلومات الصنف.")
        if any(number != row for number, _ in self.find_stock(name, new_spec)[0]):
            raise ValueError("يوجد صنف آخر بهذا الاسم والمقاس. لم يتغير شيء.")
        entry = Entry(self.key("stock_edited", item, spec), self.day, "stock_edited", name, 0,
                      " | ".join(text.replace("|", "/") for text in (cells[0], cells[2], new_spec, unit, category)), "", self.sender)
        confirmation = self.write(entry)
        self.apply_stock(entry)
        return confirmation

    def update_stock(self, item, spec, change, quantity, new_item, unit, category):
        item = clean(item, 2, 120, "الصنف").replace("|", "/")
        spec = clean(spec, 0, 200, "المواصفة").replace("|", "/")
        amount = stock_number(quantity)
        if type(quantity) not in (int, float) or amount is None or change != "set" and amount == 0:
            raise ValueError("الكمية غير صالحة.")
        if change not in {"add", "remove", "set"}:
            raise ValueError("نوع التعديل غير صالح.")
        key = self.key("stock", self.normalize(item), self.normalize(spec), change, amount)
        view = project(self.ledger.read(), self.normalize)
        if key in view["results"]:
            raise ValueError("هذا التعديل محفوظ من الرسالة نفسها. لم يتكرر.")
        exact, same = self.find_stock(item, spec)
        if new_item:
            if exact or change == "remove":
                raise ValueError("الصنف بهذا المقاس موجود في المخزون، أو لا كمية له لتُخصم. لم يتغير شيء.")
            old, new = "", amount
            unit = clean(unit, 1, 45, "الوحدة").replace("|", "/")
            category = clean(category, 0, 120, "الفئة")
        else:
            found = exact or ([] if spec else same)
            if len(found) != 1:
                known = "، ".join(f"{row[0]} ({row[2]})" for _, row in same or self.stock_rows()[:30])
                raise ValueError(f"لم أحدد الصنف. الموجود في المخزون: {known or 'لا يوجد'}. لم يتغير شيء.")
            cells = found[0][1]
            item, spec, unit, category = cells[0], cells[2], cells[4], ""
            old = stock_number(cells[3])
            if old is None and change != "set":
                raise ValueError("كمية هذا الصنف غير مسجّلة. اسأل عن العدد الموجود الآن. لم يتغير شيء.")
            if change == "remove" and amount > old:
                raise ValueError(f"المسجّل {old} {unit} فقط. لم يتغير شيء.")
            new = stock_number({"add": (old or 0) + amount, "remove": (old or 0) - amount, "set": amount}[change])
            old = 0 if old is None else old
        entry = Entry(key, self.day, "stock", item, 0, f"{old} | {new} | {unit} | {spec}", category, self.sender)
        # The log row comes first: respond() finishes the change if the next step fails.
        confirmation = self.write(entry)
        self.apply_stock(entry)
        exact, _ = self.find_stock(item, spec)
        if not exact or stock_number(exact[0][1][3]) != new:
            raise ValueError("سُجّل التعديل لكن العدد لم يظهر في جدول المخزون. أخبر المسؤول أن يراجعه.")
        return confirmation

    def send_message(self, name, text):
        """Send a WhatsApp message to someone whose number is registered, and record who asked for it."""
        text = str(text).strip()
        if not 2 <= len(text) <= 1000:
            raise ValueError("نص الرسالة ناقص أو طويل جدًا.")
        view = project(self.ledger.read(), self.normalize)
        staff = {self.normalize(who): (who, phone) for who, phone in staff_phones(
            view, designer_names(self.ledger.workers(), self.normalize), self.normalize).items()}
        wanted = self.normalize(clean(name, 2, 120, "الاسم"))
        if wanted in staff:
            name, phone = staff[wanted]
        else:
            workers = [worker for worker, _ in self.ledger.workers() if self.normalize(worker) == wanted]
            name = workers[0] if workers else self.customer(view, name, False)
            phone = view["phones"].get(self.normalize(name))
        if not phone:
            raise ValueError(f"رقم {name} غير مسجّل. لم تُرسل الرسالة. اطلب رقمه.")
        away = on_holiday(view, phone, self.day)
        if away:
            raise ValueError(f"{name} {away_text(away[1])}، والرسائل إليه متوقفة. لم تُرسل الرسالة.")
        entry = Entry(self.key("message", phone, text), self.day, "note", name, 0,
                      f"رسالة واتساب أُرسلت إليه: {' '.join(text.split())}", "", self.sender)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        if self.send is None or not self.send(phone, entry.key, text):
            raise ValueError("تعذّر إرسال الرسالة الآن. لم تُرسل.")
        return self.write(entry)

    def memo(self, view, number):
        """A memo that this person may change: their own, or one they left for someone else."""
        entry = view["memos"].get(number, (None,))[0]
        if entry is None or self.sender not in {reminder_parts(entry)[2], entry.source}:
            raise ValueError(f"لا توجد عندك مذكرة برقم {number}. لم يتغير شيء.")
        return entry

    def set_reminder(self, person, day, time, text, number=0):
        view, day = project(self.ledger.read(), self.normalize), self.due_date(day)
        day, time = day or (date.fromisoformat(self.day) + timedelta(days=1)).isoformat(), time or "08:00"
        text = " ".join(clean(text, 2, 500, "نص التذكير").split())
        if not re.fullmatch(r"(?:0[7-9]|1\d|20):[0-5]\d|21:[0-4]\d|21:50", time):
            raise ValueError("التذكير يصل بين 07:00 و21:50 فقط. لم يُحفظ شيء.")
        now = datetime.now(ZoneInfo("Asia/Jerusalem"))
        if (day, time) <= (max(self.day, f"{now:%Y-%m-%d}"), f"{now:%H:%M}"):
            raise ValueError("هذا الوقت مضى. لم يُحفظ شيء.")
        staff = staff_phones(view, designer_names(self.ledger.workers(), self.normalize), self.normalize)
        name = self.person(view, person) if person.strip() else next((name for name, phone in staff.items() if phone == self.sender), "المرسل")
        phone = staff.get(name, self.sender)
        if number:
            old = self.memo(view, number)
            name, phone = old.name, reminder_parts(old)[2]
        away = on_holiday(view, phone, day)
        if away and phone != self.sender:
            raise ValueError(f"{away[0]} {away_text(away[1])}، والرسائل إليه متوقفة في هذا اليوم. لم يُحفظ شيء.")
        key = self.key("reminder", number, phone, day, time, self.normalize(text))
        if key in view["results"]:
            return self.saved_rows(view, key)
        return self.write(Entry(key, self.day, "reminder", name, 0, f"{number or view['last_reminder'] + 1} | {time} | {phone} | {text}", day, self.sender))

    def cancel_reminder(self, number):
        view, key = project(self.ledger.read(), self.normalize), self.key("reminder_off", number)
        if key in view["results"]:
            return self.saved_rows(view, key)
        return self.write(Entry(key, self.day, "reminder_off", self.memo(view, number).name, 0, str(number), "", self.sender))

    def add_task(self, text, due):
        text, due = clean(text, 2, 300, "وصف الشغل"), self.due_date(due)
        entries = self.ledger.read()
        view = project(entries, self.normalize)
        key = self.key("task", self.normalize(text), due)
        saved = next((entry for entry in entries if entry.key == key), None)
        if saved:
            return self.confirm(describe(saved, view["results"][key]))
        for number, task in view["tasks"].items():
            if self.normalize(task_parts(task)[1]) == self.normalize(text):
                raise ValueError(f"موجود في القائمة برقم {number}. لم يُضف مرة ثانية.")
        return self.write(new_task(key, self.day, text, due, self.sender, task_numbers(entries)))

    def finish_task(self, number):
        view = project(self.ledger.read(), self.normalize)
        key = self.key("task_done", number)
        task = view["tasks"].get(number)
        if key in view["results"]:
            return self.confirm(f"شغل {number} خلص.")
        if task is None:
            raise ValueError(f"لا يوجد شغل مفتوح برقم {number} في القائمة. لم يتغير شيء.")
        return self.write(Entry(key, self.day, "task_done", task.name, 0, task.detail, "", self.sender))

    def save_note(self, subject, text):
        subject = clean(subject, 2, 120, "الموضوع")
        text = clean(text, 2, 1000, "الملاحظة")
        entry = Entry(self.key("note", subject, text), self.day, "note", subject, 0, text, "", self.sender)
        view = project(self.ledger.read(), self.normalize)
        if entry.key in view["results"]:
            return self.confirm(describe(entry, view["results"][entry.key]))
        return self.write(entry)

    def run(self, block):
        handlers = {"save_record": self.save_record, "record_sale": self.record_sale, "collect_sale": self.collect_sale, "confirm_payment": self.confirm_payment, "spend_held_money": self.spend_held_money, "update_quick_job": self.update_quick_job, "record_expense": self.record_expense, "set_balance": self.set_balance,
                    "set_job_status": self.set_job_status, "transfer_order": self.transfer_order, "freeze_order": self.freeze_order, "edit_order": self.edit_order, "save_deal": self.save_deal, "approve_deal": self.approve_deal, "drop_deal": self.drop_deal, "assign_deal": self.assign_deal,
                    "set_delivery_date": self.set_delivery_date, "open_order": self.open_order, "open_free_order": self.open_free_order,
                    "set_payment_date": self.set_payment_date, "save_phone": self.save_phone,
                    "update_stock": self.update_stock,
                    "add_product": self.add_product, "save_note": self.save_note,
                    "send_message": self.send_message,
                    "add_task": self.add_task, "set_reminder": self.set_reminder, "cancel_reminder": self.cancel_reminder, "finish_task": self.finish_task}
        try:
            content, failed = handlers[block.name](**block.input), False
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            content, failed = str(error) or "طلب غير صالح.", True
        return {"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": failed}


def table(rows):
    return "\n".join(" | ".join(str(cell) for cell in row) for row in rows if row) or "لا يوجد"


def snapshot(ledger, entries, view, now, payables, sender=""):
    """Shop data for one answer. All allowed senders may see all of it, salaries included, but only their own memos."""
    moves = [entry for entry in entries if entry.kind != "opening" and not entry.kind.startswith("reminder")]
    heading = "الحركات المسجّلة"
    if len(moves) > RECENT_ENTRIES:
        heading += f" (آخر {RECENT_ENTRIES} من أصل {len(moves)}؛ الأقدم غير معروض)"
    balances = list(view["balances"].values())
    return "\n\n".join((
        f"بيانات المطبعة\nالوقت الآن: {now:%Y-%m-%d %H:%M}",
        "أرصدة الزبائن المتبقية بالشيكل:\n" + table(balances),
        f"إجمالي ديون الزبائن: {sum(balance for _, balance in balances)}\n"
        f"إجمالي المقبوضات المسجّلة: {sum(entry.amount for entry in view['receipts'])}\n"
        f"البيع السريع بالشيكل (غير محسوب في المقبوضات أعلاه): اليوم {sales_total(view, f'{now:%Y-%m-%d}')}، هذا الشهر {sales_total(view, f'{now:%Y-%m}')}\n"
        f"الموجود الآن في الصندوق الصغير بالشيكل: {view['cash']}",
        "بيع سريع لم يُدفع بعد (غير محسوب في الديون ولا في المبيعات) — الاسم | الشغل | المبلغ | موعد الدفع:\n" + table(
            (sale.name, sale.detail, sale.amount, sale.due) for sale in view["unpaid"]),
        f"دفعات بانتظار تأكيد الاستلام من {collector_name(view['phones'])} — الاسم | المبلغ | عن ماذا | تاريخ الدفع:\n" + table(
            (paid.name, paid.amount, payment_text(paid), paid.day) for paid, _ in view["awaiting"].values()),
        "المال الذي مع مسؤولي القبض من دفعات الزبائن نقدًا، بعد الخصم — الاسم | المبلغ:\n" + table(
            (next((name for name, number in view["phones"].items() if number == phone), phone), purse_total(view, phone)) for phone in COLLECTORS),
        "الشغل السريع المفتوح — الاسم | الشغل | المبلغ | أين هو:\n" + table(
            (sale.name, sale.detail, sale.amount, "خلص، بانتظار الدفع" if done else f"عند {person}") for sale, person, done in view["quick"].values()),
        f"{heading} — التاريخ | النوع | الاسم | المبلغ | التفاصيل | التسليم:\n" + table(
            (entry.day, KIND_NAMES.get(entry.kind, entry.kind), entry.name, entry.amount,
             entry.detail, entry.due) for entry in moves[-RECENT_ENTRIES:]),
        "الطلبات المفتوحة (لم تُسلَّم أو لم تُدفع كاملة):\n"
        + ("\n".join(job_line(job, view) for job in open_jobs(view)) or "لا يوجد"),
        "قائمة الشغل بلا طلب — الرقم | الوصف | الموعد:\n" + table(
            (number, task_parts(task)[1], task.due) for number, task in view["tasks"].items()),
        collection_list(view, now.date().isoformat()),
        "المنيو — الصنف | الوحدة | السعر | التوصيل | خيارات التوصيل | التركيب:\n" + table(ledger.menu()),
        "المخزون:\n" + table(ledger.inventory()),
        "صفقات محتملة (لم يُتفق عليها، وليست طلبات ولا ديونًا) — رقم | الاسم | العرض | السعر | الهاتف | موعد المتابعة | المسؤول عنها:\n" + table(
            (number, deal.name, deal_parts(deal)[2], deal.amount or "بلا سعر", deal_parts(deal)[1], deal.due, view["deal_holders"].get(number, "بلا مسؤول")) for number, deal in view["deals"].items()),
        "مذكرات المرسل، وما طلب تذكير غيره به — رقم | عند | اليوم | الساعة | النص | حالة التذكير:\n" + table(
            (number, entry.name, entry.due, reminder_parts(entry)[1], reminder_parts(entry)[3], f"أُرسل {sent}" if sent else "ينتظر وقته")
            for number, (entry, sent) in view["memos"].items() if sender in {reminder_parts(entry)[2], entry.source}),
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
            raise (NoCredit if out_of_credit(error) else AssistantUnavailable) from error
        if response.stop_reason == "end_turn":
            return "\n".join(block.text for block in response.content if block.type == "text").strip()
        if response.stop_reason != "tool_use":
            print(f"Claude stopped early ({response.stop_reason})", file=sys.stderr, flush=True)
            raise AssistantUnavailable
        messages.append({"role": "assistant", "content": response.content})
        messages.append({"role": "user", "content": [
            session.run(block) for block in response.content if block.type == "tool_use"]})
    raise AssistantUnavailable


def respond(client, ledger, text, event_key, sender, now, history, payables, normalize, match, send=None):
    """Answer one message. Raises AssistantUnavailable only when nothing was saved for it."""
    entries = ledger.read()
    view = project(entries, normalize)
    session = Session(ledger, event_key, sender, now.date().isoformat(), normalize, match, send)
    earlier = [describe(entry, view["results"][entry.key])
               for entry in entries if entry.key.startswith(event_key + "-")]
    for entry in entries:
        if entry.kind == "stock" and entry.key.startswith(event_key + "-"):
            session.apply_stock(entry)
    data = snapshot(ledger, entries, view, now, payables, sender)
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
