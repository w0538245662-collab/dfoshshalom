"""The staff website: open orders by stage, one page per order, and who recorded what.

Only builds pages and signs logins. Reading, saving and sending stay in app.py, through the same
functions that answer WhatsApp messages, so both always agree.
"""

import hashlib
import hmac
import re
import secrets
import time
from datetime import date, timedelta
import html
from html import escape
from urllib.parse import quote

from orders import without_money
from ledger import COLLECTORS, WAGE, STOCK_BUY, OTHER_COST, purse_total, purse_text, collector_name, payment_text, design_parts, reminder_parts, deal_parts, same_order, changes_text, CASH, CANCELLED, DELIVERED, JOB_STATUSES, LATER, QUICK, REPAIR, SHOP, describe, first_stage, former_customers, free, free_text, is_open, order_number, on_holiday, attended_hours, ABSENT, away_text, FOR_GOOD, order_work, sales_total, stage_text, task_parts, why_frozen, WHY_FROZEN

# A personal link keeps working on any device. To cancel every link and login, change the prefix in digest().
LOGIN_SECONDS = 10 * 365 * 24 * 3600
# The shop's own WhatsApp number, with the word that asks for a login link already typed.
ASK_LINK = "https://wa.me/972542777732?text=" + quote("الموقع")
SESSION_SECONDS = 365 * 24 * 3600
FREEZE_REASONS = ("الزبون أوقف العمل", "الزبون لم يدفع العربون", "بانتظار رد من الزبون", "بانتظار مواد أو تجهيزات")
STAGES = ("تصميم", "تنفيذ", "طباعة", "تحضير", "جاهز", "تركيب", DELIVERED)
NEXT = {
    "تصميم": ("طباعة", "تحضير"),
    "تنفيذ": ("طباعة", "تحضير", "تركيب"),
    "طباعة": ("تحضير", "تركيب", "جاهز"),
    "تحضير": ("تركيب", "طباعة", "جاهز"),
    "جاهز": (DELIVERED, "تركيب"),
    "تركيب": (DELIVERED,),
}
BUTTONS = {"طباعة": "إلى الطباعة", "تحضير": "إلى التحضير", "تركيب": "إلى التركيب", "جاهز": "جاهز للاستلام"}
FINISHED = {"تصميم": "انتهى التصميم", "طباعة": "انتهت الطباعة", "تحضير": "انتهى التحضير"}
TITLES = {"تنفيذ": "عند العمال، قبل الطباعة أو التحضير", "جاهز": "جاهز للاستلام", DELIVERED: "بانتظار الدفع"}
KINDS = ("قارمة", "طباعة ورقية", "ملصقات", "تصليح", "للمطبعة", "شيء آخر")  # the last one is described in the details
FREE_KINDS = {"تصليح": "تصليح، بدون سعر", "للمطبعة": "شغل للمطبعة نفسها"}
PICKED_UP = ("طباعة ورقية", "ملصقات", "ملابس")  # usually collected at the shop, not installed
COLORS = {"تصميم": "#6a3fa0", "تنفيذ": "#1c4587", "طباعة": "#1c4587", "تحضير": "#8a5300", "جاهز": "#17694a", "تركيب": "#0b6472",
          DELIVERED: "#b3261e"}
READY_WARNING = "ستصل رسالة واتساب إلى الزبون بأن طلبه جاهز. هل تريد المتابعة؟"
STYLE = """
:root{--ink:#17233a;--soft:#5b6880;--line:#dde3ec;--paper:#fff;--ground:#f3f5f9;--brand:#1c4587;--late:#b3261e;--soon:#8a5300;--good:#17694a}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--ground);color:var(--ink);font:16px/1.6 "Segoe UI",Tahoma,Arial,sans-serif}
header{background:var(--brand);color:#fff}
header div,main{max-width:1000px;margin:auto;padding:12px 16px}
header div{display:flex;flex-wrap:wrap;gap:4px 18px;align-items:center}
header b{font-size:18px;margin-inline-end:auto}
header a{color:#fff;padding:8px 0;text-decoration:none;border-bottom:2px solid transparent}
header b a{display:inline-block}
header a[aria-current]{border-color:#fff}
@media(max-width:560px){header div{gap:0;padding-bottom:0}header b{flex:1 0 100%;font-size:16px}header a{flex:1 1 auto;text-align:center;font-size:14px;padding:10px 2px}}
h1{font-size:22px;line-height:1.35;margin:12px 0}
h2{font-size:17px;margin:24px 0 8px}
h2 span{color:var(--soft);font-weight:400}
a{color:var(--brand)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(270px,1fr));gap:10px}
.card,.box{background:var(--paper);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.card{display:block;color:inherit;text-decoration:none}
.card{display:flex;flex-direction:column}
.card a.open{color:inherit;text-decoration:none;flex:1}
.card b{font-size:17px}
.card .go{display:flex;gap:8px;margin-top:12px}
.card .go form{flex:1}.card .go button{width:100%}
.act{display:inline-flex;align-items:center;justify-content:center;min-height:46px;padding:8px 16px;border:1px solid var(--brand);border-radius:6px;font-weight:600;text-decoration:none;background:#fff}
.act.wa{background:#17694a;border-color:#17694a;color:#fff;min-height:58px;font-size:18px;padding:8px 26px}
.act.full{flex:1;background:var(--brand);color:#fff}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(96px,1fr));gap:8px;margin:0 0 6px}
.tiles a{color:#fff;border-radius:8px;padding:8px 10px;text-decoration:none;line-height:1.35}
.tiles.people{grid-template-columns:repeat(auto-fill,minmax(148px,1fr));gap:10px;margin-bottom:18px}
.tiles.people a{padding:14px 12px;min-height:104px;font-size:15px}.tiles.people strong{font-size:21px;overflow-wrap:anywhere;margin-bottom:4px}
.month{display:grid;grid-template-columns:repeat(7,1fr);gap:4px;margin:8px 0}
.month span{text-align:center;font-size:12px;color:var(--soft)}
.month a,.month i{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:48px;border-radius:6px;border:1px solid var(--line);background:#fff;color:var(--ink);text-decoration:none;font-style:normal;line-height:1.2}
.month small{font-size:11px}.month i{opacity:.4}
.month .came{background:#17694a;border-color:#17694a;color:#fff}.month .missed{background:#b3261e;border-color:#b3261e;color:#fff}
.month .chosen{outline:3px solid #7aa7f0;outline-offset:1px}
.big form{flex:1 1 130px}.big form button{width:100%}button.yes{background:#17694a;border-color:#17694a}
.tiles strong{display:block;font-size:26px;line-height:1.2}
.big button{flex:1 1 150px;min-height:58px;font-size:17px}
fieldset{border:0;padding:0;margin:0 0 12px}legend{font-size:14px;color:var(--soft);padding:0;margin-bottom:4px}
.kinds{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px}
.kinds label{margin:0;position:relative}
.kinds input{position:absolute;opacity:0;inset:0;height:100%;margin:0;cursor:pointer}
.kinds span{display:flex;align-items:center;justify-content:center;min-height:50px;border:1px solid #9aa6b8;border-radius:6px;background:#fff;color:var(--ink);font-size:16px;font-weight:600}
.kinds input:checked+span{background:var(--brand);border-color:var(--brand);color:#fff}
.kinds input:focus-visible+span{outline:3px solid #7aa7f0;outline-offset:2px}
.chat{display:flex;flex-direction:column;gap:8px;margin-bottom:12px}
.chat p{margin:0;padding:8px 12px;border-radius:8px;max-width:85%;white-space:pre-line;overflow-wrap:anywhere}
.chat .me{align-self:flex-start;background:#dcebe3}.chat .shop{align-self:flex-end;background:var(--paper);border:1px solid var(--line)}
.chat .wait{color:var(--soft)}.chat .bad{border-color:var(--late)}
.say{position:sticky;bottom:0;background:var(--ground);padding:10px 0;display:flex;gap:8px;align-items:end}
.say label{flex:1;margin:0}.say textarea{min-height:52px;resize:none}.say button{min-height:52px}
.tips{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 6px}.tips button{min-height:42px;padding:4px 14px;font-size:15px}
.card b{display:block}
.card p{margin:2px 0 8px;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.box{margin:0 0 12px}
.box h2{margin-top:0}
.facts{color:var(--soft);font-size:14px;display:flex;flex-wrap:wrap;gap:2px 14px}
.good{color:var(--good);font-weight:600}
.card details{margin:8px 0 0}.card .edit{margin:8px 0 0}button[name=edit]{margin-top:12px}.card .edit a{display:inline-block;padding:6px 0;color:var(--brand)}.card summary{padding:6px 0}
.late{color:var(--late);font-weight:600}.soon{color:var(--soon);font-weight:600}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 16px;margin:0}
dt{color:var(--soft)}dd{margin:0;overflow-wrap:anywhere}
.steps{display:flex;flex-wrap:wrap;gap:6px;list-style:none;padding:0;margin:0 0 14px;font-size:14px}
.steps li{border:1px solid var(--line);border-radius:6px;padding:2px 10px;color:var(--soft);background:var(--paper)}
.steps .past{color:var(--good);border-color:var(--good)}
.steps .now{background:var(--brand);border-color:var(--brand);color:#fff}
form{margin:0}
.row{display:flex;flex-wrap:wrap;gap:8px;align-items:end}
label{display:block;font-size:14px;color:var(--soft);margin-bottom:10px}
.row label{margin:0;flex:1 1 130px}
input,select,textarea{display:block;width:100%;min-height:46px;margin-top:2px;padding:9px 10px;font:inherit;color:var(--ink);background:#fff;border:1px solid #9aa6b8;border-radius:6px}
button{min-height:46px;padding:8px 18px;font:inherit;font-weight:600;color:#fff;background:var(--brand);border:1px solid var(--brand);border-radius:6px;cursor:pointer}
button.plain{background:#fff;color:var(--brand)}
button.danger{background:#fff;color:var(--late);border-color:var(--late)}
button:disabled{opacity:.55}
:focus-visible{outline:3px solid #7aa7f0;outline-offset:2px}
details{margin-bottom:12px}
summary{cursor:pointer;padding:10px 0;color:var(--brand)}
.flash{border-radius:8px;padding:10px 14px;margin:12px 0;white-space:pre-line;background:#e5f3ec;border:1px solid var(--good)}
.flash.bad{background:#fdeceb;border-color:var(--late)}
a.flash{display:block;color:inherit;text-decoration:none;background:#fff4dc;border-color:var(--soon)}
.log{margin:0;padding-inline-start:20px}.log li{margin-bottom:6px;overflow-wrap:anywhere}
.empty{color:var(--soft)}
table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
th{font-size:14px;font-weight:400;color:var(--soft)}th,td{text-align:start;padding:8px 6px;border-bottom:1px solid var(--line)}
tfoot td{font-weight:700;border:0}
.sale{display:flex;gap:10px;align-items:center;justify-content:space-between;padding:8px 0;border-bottom:1px solid var(--line)}
.sale div{overflow-wrap:anywhere;min-width:0}.sale strong{white-space:nowrap}.sale button{min-height:40px;padding:4px 12px}
.sale form{margin-inline-start:auto}
.later{display:none}form:has(option.wait:checked) .later{display:block}
.me-now{margin-top:28px;font-size:14px}
"""
SCRIPT = """
function upload(form,file,state,button){  // straight to the shop's Google Drive, then the form goes on with the file's id
  var ask=new URLSearchParams({csrf:form.elements.csrf.value,name:file.name,size:file.size,kind:file.type||''});
  var stay=function(e){e.preventDefault()},text=button.textContent;
  button.disabled=true;state.textContent='جارٍ الرفع…';window.addEventListener('beforeunload',stay);
  fetch('/site/upload',{method:'POST',body:ask}).then(function(r){return r.text().then(function(t){if(!r.ok)throw r.status===422?t:'';return t})}).then(function(url){
    return new Promise(function(done,fail){
      var x=new XMLHttpRequest();x.open('PUT',url);
      x.upload.onprogress=function(p){if(p.lengthComputable)state.textContent='جارٍ الرفع: '+Math.floor(p.loaded*100/p.total)+'%. لا تغلق الصفحة.'};
      x.onload=function(){try{if(x.status>201)throw 0;done(JSON.parse(x.responseText).id)}catch(e){fail('')}};
      x.onerror=function(){fail('')};x.send(file);
    });
  }).then(function(id){
    form.elements.design.value=id;state.textContent='تم رفع الملف. جارٍ الحفظ…';
    window.removeEventListener('beforeunload',stay);button.disabled=false;form.requestSubmit(button);
  }).catch(function(why){
    window.removeEventListener('beforeunload',stay);button.disabled=false;button.textContent=text;
    state.textContent=(typeof why==='string'&&why)||'لم يُرفع الملف. حاول مرة أخرى، أو احفظ الآن بدون ملف وارفعه لاحقًا.';
  });
}
document.addEventListener('change',function(e){
  if(e.target.matches('[data-design]')){e.target.form.elements.design.value='';e.target.form.querySelector('[data-state]').textContent=''}
});
document.addEventListener('submit',function(e){
  var pick=e.target.querySelector('[data-design]');
  if(pick&&pick.files[0]&&!e.target.elements.design.value&&pick.offsetParent){
    e.preventDefault();upload(e.target,pick.files[0],e.target.querySelector('[data-state]'),e.submitter||e.target.querySelector('button'));return;
  }
  var b=e.submitter,m=(b&&b.dataset.confirm)||'',s=e.target.querySelector('select[name=stage]');
  if(s&&s.value==='جاهز')m=s.dataset.ready;
  if(m&&!confirm(m)){e.preventDefault();return}
  if(b&&b.dataset.wait)b.textContent=b.dataset.wait;
  setTimeout(function(){document.querySelectorAll('button').forEach(function(x){x.disabled=true})},0);
});
var about=document.getElementById('about');
if(about){
  var usual=about.textContent,kinds=document.querySelectorAll('input[name=kind]'),other=kinds[kinds.length-1];
  var tell=function(){
    var kind=(document.querySelector('input[name=kind]:checked')||{}).value,shop=kind==='للمطبعة',none=shop||kind==='تصليح';
    about.textContent=other.checked||shop?'ما هو العمل؟ اكتبه بالتفصيل مع المقاس والعدد':none?'ما الذي يحتاج إلى تصليح أو تعديل؟':usual;
    document.getElementById('money').hidden=none;document.querySelector('input[name=price]').required=!none;
    document.getElementById('who').hidden=shop;document.querySelector('input[name=name]').required=!shop;
    document.getElementById('call').hidden=shop;
  };
  kinds.forEach(function(k){k.addEventListener('change',function(){tell();if(other.checked)document.querySelector('textarea[name=work]').focus()})});
  tell();
}
try{  // a transfer is news on this device until its order is opened
  document.querySelectorAll('[data-seen]').forEach(function(x){localStorage.setItem('seen-'+x.dataset.seen,'1')});
  document.querySelectorAll('[data-new]').forEach(function(x){if(localStorage.getItem('seen-'+x.dataset.new))x.remove()});
}catch(e){}
window.addEventListener('pageshow',function(e){if(e.persisted)location.reload()});
var talk=document.querySelector('.chat'),say=document.querySelector('form.say');
function bubble(who,text){var p=document.createElement('p');p.className=who;p.textContent=text;talk.append(p);scrollTo(0,document.body.scrollHeight);return p}
if(say){
  var box=say.elements.text,go=say.querySelector('button[data-wait]');
  scrollTo(0,document.body.scrollHeight);
  box.addEventListener('keydown',function(e){if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&matchMedia('(hover:hover)').matches){e.preventDefault();say.requestSubmit()}});
  document.querySelectorAll('[data-say]').forEach(function(b){b.addEventListener('click',function(){if(!go.disabled){box.value=b.dataset.say;say.requestSubmit()}})});
  say.addEventListener('submit',function(e){
    e.preventDefault();e.stopPropagation();
    var text=box.value.trim();if(!text||go.disabled)return;
    var body=new URLSearchParams(new FormData(say)),mine=bubble('me',text),wait=bubble('shop wait','يكتب…');
    box.value='';go.disabled=true;
    fetch(say.getAttribute('action'),{method:'POST',body:body}).then(function(r){if(!r.ok)throw 0;return r.text()}).then(function(html){
      var next=new DOMParser().parseFromString(html,'text/html'),form=next.querySelector('form.say'),told=next.querySelector('.flash'),all=next.querySelectorAll('.chat .me');
      if(!form)throw 0;
      wait.remove();
      if(all.length&&all[all.length-1].textContent.trim()===text)talk.innerHTML=next.querySelector('.chat').innerHTML;
      if(told)bubble('shop',told.textContent);
      ['csrf','op'].forEach(function(n){say.elements[n].value=form.elements[n].value});
      scrollTo(0,document.body.scrollHeight);
    }).catch(function(){wait.remove();mine.remove();box.value=text;bubble('shop bad','لم يصل الرد. اضغط «إرسال» مرة أخرى، ولن يتكرر الحفظ.')
    }).then(function(){go.disabled=false;box.focus()});
  });
}
"""
LOGIN_SCRIPT = """
var t=location.hash.slice(1),p=document.getElementById('state');
if(t){history.replaceState(null,'',location.pathname);p.textContent='جارٍ الدخول…';
fetch('/site/login',{method:'POST',body:t}).then(function(r){
  if(r.ok)location.replace('/site');else p.textContent='هذا الرابط لا يعمل. اضغط الزر لتطلب رابطًا جديدًا.';
}).catch(function(){p.textContent='تعذّر الاتصال. افتح الرابط من واتساب مرة أخرى.'})}
"""


def sign(secret, kind, phone, seconds):
    """A signed "kind.phone.expiry": the link sent on WhatsApp, or the cookie it is exchanged for."""
    body = f"{kind}.{phone[1:]}.{int(time.time()) + seconds}"
    return f"{body}.{digest(secret, body)}"


def digest(secret, body):
    return hmac.new(secret.encode(), b"staff-site:" + body.encode(), hashlib.sha256).hexdigest()


def signed_phone(secret, kind, token):
    """The phone a valid, unexpired token was made for, or None."""
    match = re.fullmatch(r"((login|session)\.(9725[0-9]{8})\.([0-9]{1,12}))\.([0-9a-f]{64})", token)
    if not match or match[2] != kind or not hmac.compare_digest(match[5], digest(secret, match[1])):
        return None
    return "+" + match[3] if int(match[4]) >= time.time() else None


def short_code(secret, phone=""):
    """The word in the managers' one short link, or in a designer's own. Derived, so it is written nowhere; a new number here changes it."""
    value, letters = int(digest(secret, f"short-link:1{phone}"), 16), "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(letters[value // len(letters) ** place % len(letters)] for place in range(8))


def stamp(job):
    """Changes with the order's own data, so that a page opened before someone else's edit does not undo it."""
    return hashlib.sha256(f"{job.name}|{job.amount}|{job.detail}|{job.due}".encode()).hexdigest()[:12]


def day_text(day):
    return f"{day[8:]}/{day[5:7]}/{day[:4]}" if re.fullmatch(r"\d{4}-\d\d-\d\d", day) else day


def page(title, body, nonce, nav="", flash=None, script=SCRIPT):
    notice = f'<p class="flash{"" if flash[0] else " bad"}" role="status">{escape(flash[1])}</p>' if flash else ""
    return (f'<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title>'
            f"<style>{STYLE}</style></head><body><header><div><b>{'<a href="/site/home">مطبعة السلام</a>' if nav else "مطبعة السلام"}</b>{nav}</div></header>"
            f'<main>{notice}{body}</main><script nonce="{nonce}">{script}</script></body></html>')


def names_page(nonce, code, people):
    """After the short link: choose who is using this browser, once."""
    buttons = "".join(f'<button name="who" value="{phone[1:]}">{escape(name)}</button>' for phone, name in people)
    return page("مطبعة السلام", '<h1>من يستعمل هذا الجهاز؟</h1><form method="post" action="/site/enter">'
                f'<input type="hidden" name="code" value="{code}"><div class="row big">{buttons}</div></form>'
                '<p class="empty">اختر اسمك أنت. كل تحديث من هذا الجهاز يُسجَّل بهذا الاسم.</p>', nonce)


def login_page(nonce, wrong=False):
    return page("مطبعة السلام", '<h1>دخول العاملين</h1>'
                + ('<p class="flash bad" role="alert">الرمز غير صحيح. تأكد من الأحرف وحاول مرة أخرى.</p>' if wrong else "")
                + '<form method="post" action="/site/enter"><div class="row"><label>رمز المطبعة'
                '<input name="code" dir="ltr" required maxlength="20" autocapitalize="none" autocomplete="off" spellcheck="false"></label>'
                '<button>دخول</button></div></form><p id="state">أو اطلب رابطك من واتساب:</p>'
                f'<p><a class="act wa" href="{ASK_LINK}">اطلب الرابط من واتساب</a></p>'
                "<p>1. اضغط الزر، ثم اضغط «إرسال» في واتساب.<br>2. افتح الرابط الذي يصلك في المحادثة.</p>"
                '<p class="empty">يعمل فقط من رقم هاتف مسجّل في المطبعة.</p>', nonce, script=LOGIN_SCRIPT)


class Site:
    """Pages for one signed-in person. A designer sees only the orders they hold, and no money during design."""

    def __init__(self, entries, view, manager, holds, who, person, staff, today, csrf, normalize, nonce, flash=None):
        self.entries, self.view, self.manager, self.holds = entries, view, manager, holds
        self.who, self.person, self.staff, self.today = who, person, staff, today
        self.csrf, self.normalize, self.nonce, self.flash = csrf, normalize, nonce, flash
        self.former = former_customers(entries, normalize)
        self.me = ""  # the phone of the person signed in
        self.back = "1"  # where a button on a card returns to: all orders, or "mine"
        self.hired = {}  # phone, or name without one, of the workers whose days are counted -> (name in the workers' list, role)
        self.spelled = {}  # phone -> the name as it was written
        self.others = {}  # name of a worker without a registered number, by its normalized form
        self.sent_from = ""  # the same for the forms of a page that shows one part of the sales
        self.managers = []  # (name, how it is spelled) of those a possible deal can be handed to
        self.uploads = False  # the shop's Google Drive is connected
        self.approver = False  # may turn a possible deal into an order
        self.crew = False  # a worker who makes and installs signs: only the orders handed to them, no new ones and no money

    def warning(self, job):
        """What to confirm before "ready", which tells the customer unless they are from before these messages."""
        return "" if self.normalize(job.name) in self.former | {self.normalize(SHOP)} else READY_WARNING

    def visible(self, job):
        return self.manager or is_open(job, self.view) and self.holds(job)

    def order(self, number):
        return next((job for job in self.view["jobs"] if order_number(job) == number and self.visible(job)), None)

    def money(self, job):
        return self.manager or not self.crew and self.view["statuses"][job.key] != "تصميم"

    def work(self, job):
        return without_money(order_work(job)) if self.crew else order_work(job)

    def todo(self, job):
        """What a worker has to do now with an order they hold."""
        sign, stage = "قارمة" in order_work(job), self.view["statuses"][job.key]
        make = "صنع القارمة وتجهيزها" if sign else "تجهيز الشغل"
        return ("التصليح أو التعديل المكتوب" if order_work(job).startswith(REPAIR) and stage != "تركيب" else
                {"طباعة": f"متابعة الطباعة، ثم {make}", "جاهز": "تسليم الشغل للزبون",
                 "تركيب": "تركيب القارمة عند الزبون" if sign else "التركيب عند الزبون"}.get(stage, make))

    def coming(self):
        """The signs still being designed, for a worker to know what is next. Nothing to press, and no money."""
        jobs = [job for job in self.view["jobs"] if order_number(job) and is_open(job, self.view)
                and job.key not in self.view["frozen"] and self.view["statuses"][job.key] == "تصميم" and "قارمة" in order_work(job) and not self.holds(job)]
        return sorted(jobs, key=lambda job: (job.due or "9999", order_number(job)))

    def links(self):
        """The sections this person may open."""
        return [("/site", "الطلبات")] + ([("/site/approve", "انتهت، بانتظار موافقتي"), ("/site/purse", "المال معي")] if self.collects() else []) + ([("/site/closed", "الطلبات المنتهية")] if self.manager else []) + ([("/site/mine", "في مسؤوليتي"), ("/site/money", "بانتظار الدفع")] if self.manager else []) + ([] if self.crew else [("/site/new", "طلب جديد"), ("/site/sales", "الطلبات السريعة")]) + ([("/site/deals", "صفقات محتملة"), ("/site/stock", "المخزون"), ("/site/memo", "مذكراتي")] if self.manager else []) + [
                 ("/site/chat", "محادثة")] + ([("/site/workers", "العمال"), ("/site/today", "ماذا أُنجز")] if self.manager else [])

    def home(self):
        """The main page: every section as a square, with what is waiting there."""
        jobs = [job for job in self.view["jobs"] if is_open(job, self.view) and self.visible(job) and job.key not in self.view["frozen"]]
        notes = {"/site": f"{len(jobs)} قيد العمل", "/site/new": "زبون جديد أو طلب", "/site/chat": "اكتب أو اسأل"}
        if self.manager:
            owing = sum(balance > 0 for _, balance in self.view["balances"].values()) + len(self.view["unpaid"]) + len(self.view["awaiting"])
            here = sum(day == self.today and not entry.detail.endswith(ABSENT) for (_, day), entry in self.view["attendance"].items())
            notes |= {"/site/purse": purse_text(purse_total(self.view, self.me)), "/site/approve": f"{len(self.to_approve())} للموافقة", "/site/closed": f"{len(self.finished())} طلب", "/site/stock": "الموجود والمستعمل", "/site/memo": f"{len(self.my_memos())} مكتوبة", "/site/deals": f"{len(self.view['deals'])} بانتظار الموافقة", "/site/mine": f"{sum(map(self.holds, jobs)) + len(self.my_deals())} عندك", "/site/money": f"{owing} للمتابعة",
                      "/site/workers": f"حضر اليوم {here} من {len(self.hired)}",
                      "/site/today": f"{len({entry.key for entry in self.entries if entry.day == self.today and not entry.kind.startswith('reminder')})} تسجيل اليوم"}
        if not self.crew:
            notes["/site/sales"] = "بيع سريع والصندوق"
        colors = {"/site": "#1c4587", "/site/approve": "#b45309", "/site/purse": "#14532d", "/site/closed": "#2f5d50", "/site/mine": "#17233a", "/site/money": "#b3261e", "/site/new": "#17694a", "/site/sales": "#8a5300",
                  "/site/chat": "#0f6674", "/site/deals": "#a1336b", "/site/stock": "#3f6212", "/site/memo": "#7a4a1e", "/site/workers": "#6b4fa0", "/site/today": "#4a5568"}
        return self.page("مطبعة السلام", '<h1>القائمة الرئيسية</h1><nav class="tiles people">' + "".join(
            f'<a href="{path}" style="background:{colors[path]}"><strong>{name}</strong>{notes[path]}</a>' for path, name in self.links()) + "</nav>", "/site/home")

    def page(self, title, body, current=""):
        nav = "".join(f'<a href="{path}"{" aria-current=page" if path == current else ""}>{name}</a>' for path, name in self.links())
        me = escape(self.staff.get(self.me, ""))
        change = ' — <a href="/site/who">لست أنت؟ غيّر الاسم</a>' if self.manager else ""
        foot = f'<p class="empty me-now">أنت داخل باسم: {me}{change}</p>' if me else ""
        return page(title, body + foot, self.nonce, nav, self.flash)

    def form(self, action, inner):
        if self.sent_from and 'name="back"' not in inner:
            inner += f'<input type="hidden" name="back" value="{self.sent_from}">'
        return (f'<form method="post" action="{action}"><input type="hidden" name="csrf" value="{self.csrf}">'
                f'<input type="hidden" name="op" value="{secrets.token_hex(8)}">{inner}</form>')

    def freeze(self, job, back=""):
        """The button that stops the work on an order for now, or brings it back. Only for managers, and only before delivery."""
        if not self.manager or not order_number(job) or not is_open(job, self.view) or self.view["statuses"][job.key] == DELIVERED:
            return ""
        number, hidden = order_number(job), f'<input type="hidden" name="back" value="{back}">' if back else ""
        return self.form(f"/site/order/{number}", hidden + (
            f'<button name="freeze" value="0" data-confirm="إرجاع طلب {number} إلى العمل في مرحلة {self.view["statuses"][job.key]}؟">إرجاع طلب {number} إلى العمل</button>'
            if job.key in self.view["frozen"] else
            '<div class="row"><label>لماذا يتوقف الشغل؟<select name="reason" required><option value="">اختر السبب</option>'
            + "".join(f"<option>{reason}</option>" for reason in FREEZE_REASONS) + '<option value=" ">سبب آخر</option></select></label>'
            '<label>تفاصيل السبب، إن أردت<input name="why" maxlength="200"></label>'
            f'<button class="plain" name="freeze" value="1" data-confirm="تجميد طلب {number}؟ يتوقف الشغل عليه حتى ترجعه، ويبقى حساب الزبون كما هو.">تجميد طلب {number}</button></div>'))

    def design_field(self, chosen="", required=False, extra=""):
        """Choosing a design file. The script sends it to Google when the form is submitted, and only its id comes here."""
        if not self.uploads:
            return ""
        name = chosen.split(" | ", 1)[-1] if " | " in chosen else ""
        return (f'<div{extra}><label>ملف التصميم للطباعة{"" if required else "، إن وُجد"}<input type="file" data-design{" required" if required else ""}></label>'
                f'<input type="hidden" name="design" value="{escape(chosen) if name else ""}">'
                f'<p class="empty" data-state role="status">{f"الملف مرفوع: {escape(name)}" if name else ""}</p></div>')

    def design_links(self, key):
        """A button for the newest file; earlier ones are folded away, so nobody prints an old one by mistake."""
        files = self.view["designs"].get(key, [])
        def link(entry, text, style):
            _, file, name = design_parts(entry)
            return (f'<p><a class="{style}" href="https://drive.google.com/uc?export=download&amp;id={escape(file)}" target="_blank" rel="noopener noreferrer">{text}</a> '
                    f'<bdi>{escape(name)}</bdi><br><span class="empty">رفعه {escape(self.person(entry.source))} في {day_text(entry.day)}</span></p>')
        if not files:
            return ""
        older = "".join(link(entry, "تنزيل", "") for entry in files[1:])
        return link(files[0], "تنزيل التصميم", "act") + (f"<details><summary>ملفات أقدم ({len(files) - 1})</summary>{older}</details>" if older else "")

    def design_add(self, key, action, hidden="", unfolded=False):
        field, before = self.design_field(required=True), self.view["designs"].get(key)
        return "" if not field else (f'<details{" open" if unfolded and not before else ""}>'
                                     f'<summary{"" if before else " class=act"}>{"رفع ملف أحدث" if before else "رفع ملف التصميم"}</summary>'
                                     + self.form(action, hidden + field + "<button>رفع الملف</button>") + "</details>")

    def collects(self):
        """One of those with whom all the money ends."""
        return self.me in COLLECTORS

    def paid_buttons(self, field, value, amount, name, more="", finished=False):
        """One press for a payment in full, in cash or by transfer; anyone but the collector is told who confirms it."""
        word = "استلمت الدفع" if self.collects() else "تم الدفع"
        after = "" if self.collects() else f" يبقى الطلب مفتوحًا حتى يؤكد {collector_name(self.view['phones'])} أن المبلغ عنده."
        return f'<input type="hidden" name="{field}" value="{value}">{more}<div class="row big">' + "".join(
            f'<button class="yes" name="method" value="{method}" data-confirm="{escape(name)} دفع {amount:,} ₪ {method}{" وانتهى الشغل" if finished else ""}؟{escape(after)}">{word} {method}</button>'
            for method in ("كاش", "تحويل")) + "</div>"

    def pay_now(self, job, back=""):
        """The whole rest of one order."""
        due = self.view["dues"].get(job.key, 0)
        return "" if not order_number(job) or not due or not is_open(job, self.view) or not self.money(job) else self.form(
            f"/site/order/{order_number(job)}", self.paid_buttons("pay", due, due, job.name, f'<input type="hidden" name="back" value="{back}">' if back else ""))

    def taken(self, key, back=""):
        """Payments of an order that someone else took: the collector confirms them, others see that they wait."""
        cards = ""
        for paid, covered in self.view["awaiting"].values():
            if key in covered:
                cards += self.confirm_box(paid, back)
        return cards

    def confirm_box(self, paid, back=""):
        by, hidden = self.person(paid.source), f'<input type="hidden" name="back" value="{back}">' if back else ""
        return (f'<div class="flash"><b>دُفع {paid.amount:,} ₪، بانتظار {"تأكيدك" if self.collects() else f"تأكيد {escape(collector_name(self.view["phones"]))}"}</b><br>'
                f'{escape(payment_text(paid))}. {f"سجّله {escape(by)} في " if by else ""}{day_text(paid.day)}.'
                + (self.form("/site/money", hidden + f'<button class="yes" name="received" value="{escape(paid.key)}" data-confirm="المبلغ {paid.amount:,} ₪ من {escape(paid.name)} صار عندك؟">استلمت الدفع {paid.amount:,} ₪</button>')
                   + self.form("/site/money", hidden + f'<button class="plain" name="missing" value="{escape(paid.key)}" data-confirm="لم تستلم {paid.amount:,} ₪ بعد؟ يبقى الطلب هنا{escape(f"، وتصل رسالة إلى {by}" if by else "")}.">لم أستلمه</button>')
                   if self.collects() else "")
                + (f"<br><span class=late>لم يصل المبلغ حتى {day_text(self.view['missing'][paid.key].day)}</span>" if paid.key in self.view["missing"] else "") + "</div>")

    def to_approve(self):
        """Cards of all finished work whose money the collector did not confirm: orders, then quick sales."""
        cards = []
        for job in self.view["jobs"]:
            if not order_number(job) or not is_open(job, self.view) or self.view["statuses"][job.key] != DELIVERED:
                continue
            if job.key in self.view["later"] and job.key not in self.view["held"]:
                continue  # moved to the waiting-for-payment page
            number, promise = order_number(job), self.view["promises"].get(self.normalize(job.name))
            ask = self.pay_now(job, "approve")
            if ask:
                due, back = self.view["dues"][job.key], '<input type="hidden" name="back" value="approve">'
                ask = (f"<p>هل استلمت الباقي، {due:,} ₪؟</p>{ask}<p><b>أو استلمت جزءًا منه؟</b></p>" + self.form(f"/site/order/{number}", (
                    f'{back}<div class="row"><label>كم استلمت؟<input name="pay" inputmode="numeric" required placeholder="من {due:,}"></label>'
                    '<label>طريقة الدفع<select name="method"><option>كاش</option><option>تحويل</option></select></label>'
                    f'<button data-confirm="استلمت المبلغ المكتوب من {escape(job.name)}؟">حفظ المبلغ</button></div>'))
                    + "<details><summary>لم يدفع كل المبلغ؟</summary>" + self.form(f"/site/order/{number}", back + self.date_field(promise.due if promise else ""))
                    + self.form(f"/site/order/{number}", f'{back}<button class="plain" name="later" value="1" data-confirm="نقل الطلب {number} إلى «بانتظار الدفع»؟ يبقى {due:,} ₪ على {escape(job.name)}.">نقل إلى «بانتظار الدفع»</button>') + "</details>")
            cards.append(f'<div class="card"><a class="open" href="/site/order/{number}"><b>{number} — {escape(job.name)}</b><p>{escape(order_work(job))}</p>'
                         f'<div class="facts"><span>السعر {job.amount:,} ₪</span>{"".join(self.payment(job))}</div></a>{self.taken(job.key, "approve")}{ask}</div>')
        cards += [f'<div class="card"><b>{escape(paid.name)}</b>{self.confirm_box(paid, "approve")}</div>' for paid, _ in self.view["awaiting"].values() if paid.kind == "sale_paid"]
        owing = {sale.key for sale in self.view["unpaid"]}
        return cards + [self.quick_cards([work], "approve") for key, work in self.view["quick"].items() if work[2] and key in owing]

    def approve_page(self):
        cards = self.to_approve()
        return self.page("بانتظار موافقتي", f'<h1>انتهت، بانتظار موافقتك: {len(cards)}</h1><p class="empty">إذا استلمت الدفع وافق، فينتقل الطلب إلى «الطلبات المنتهية». إذا استلمت جزءًا فاكتبه، ويبقى الطلب هنا في مسؤوليتك حتى يُدفع الباقي، أو تنقله إلى «بانتظار الدفع».</p>'
                         + (f'<div class="grid">{"".join(cards)}</div>' if cards else '<p class="empty">لا يوجد شيء بانتظارك الآن.</p>')
                         + '<p><a class="act" href="/site/closed">الطلبات المنتهية</a></p>', "/site/approve")

    def purse_page(self):
        """The money this collector holds: which orders it came from, and what was taken off it."""
        lines, total = list(self.view["purses"].get(self.me, {}).values()), purse_total(self.view, self.me)
        def origin(entry):
            if entry.kind in {"sale", "sale_paid"}:
                return f"طلب سريع: {escape(payment_text(entry).rpartition(' | ')[0])} — {escape(entry.name)}"
            order = re.match(r"طلب رقم (\d+)", entry.detail)
            return (f'<a href="/site/order/{order[1]}">طلب {order[1]}</a>' if order else "دفعة على الحساب") + f" — {escape(entry.name)}"
        def drop(entry):
            return "" if entry.kind == "purse_count" else "<details><summary>لم تستلمه؟</summary>" + self.form("/site/purse", (
                f'<button class="danger" name="nottaken" value="{escape(entry.key)}" data-confirm="حذف {entry.amount:,} ₪ من المال الذي معك؟ يرجع المبلغ على {escape(entry.name)}، وينتقل إلى «بانتظار الدفع».">حذف المبلغ</button>')) + "</details>"
        came = "".join(f"<li><b>{amount:,} ₪</b> — {'المبلغ الذي كتبته عند التصحيح' if entry.kind == 'purse_count' else origin(entry)} — {day_text(entry.day)}{drop(entry)}</li>"
                       for entry, amount in reversed(lines) if entry.kind != "purse_out")
        gone = "".join(f'<div class="card"><b>{entry.amount:,} ₪ — {escape(entry.detail.replace(" | ", "، "))}</b><div class="facts"><span>{day_text(entry.day)}</span></div><details><summary>سُجّل بالخطأ؟</summary>'
                       + self.form("/site/purse", f'<button class="danger" name="void" value="{escape(entry.key)}" data-confirm="إلغاء هذا الخصم، {entry.amount:,} ₪؟ يرجع المبلغ إلى المال الذي معك.">إلغاء الخصم</button>') + "</details></div>"
                       for entry, _ in reversed(lines) if entry.kind == "purse_out")
        income, spent = sum(amount for _, amount in lines if amount > 0), -sum(amount for _, amount in lines if amount < 0)
        bank = sum(entry.amount for entry in self.view["wired"] if entry.day[:7] == self.today[:7])
        others = "".join(f"<p>مع {escape(self.person(phone))}: <b>{purse_text(purse_total(self.view, phone))}</b></p>" for phone in COLLECTORS if phone != self.me)
        amount = '<label>المبلغ بالشيكل<input name="amount" inputmode="numeric" required></label>'
        def spend(title, what, field):
            return f'<div class="box"><h2>{title}</h2>' + self.form("/site/purse", f'<input type="hidden" name="what" value="{what}"><div class="row">{field}{amount}<button>خصم</button></div>') + "</div>"
        workers = "".join(f"<option>{escape(name)}</option>" for name, _ in self.hired.values())
        return self.page("المال معي", (
            f'<h1>معك الآن: {purse_text(total)}</h1><p>استلمت {income:,} ₪، وخُصم منها {spent:,} ₪.</p>'
            + (f'<p class="late">دُفع {-total:,} ₪ أكثر مما استلمت. الدفعات القادمة تغطي هذا المبلغ أولًا.</p>' if total < 0 else "") + others
            + (f'<p class="empty">وصل هذا الشهر بالتحويل إلى البنك {bank:,} ₪، وهو غير محسوب هنا.</p>' if bank else "")
            + spend("قبضة عامل", WAGE, f'<label>العامل<select name="about" required><option value="">اختر الاسم</option>{workers}</select></label>')
            + spend("شراء للمخزون", STOCK_BUY, '<label>ماذا اشتريت؟<input name="about" required minlength="2" maxlength="200"></label>')
            + '<p class="empty">الكمية التي وصلت تُضاف من صفحة <a href="/site/stock">المخزون</a>.</p>'
            + spend("مشتريات أو أي شيء يلزم المطبعة", OTHER_COST, '<label>ماذا، أو لماذا؟<input name="about" required minlength="2" maxlength="200"></label>')
            + f'<h2>من أين المال</h2>' + (f'<ul class="log">{came}</ul>' if came else '<p class="empty">لم تُسجَّل باسمك دفعات بعد.</p>')
            + "<h2>ما خُصم منه</h2>" + (f'<div class="grid">{gone}</div>' if gone else '<p class="empty">لم يُخصم شيء.</p>')
            + "<details><summary>المبلغ غير صحيح؟</summary>" + self.form("/site/purse", (
                '<div class="row"><label>كم معك فعلًا الآن؟<input name="counted" inputmode="numeric" required></label><button class="plain" data-confirm="يبدأ الحساب من هذا المبلغ من جديد. حفظ؟">حفظ المبلغ الصحيح</button></div>')) + "</details>"
        ), "/site/purse")

    def finished(self):
        """Orders that were delivered, paid and confirmed, the last one first."""
        jobs = [job for job in self.view["jobs"] if order_number(job) and self.view["statuses"][job.key] == DELIVERED and not is_open(job, self.view)]
        return sorted(jobs, key=lambda job: (self.view["updates"].get(job.key, job.day), order_number(job)), reverse=True)

    def finished_page(self, back=0):
        jobs, size = self.finished(), 50
        cards = "".join(f'<div class="card"><a class="open" href="/site/order/{order_number(job)}"><b>{order_number(job)} — {escape(job.name)}</b><p>{escape(order_work(job))}</p>'
                        f'<div class="facts"><span>انتهى في {day_text(self.view["updates"].get(job.key, job.day))}</span>'
                        f'<span class="good">{free_text(job) if free(job) else f"مدفوع {job.amount:,} ₪"}</span></div></a></div>' for job in jobs[back * size:(back + 1) * size])
        more = (f'<a class="act" href="/site/closed?d={back - 1}">الأحدث</a> ' if back else "") + (f'<a class="act" href="/site/closed?d={back + 1}">الأقدم</a>' if len(jobs) > (back + 1) * size else "")
        return self.page("الطلبات المنتهية", f'<h1>الطلبات المنتهية: {len(jobs)}</h1>' + (f'<div class="grid">{cards}</div><p>{more}</p>' if cards else '<p class="empty">لا يوجد طلب منتهٍ هنا.</p>'), "/site/closed")

    def drop(self, job, back="1"):
        """Take an order out of the lists: a cancellation, which stays in the log. Only for managers."""
        if not self.manager or not order_number(job) or not is_open(job, self.view) or self.view["statuses"][job.key] == DELIVERED and not self.view["dues"].get(job.key) and not free(job):
            return ""
        number, due = order_number(job), self.view["dues"].get(job.key, 0)
        paid = 0 if free(job) else job.amount - due
        ask = (f"حذف طلب {number}، {escape(job.name)}؟ يخرج من قائمة الطلبات ولا يمكن إرجاعه."
               + (f" يُخصم الباقي {due:,} ₪ من حساب الزبون." if due else "") + (f" ما دفعه، {paid:,} ₪، يبقى مسجّلًا." if paid > 0 else ""))
        return self.form(f"/site/order/{number}", f'<input type="hidden" name="back" value="{back}">'
                         f'<button class="danger" name="cancel" value="1" data-confirm="{ask}">حذف الطلب {number}</button>')

    def why(self, job):
        """Why an order is frozen, as this person may read it."""
        reason = why_frozen(job, self.view)
        return escape(reason if self.money(job) else without_money(reason))

    def due(self, job):
        """The delivery date; an order past its date, or given more time, says that it is still being worked on."""
        if self.view["statuses"][job.key] in {DELIVERED, CANCELLED}:
            return ""
        if job.key in self.view["frozen"]:
            return f'<span class="soon">مجمّد منذ {day_text(self.view["frozen"][job.key].day)}، في مرحلة {self.view["statuses"][job.key]}</span>' + (f"<span>السبب: {self.why(job)}</span>" if self.why(job) else "")
        first = next((entry.due for entry in self.entries if entry.due and (entry.key == job.key or entry.kind == "reschedule"
                      and same_order(entry.detail, job))), "")
        return self.when(job.due) + ("" if not job.due or job.due <= first and job.due >= self.today else '<span class="soon">ما زال قيد العمل'
                                     + (f"، مُدّد وكان موعده {day_text(first)}" if job.due > first else "") + "</span>")

    def when(self, due):
        if not due:
            return "<span>بلا موعد</span>"
        tomorrow = (date.fromisoformat(self.today) + timedelta(days=1)).isoformat()
        if due < self.today:
            return f'<span class="late">متأخر منذ {day_text(due)}</span>'
        if due <= tomorrow:
            return f'<span class="soon">التسليم {"اليوم" if due == self.today else "غدًا"}</span>'
        return f"<span>التسليم {day_text(due)}</span>"

    def handed(self, job):
        """The entry with which someone else gave this order to the person signed in, or None."""
        name = self.view["handlers"].get(job.key)
        if not name or not self.holds(job) or self.normalize(name) != self.normalize(self.who(job)):
            return None
        entry = next(entry for entry in reversed(self.entries) if entry.kind == "handler"
                     and same_order(entry.detail.split(" | ", 2)[2], job))
        return entry if entry.source != self.me else None

    def news(self, jobs):
        lines = ""
        for job in jobs:
            entry = self.handed(job)
            if entry:
                lines += (f'<a class="flash" data-new="{escape(entry.key)}" href="/site/order/{order_number(job)}">'
                          f"<b>تم تحويل طلب إليك</b><br>طلب {order_number(job)} — {escape(job.name)}. "
                          f"حوّله {escape(self.person(entry.source))} في {day_text(entry.day)}. اضغط لفتحه.</a>")
        return lines

    def tasks(self, mine=False):
        """The shop's own open work, by date: all of it for a manager, for others what names them."""
        me = self.normalize(self.staff.get(self.me, ""))
        return sorted(((number, task) for number, task in self.view["tasks"].items()
                       if self.manager and not mine or me and me in self.normalize(task_parts(task)[1])),
                      key=lambda item: (item[1].due or "9999", item[0]))

    def task_section(self, tasks):
        cards = "".join(
            f'<div class="card"><b>شغل {number}</b><div>{escape(task_parts(task)[1])}</div><div class="facts">{self.when(task.due)}</div><div class="go">'
            + self.form("/site/task", f'<input type="hidden" name="back" value="{self.back}"><button name="done" value="{number}" data-confirm="شغل {number}: خلص؟">خلص</button>') + "</div>"
            + (("<details><summary>اجعله بطاقة طلب</summary>" + self.form("/site/task", (
                f'<input type="hidden" name="back" value="{self.back}"><label>اسم الزبون إذا كان تصليحًا له. اتركه فارغًا إذا كان الشغل للمطبعة نفسها'
                '<input name="customer" maxlength="120" list="names"></label>'
                f'<button class="plain" name="move" value="{number}">افتح البطاقة</button>')) + "</details>") if self.manager else "") + "</div>"
            for number, task in tasks)
        known = f'<datalist id="names">{self.known_names()}</datalist>' if self.manager else ""
        return f'<h2 id="tasks">أعمال أخرى بدون طلب <span>({len(tasks)})</span></h2><div class="grid">{cards}</div>{known}' if tasks else ""

    def is_me(self, person):
        return bool(person) and self.normalize(person) == self.normalize(self.staff.get(self.me, ""))

    def quick_cards(self, jobs, back):
        """Quick work: who has it, passing it on, finishing it, and collecting its money. A worker sees no money."""
        cards, owing = "", {sale.key for sale in self.view["unpaid"]}
        for sale, person, done in jobs:
            hidden = f'<input type="hidden" name="back" value="{back}"><input type="hidden" name="job" value="{escape(sale.key)}">'
            owed, facts = sale.key in owing, [f"<span>عند {escape(person)}</span>" if not done else '<span class="good">خلص الشغل</span>']
            if not self.crew:
                facts.append(f"<span>لم يدفع، الباقي {sale.amount:,} ₪</span>" if owed else f'<span class="good">مدفوع {sale.amount:,} ₪</span>')
                if owed and sale.due:
                    facts.append(f'<span class="{"late" if sale.due < self.today else "soon"}">موعد الدفع {day_text(sale.due)}</span>')
                facts.append(f"<span>سجّله {escape(self.person(sale.source))} في {day_text(sale.day)}</span>")
                if self.last_edit(sale.key):
                    facts.append(f"<span>{self.last_edit(sale.key)}</span>")
            edit = "" if self.crew or not owed or not self.may_void(sale) else "<details><summary>تعديل المعلومات</summary>" + self.form("/site/sales", (
                f'<input type="hidden" name="back" value="{back}"><input type="hidden" name="seen" value="{stamp(sale)}">'
                f'<label>اسم الزبون<input name="name" required minlength="2" maxlength="120" value="{escape(sale.name)}"></label>'
                f'<label>الشغل<input name="work" required minlength="2" maxlength="300" value="{escape(sale.detail)}"></label>'
                f'<div class="row"><label>المبلغ بالشيكل<input name="amount" inputmode="numeric" required value="{sale.amount}"></label>'
                f'<label>موعد الدفع<input type="date" name="promise" value="{sale.due}"></label></div>'
                f'<button name="edit" value="{escape(sale.key)}">حفظ التعديل</button>')) + "</details>"
            finish = "" if done else '<div class="go">' + self.form("/site/quick", hidden + (
                f'<button name="done" value="1" data-confirm="خلص شغل {escape(sale.name)}؟">خلص الشغل</button>')) + "</div>"
            when = "" if self.crew or not owed else (
                f'<details{" open" if back.startswith("money") else ""}><summary>{"تغيير" if sale.due else "تحديد"} موعد الدفع</summary>'
                + self.form("/site/money", hidden + self.date_field(sale.due)) + "</details>")
            take = "" if self.crew or not owed else self.form("/site/sales", (
                f'<input type="hidden" name="back" value="{back}">'
                f'<input type="hidden" name="paid" value="{escape(sale.key)}"><br><label>كم استلمت؟ إذا كان أقل من {sale.amount:,} ₪، يُسجَّل الفرق خصمًا'
                f'<input name="got" inputmode="numeric" required value="{sale.amount}"></label><div class="row">' + "".join(
                    f'<button name="method" value="{method}" class="plain" data-confirm="استلمت المبلغ المكتوب {method} من {escape(sale.name)}؟ يُغلق البيع، وإذا كان المبلغ أقل من {sale.amount:,} ₪ فالفرق خصم.">{"استلمت الدفع" if self.collects() else "تم الدفع"} {method}</button>'
                    for method in ("كاش", "تحويل")) + "</div>"))
            give = "".join(f'<button class="plain" name="person" value="{escape(name)}" data-confirm="تحويل الشغل إلى {escape(name)}؟">{escape(name)}</button>'
                           for name in dict.fromkeys(self.staff.values()) if done or self.normalize(name) != self.normalize(person))
            undo = "<details><summary>إلغاء الطلبية</summary>" + self.form("/site/sales", (
                f'<input type="hidden" name="back" value="{back}">'
                f'<button class="danger" name="void" value="{escape(sale.key)}" data-confirm="إلغاء طلبية {escape(sale.name)} بمبلغ {sale.amount:,} ₪؟ الإلغاء نهائي، ولا يبقى عليه هذا المبلغ.">إلغاء الطلبية، {sale.amount:,} ₪</button>')) + "</details>" if (
                    owed and not self.crew and self.may_void(sale)) else ""
            cards += (f'<div class="card"><b>{escape(sale.name)}</b><p>{escape(without_money(sale.detail) if self.crew else sale.detail)}</p><div class="facts">{"".join(facts)}</div>'
                      f'{self.design_links(sale.key)}{finish}{self.design_add(sale.key, "/site/quick", hidden)}{take}{when}{edit}<details><summary>تحويل إلى شخص آخر</summary>{self.form("/site/quick", hidden + f"""<div class="row">{give}</div>""")}</details>{undo}</div>')
        return cards if back.startswith(("money", "approve")) else f'<div class="grid">{cards}</div>'

    def date_field(self, due):
        return (f'<div class="row"><label>متى سيدفع؟<input type="date" name="promise" required min="{self.today}" value="{due if due >= self.today else ""}"></label>'
                '<button class="plain">حفظ موعد الدفع</button></div>')

    def waiting(self):
        """Everyone who owes money: (payment date, amount, card), for customers' balances and waiting quick sales alike."""
        rows = []
        for key, (name, balance) in self.view["balances"].items():
            if balance <= 0:
                continue
            due = self.view["promises"][key].due if key in self.view["promises"] else ""
            orders = [job for job in self.view["jobs"] if order_number(job) and self.view["dues"].get(job.key) and self.normalize(job.name) == key]
            other = balance - sum(self.view["dues"][job.key] for job in orders)
            facts = "".join(f'<li><a href="/site/order/{order_number(job)}">طلب {order_number(job)}</a> — {escape(order_work(job))}<br>{escape(stage_text(job, self.view))}{" (" + self.why(job) + ")" if self.why(job) else ""}. '
                            f'السعر {job.amount:,} ₪، دفع {job.amount - self.view["dues"][job.key]:,} ₪، الباقي {self.view["dues"][job.key]:,} ₪'
                            f'<br><a href="/site/order/{order_number(job)}?edit=1#edit">تعديل طلب {order_number(job)}</a>{" — " + self.last_edit(job.key) if self.last_edit(job.key) else ""}</li>' for job in orders) + (f"<li>{'ديون أخرى' if orders else 'دين مسجّل بلا طلب'}: {other:,} ₪</li>" if other > 0 else "")
            got, phone = [row for row in self.view["receipts"] if row.kind == "receipt" and self.normalize(row.name) == key], self.view["phones"].get(key)
            info = (f'<span>الهاتف <a href="tel:0{phone[4:]}" dir="ltr">0{phone[4:]}</a></span>' if phone else "<span>الهاتف غير مسجّل</span>") + (
                f"<span>دفع حتى الآن {sum(row.amount for row in got):,} ₪، وآخر دفعة {got[-1].amount:,} ₪ في {day_text(got[-1].day)}</span>" if got else "<span>لم تُسجَّل له دفعات</span>") + (
                f'<span class="{"late" if due < self.today else "soon"}">موعد الدفع {day_text(due)}</span>' if due else "")
            hidden = f'<input type="hidden" name="back" value="{self.back}"><input type="hidden" name="name" value="{escape(name)}">'
            whole = "" if not orders else f'<input type="hidden" name="order" value="{order_number(orders[0])}">' if len(orders) == 1 and other <= 0 else (
                '<label>عن ماذا؟<select name="order"><option value="">كل الحساب</option>' + "".join(
                    f'<option value="{order_number(job)}">طلب {order_number(job)}، الباقي {self.view["dues"][job.key]:,} ₪</option>' for job in orders) + "</select></label>")
            take = self.form("/site/money", (
                f'{hidden}<div class="row"><label>كم استلمت؟<input name="got" inputmode="numeric" required placeholder="الباقي {balance:,}"></label>'
                f'<label>طريقة الدفع<select name="method"><option>كاش</option><option>تحويل</option></select></label>{whole}'
                f'<button data-confirm="استلمت المبلغ المكتوب من {escape(name)}؟">استلمت</button></div>'))
            if len(orders) == 1 and other <= 0:
                take = self.pay_now(orders[0], self.back) + f"<details><summary>دفع جزءًا فقط</summary>{take}</details>"
            else:
                take = self.form("/site/money", self.paid_buttons("got", balance, balance, name, f'{hidden}<input type="hidden" name="order" value="">')) + f"<details><summary>دفع جزءًا فقط، أو عن طلب واحد</summary>{take}</details>"
            drop = "".join(self.form(f"/site/order/{order_number(job)}", (
                f'<input type="hidden" name="back" value="{self.back}"><button class="danger" name="cancel" value="1" data-confirm="'
                f'إلغاء طلب {order_number(job)} للزبون {escape(name)}؟ مرحلته الآن: {escape(self.view["statuses"][job.key])}. الإلغاء نهائي، ويُخصم الباقي {self.view["dues"][job.key]:,} ₪ من حسابه.'
                + (f' ما دفعه، {job.amount - self.view["dues"][job.key]:,} ₪، يبقى مسجّلًا.' if job.amount > self.view["dues"][job.key] else "")
                + f'">إلغاء طلب {order_number(job)}، الباقي {self.view["dues"][job.key]:,} ₪</button>')) for job in orders)
            drop = f"<details><summary>إلغاء الطلبية</summary>{drop}</details>" if drop else ""
            hold = "".join(self.freeze(job, self.back) for job in orders)
            review = "" if not self.collects() else "".join(self.form(f"/site/order/{order_number(job)}", (
                f'<input type="hidden" name="back" value="{self.back}"><button class="plain" name="later" value="0">إرجاع طلب {order_number(job)} إلى «بانتظار موافقتي»</button>')) for job in orders if job.key in self.view["later"])
            drop = review + (f"<details><summary>تجميد الطلب أو إرجاعه إلى العمل</summary>{hold}</details>" if hold else "") + drop
            rows.append((due, balance, f'<div class="card"><b>{escape(name)}: الباقي {balance:,} ₪</b><div class="facts">{info}</div><ul class="log">{facts}</ul>{take}'
                         f'<details{"" if due else " open"}><summary>{"تغيير" if due else "تحديد"} موعد الدفع</summary>{self.form("/site/money", hidden + self.date_field(due))}</details>{drop}</div>'))
        rows += [(sale.due, sale.amount, self.quick_cards([self.view["quick"][sale.key]], self.back)) for sale in self.view["unpaid"]]
        return rows

    def money_page(self, part=""):
        part = part if re.fullmatch(r"w[0-3]", part) else ""
        self.back = f"money-{part}" if part else "money"
        rows, parts, tiles = self.waiting(), [], []
        taken = [paid for paid, _ in self.view["awaiting"].values()]
        confirm = "" if part or not taken else (f'<h2 id="taken">دُفع، بانتظار {"تأكيدك" if self.collects() else f"تأكيد {escape(collector_name(self.view["phones"]))}"} <span>({len(taken)})</span></h2><div class="grid">'
                                                + "".join(f'<div class="card"><b>{escape(paid.name)}</b>{self.confirm_box(paid, "money")}</div>' for paid in taken) + "</div>")
        for index, (title, color, chosen) in enumerate((
                ("فات موعد الدفع", "#b3261e", [row for row in rows if row[0] and row[0] < self.today]),
                ("يدفعون اليوم", "#17694a", [row for row in rows if row[0] == self.today]),
                ("لم يُحدَّد موعد", "#8a5300", [row for row in rows if not row[0]]),
                ("موعدهم قادم", "#1c4587", [row for row in rows if row[0] > self.today]))):
            if not chosen or part and part != f"w{index}":
                continue
            chosen.sort(key=lambda row: (row[0], -row[1]))
            days, cards = {}, ""
            for due, amount, card in chosen:
                days.setdefault(due, []).append(card)
            for due, group in days.items():
                cards += (f"<p><b>{day_text(due)}</b></p>" if due and due != self.today else "") + f'<div class="grid">{"".join(group)}</div>'
            tiles.append(f'<a href="/site/money?s=w{index}" style="background:{color}"><strong>{len(chosen)}</strong>{title}</a>')
            parts.append(f'<h2 id="w{index}">{title} <span>({len(chosen)})</span>: {sum(row[1] for row in chosen):,} ₪</h2>{cards}')
        if part:
            return self.page("بانتظار الدفع", '<p><a class="act" href="/site/money">رجوع إلى كل من لم يدفع</a></p>'
                             + ("".join(parts) or '<p class="empty">لا يوجد أحد هنا الآن.</p>'), "/site/money")
        return self.page("بانتظار الدفع", f'<h1>بانتظار الدفع: {sum(row[1] for row in rows):,} ₪</h1><nav class="tiles">{"".join(tiles)}</nav>{confirm}'
                         + ("".join(parts) + '<p class="empty">الموعد للمتابعة عندكم، ولا تصل رسالة إلى الزبون. من يدفع كل ما عليه يخرج من هذه الصفحة وحده.</p>'
                            if rows else '<p class="empty">لا أحد عليه مبلغ الآن.</p>'), "/site/money")

    def known_names(self):
        return "".join(f'<option value="{escape(name)}">' for name, _ in self.view["balances"].values())

    def payment(self, job):
        """Whether the customer paid, and when the rest is expected."""
        due = self.view["dues"].get(job.key, 0)
        if free(job):
            return [f'<span class="good">{free_text(job)}</span>']
        if not due and job.key in self.view["held"]:
            return [f'<span class="soon">دُفع كاملًا، بانتظار أن يؤكد {escape(collector_name(self.view["phones"]))} الاستلام</span>']
        if not due:
            return ['<span class="good">مدفوع كاملًا</span>']
        paid, promise = job.amount - due, self.view["promises"].get(self.normalize(job.name))
        when = ('<span class="soon">موعد الدفع غير محدد</span>' if not promise else
                f'<span class="late">تأخر الدفع، كان موعده {day_text(promise.due)}</span>' if promise.due < self.today else
                f"<span>يدفع في {day_text(promise.due)}</span>")
        return [f"<span>دفع {paid:,} ₪، الباقي {due:,} ₪</span>" if paid else f"<span>لم يدفع، الباقي {due:,} ₪</span>", when]

    def transfer(self, job, back=False):
        """One button for each other person who can take the order."""
        number, now = order_number(job), self.normalize(self.who(job))
        buttons = "".join(
            f'<button class="plain" name="handler" value="{escape(name)}" data-confirm="تحويل طلب {number} إلى {escape(name)}؟">{escape(name)}</button>'
            for name in dict.fromkeys(self.staff.values()) if self.normalize(name) != now)
        return self.form(f"/site/order/{number}", (f'<input type="hidden" name="back" value="{self.back}">' if back else "")
                         + f'<div class="row">{buttons}</div>') if buttons else ""

    def card(self, job):
        number = order_number(job)
        inner = (f"<b>{escape(f'{number} — ' if number else '')}{escape(job.name)}</b><p>{escape(self.work(job))}</p>"
                 + (f"<div><strong>المطلوب منك:</strong> {self.todo(job)}</div>" if self.crew else "") +
                 f'<div class="facts"><span>عند {escape(self.who(job))}</span>{self.due(job)}'
                 + "</div>" + (f'<div class="facts">{"".join(self.payment(job))}</div>' if number and self.money(job) else ""))
        if not number:
            return f'<div class="card">{inner}</div>'
        path, stage = f"/site/order/{number}", self.view["statuses"][job.key]
        edit = (f'<p class="edit"><a href="{path}?edit=1#edit">تعديل معلومات الطلب</a></p>'
                f"<details><summary>حذف الطلب</summary>{self.drop(job, self.back)}</details>") if self.manager else ""
        if job.key in self.view["frozen"]:
            return (f'<div class="card"><a class="open" href="{path}">{inner}</a><div class="go">{self.freeze(job, self.back)}'
                    f'<a class="act" href="{path}">فتح</a></div>{edit}</div>')
        if stage == DELIVERED:
            actions = f'<a class="act full" href="{path}">فتح</a>'
        else:
            step = self.following(job)[0]
            actions = self.form(path, f'<input type="hidden" name="back" value="{self.back}">'
                                f'<button name="stage" value="{step}" data-confirm="طلب {number}: {self.button(job, step)}؟{" " + self.warning(job) if step == "جاهز" else ""}">'
                                f"{self.button(job, step)}</button>") + f'<a class="act" href="{path}">فتح</a>'
        pay = self.pay_now(job, self.back)
        if pay and stage != DELIVERED:
            pay = f"<details><summary>دفع الزبون الباقي {self.view['dues'][job.key]:,} ₪</summary>{pay}</details>"
        pay += self.taken(job.key, self.back) if self.money(job) else ""
        give = self.transfer(job, back=True)
        upload = self.design_add(job.key, path, f'<input type="hidden" name="back" value="{self.back}">') if stage == "تصميم" else ""
        return (f'<div class="card"><a class="open" href="{path}">{inner}</a>{self.design_links(job.key)}{upload}{pay if stage == DELIVERED else ""}<div class="go">{actions}</div>{"" if stage == DELIVERED else pay}'
                + (f"<details><summary>تحويل إلى شخص آخر</summary>{give}</details>" if give else "") + edit + "</div>")

    def following(self, job):
        """The stages that can come next; a sign needs preparation, other work goes to print first."""
        steps = NEXT.get(self.view["statuses"][job.key], STAGES[2:4])
        if "قارمة" in order_work(job) and steps[0] == "طباعة":
            steps = ("تحضير", "طباعة", *steps[2:])
        if self.view["statuses"][job.key] == "طباعة" and order_work(job).startswith(PICKED_UP):
            steps = ("جاهز", "تركيب", "تحضير")
        if (free(job) or self.crew) and DELIVERED not in steps:  # it can simply be finished, from any stage
            steps = (DELIVERED, *steps) if order_work(job).startswith(REPAIR) else (*steps, DELIVERED)
        return steps

    def board(self, mine=False, part=""):
        """Every open order this person may see, or only the ones they are responsible for; with a part, only that tile's."""
        mine = mine or not self.manager
        self.back = "mine" if mine and self.manager else "1"
        base = "/site/mine" if self.back == "mine" else "/site"
        part = part if re.fullmatch(r"quick|tasks|coming|deals|frozen|s[0-9]", part) else ""
        self.back += f"-{part}" if part else ""
        names = {"quick": "شغل سريع", "tasks": "أعمال أخرى بدون طلب", "coming": "قادم من التصميم", "deals": "صفقات محتملة تتابعها", "frozen": "الطلبات المجمّدة"}
        jobs = [job for job in self.view["jobs"] if is_open(job, self.view) and self.visible(job)]
        frozen = [job for job in jobs if job.key in self.view["frozen"] and (not mine or self.holds(job))]
        jobs = [job for job in jobs if job.key not in self.view["frozen"]]
        own = [job for job in jobs if self.holds(job)]
        jobs = own if mine else jobs
        jobs.sort(key=lambda job: (job.due or "9999", order_number(job) or 0))
        tasks, approve = self.tasks(mine), self.to_approve() if self.collects() else []
        quick = [job for job in self.view["quick"].values() if (not job[2] and self.is_me(job[1]) if mine else True)]
        parts, tiles = [("tasks", self.task_section(tasks))], []
        if approve:
            tiles.append(f'<a href="/site/approve" style="background:#b45309"><strong>{len(approve)}</strong>انتهت، بانتظار موافقتك</a>')
        if quick:
            parts.append(("quick", f'<h2 id="quick">شغل سريع <span>({len(quick)})</span></h2>' + self.quick_cards(quick, self.back)))
            tiles.append(f'<a href="{base}?s=quick" style="background:#17694a"><strong>{len(quick)}</strong>شغل سريع</a>')
        deals = self.my_deals() if mine else []
        if deals:
            tiles.append(f'<a href="{base}?s=deals" style="background:#a1336b"><strong>{len(deals)}</strong>صفقات محتملة</a>')
            parts.append(("deals", f'<h2 id="deals">صفقات محتملة تتابعها <span>({len(deals)})</span></h2><div class="grid">' + "".join(
                f'<div class="card"><b>{number} — {escape(deal.name)}</b><p>{escape(deal_parts(deal)[2])}</p><div class="facts">{self.follow(deal)}</div>'
                f'<p><a class="act" href="/site/deals#d{number}">فتح الصفقة</a></p></div>' for number, deal in deals) + "</div>"))
        if own and not mine:
            tiles.append(f'<a href="/site/mine" style="background:#17233a"><strong>{len(own)}</strong>في مسؤوليتي</a>')
        if tasks:
            tiles.append(f'<a href="{base}?s=tasks" style="background:#4a5568"><strong>{len(tasks)}</strong>أعمال أخرى</a>')
        owing = 0 if mine else sum(balance > 0 for _, balance in self.view["balances"].values()) + len(self.view["unpaid"]) + len(self.view["awaiting"])
        if owing:
            tiles.append(f'<a href="/site/money" style="background:{COLORS[DELIVERED]}"><strong>{owing}</strong>بانتظار الدفع</a>')
        stages = [*STAGES, *sorted({self.view["statuses"][job.key] for job in jobs} - set(STAGES))]
        for stage in stages:
            index = JOB_STATUSES.index(stage)
            names[f"s{index}"] = "تم التسليم، بانتظار الدفع أو تأكيده" if stage == DELIVERED else TITLES.get(stage, stage)
            chosen = [job for job in jobs if self.view["statuses"][job.key] == stage]
            if chosen:
                name = "عند العمال" if stage == "تنفيذ" else TITLES.get(stage, stage)
                if stage != DELIVERED or mine:  # a manager has the page of everyone who owes money instead
                    tiles.append(f'<a href="{base}?s=s{index}" style="background:{COLORS.get(stage, "#5b6880")}">'
                                 f"<strong>{len(chosen)}</strong>{escape(name)}</a>")
                parts.append((f"s{index}", f'<h2 id="s{index}">{escape(names[f"s{index}"])} <span>({len(chosen)})</span></h2>'
                              f'<div class="grid">{"".join(map(self.card, chosen))}</div>'))
        if frozen:
            tiles.append(f'<a href="{base}?s=frozen" style="background:#5b7083"><strong>{len(frozen)}</strong>الطلبات المجمّدة</a>')
            parts.append(("frozen", f'<h2 id="frozen">الطلبات المجمّدة <span>({len(frozen)})</span></h2><p class="empty">الشغل عليها متوقف الآن، وحساب الزبون كما هو.</p>'
                          f'<div class="grid">{"".join(map(self.card, frozen))}</div>'))
        coming = self.coming() if self.crew else []
        if coming:
            tiles.append(f'<a href="{base}?s=coming" style="background:{COLORS["تصميم"]}"><strong>{len(coming)}</strong>قادم من التصميم</a>')
            parts.append(("coming", f'<h2 id="coming">قادم من التصميم <span>({len(coming)})</span></h2>'
                         '<p class="empty">للعلم فقط. يصلك إشعار عندما يُحوَّل الطلب إليك.</p><div class="grid">' + "".join(
                             f'<div class="card"><b>{order_number(job)} — {escape(job.name)}</b><p>{escape(self.work(job))}</p>'
                             f'<div class="facts"><span>في التصميم عند {escape(self.who(job))}</span>{self.due(job)}</div></div>'
                             for job in coming) + "</div>"))
        if part:
            shown = "".join(html for key, html in parts if key == part)
            return self.page(names.get(part, "الطلبات"), f'<p><a class="act" href="{base}">رجوع إلى كل الطلبات</a></p>'
                             + (shown or f'<h1>{names.get(part, "الطلبات")}</h1><p class="empty">لا يوجد شيء هنا الآن.</p>'), base)
        if not jobs and not tasks and not quick and not frozen and not deals:
            parts.insert(0, ("", f'<p class="empty">{"لا يوجد شغل عندك الآن." if mine else "لا توجد طلبات مفتوحة. افتح طلبًا جديدًا ليظهر هنا."}</p>'))
        title = "الطلبات التي في مسؤوليتي" if mine else "الطلبات الجارية"
        head = f'<h1>{title}: {len(jobs)}</h1>{self.news(own)}<nav class="tiles" aria-label="المراحل">{"".join(tiles)}</nav>'
        told = "".join(self.away_box(name, *found) for key, name in self.people() for found in [on_holiday(self.view, key, self.today)] if found) if self.manager else ""
        return self.page(title, told + head + "".join(html for _, html in parts), base)

    def people(self):
        """(phone, name) of everyone here; a worker without a registered number is known by the name."""
        return [*((phone, self.spelled.get(phone, name)) for phone, name in self.staff.items()), *self.others.items()]

    def away_box(self, name, _, until, instead, back="1"):
        """Who is not working now, and the button that brings them back."""
        return (f'<div class="flash"><b>{escape(name)} {away_text(until)}.</b> لا تصله رسائل'
                + (f"، وتصل رسائل الطلبات إلى {escape(self.person(instead))} بدلًا منه." if instead else ".")
                + self.form("/site/quiet", f'<input type="hidden" name="back" value="{back}"><input type="hidden" name="person" value="{escape(name)}">'
                            f'<button class="plain" name="over" value="1" data-confirm="إرجاع {escape(name)} إلى العمل الآن؟">'
                            f'{"رجوع إلى العمل" if until >= FOR_GOOD else "رجع من الإجازة"}</button>') + "</div>")

    def worker_id(self, key, name):
        """What stands for a worker in a page address: no name and no phone, and the same after a phone is added."""
        return hashlib.sha256(self.hired.get(key, (self.normalize(name),))[0].encode()).hexdigest()[:6]

    def days(self, key):
        """Day -> what was said about it. The days from before a phone was registered are under the name."""
        mine = {key, self.hired.get(key, (key,))[0]}
        return {day: entry for (who, day), entry in sorted(self.view["attendance"].items(), key=lambda item: item[0][0] == key) if who in mine}

    def workers_page(self, chosen="", day=""):
        """Everyone who works here as squares, or one of them. Only managers see this page."""
        people = sorted(self.people(), key=lambda person: person[0] not in self.hired)
        for key, name in people:
            if chosen[:6] == self.worker_id(key, name):
                return self.worker_page(key, name, int(chosen[6:]) if re.fullmatch("[0-9]{1,2}", chosen[6:]) else 0, day)
        squares = {True: "", False: ""}
        for key, name in people:
            away, days = on_holiday(self.view, key, self.today), self.days(key)
            now, hired = days.get(self.today), key in self.hired
            color, state = (("#5b7083", "متوقف عن العمل") if away and away[1] >= FOR_GOOD else ("#8a5300", f"في إجازة حتى {day_text(away[1])}") if away else
                            ("#1c4587", "الإدارة") if not hired else ("#6b4fa0", "لم يُؤكَّد حضوره اليوم") if not now else
                            ("#b3261e", "لم يحضر اليوم") if now.detail.endswith(ABSENT) else ("#17694a", "حضر اليوم"))
            came = sum(worked[:7] == self.today[:7] and not entry.detail.endswith(ABSENT) for worked, entry in days.items())
            squares[hired] += (f'<a href="/site/workers?s={self.worker_id(key, name)}" style="background:{color}"><strong>{escape(name)}</strong>{state}'
                               + (f"<br>هذا الشهر: {came} يوم" if hired else "") + "</a>")
        roles = "".join(f"<option>{role}</option>" for role in ("عامل", "مساعد", "عامل تركيب", "صانع قوارم", "عامل طباعة", "سائق", "محاسبة"))
        return self.page("العمال", (
            f'<h1>العمال</h1><p class="empty">اضغط على الاسم لترى كل شيء عنه وتؤكد حضوره.</p><nav class="tiles people">{squares[True]}</nav>'
            '<details><summary>إضافة عامل جديد</summary><div class="box">' + self.form("/site/worker", (
                '<input type="hidden" name="back" value="workers"><div class="row"><label>الاسم الكامل<input name="person" maxlength="60" required></label>'
                f'<label>الوظيفة<select name="role"><option value="">بدون</option>{roles}</select></label>'
                '<label>رقم الهاتف، إن أردت<input name="phone" type="tel" dir="ltr" maxlength="20"></label><button>إضافة العامل</button></div>'))
            + '<p class="empty">مع رقم هاتف: يصله رابط الموقع مع رسائل الصباح، ويرى الطلبات التي عنده فقط، بدون أسعار. بدون رقم: يُسجَّل حضوره فقط.</p></div></details>'
            + (f'<h2>الإدارة</h2><nav class="tiles people">{squares[False]}</nav>' if squares[False] else "")), "/site/workers")

    def attendance(self, key, name, back, day):
        """Today with one press, and a month from its first day: came, did not come, or nothing said."""
        months, here = int(self.today[:4]) * 12 + int(self.today[5:7]) - 1 - back, self.worker_id(key, name)
        first, after = (date(m // 12, m % 12 + 1, 1) for m in (months, months + 1))
        days, place = self.days(key), here + (str(back) if back else "")
        hidden = f'<input type="hidden" name="back" value="workers-{place}"><input type="hidden" name="person" value="{escape(name)}">'
        now, today = days.get(self.today), f'<input type="hidden" name="worked" value="{self.today}">'

        def told(entry):
            """(class, short word, full sentence)"""
            if not entry:
                return "", "", "بلا تأكيد"
            start, end, minutes = attended_hours(entry)
            by = f" — أكّده {self.person(entry.source)}" if self.person(entry.source) else ""
            if entry.detail.endswith(ABSENT):
                return "missed", "لم يأتِ", "لم يحضر" + by
            hours = f" من {start}" + (f" إلى {end} ({minutes // 60}:{minutes % 60:02} ساعة)" if end else "، ولم تُسجَّل ساعة الانتهاء") if start else ""
            return "came", "حضر", "حضر" + hours + by

        body = "<h2>الحضور اليوم</h2>" + (f'<p><b>{escape(told(now)[2])}.</b> <a href="/site/workers?s={here}&amp;day={self.today}#day">تعديل</a></p>' if now else
                '<div class="row big">' + self.form("/site/attend", hidden + today + '<button class="yes">حضر اليوم</button>')
                + self.form("/site/attend", hidden + today + '<button class="danger" name="absent" value="1">لم يحضر اليوم</button>') + "</div>")
        month = [(first + timedelta(days=n)).isoformat() for n in range((after - first).days)]
        day = day if day in month and day <= self.today else self.today if self.today in month else month[-1]
        cells = "".join(f"<span>{name}</span>" for name in ("أحد", "اثنين", "ثلاثاء", "أربعاء", "خميس", "جمعة", "سبت"))
        cells += "<span></span>" * ((first.weekday() + 1) % 7)
        for one in month:
            kind, word, _ = told(days.get(one))
            cells += (f"<i>{int(one[8:])}</i>" if one > self.today else
                      f'<a class="{kind}{" chosen" if one == day else ""}" href="/site/workers?s={place}&amp;day={one}#day">{int(one[8:])}<small>{word or "—"}</small></a>')
        past = [one for one in month if one <= self.today]
        said = [told(days.get(one))[0] for one in past]
        total = sum(attended_hours(days[one])[2] for one in past if one in days)
        chosen = attended_hours(days[day]) if day in days else ("", "", 0)
        return (body + f'<h2>شهر {first:%m/%Y}</h2><p><b>حضر {said.count("came")} يوم</b> — لم يحضر {said.count("missed")} — بلا تأكيد {said.count("")}'
                + (f" — الساعات {total // 60}:{total % 60:02}" if total else "") + "</p>"
                f'<p><a href="/site/workers?s={here}{back + 1}">الشهر السابق</a>' + (f' — <a href="/site/workers?s={here}{back - 1 or ""}">الشهر التالي</a>' if back else "") + "</p>"
                f'<div class="month">{cells}</div><p class="empty">اضغط على أي يوم لتسجيله أو تعديل ساعاته.</p>'
                f'<div class="box" id="day"><b>يوم {day_text(day)}: {escape(told(days.get(day))[2])}</b>' + self.form("/site/attend", hidden
                    + f'<input type="hidden" name="worked" value="{day}"><div class="row">'
                    f'<label>من ساعة، إن أردت<input type="time" name="start" value="{chosen[0]}"></label>'
                    f'<label>إلى ساعة، إن أردت<input type="time" name="end" value="{chosen[1]}"></label>'
                    f'<button class="yes">{"حفظ التعديل" if day in days and not days[day].detail.endswith(ABSENT) else "حضر"}</button><button class="danger" name="absent" value="1">لم يحضر</button></div>') + "</div>"
                '<details><summary>كل أيام الشهر بالتفصيل</summary><ul class="log">'
                + "".join(f"<li>{day_text(one)} — {escape(told(days.get(one))[2])}</li>" for one in past) + "</ul></details>")

    def worker_page(self, key, name, back, day):
        """One person: today, the month, the orders they hold, what they did, and holiday or stop."""
        since, away, here = (date.fromisoformat(self.today) - timedelta(days=30)).isoformat(), on_holiday(self.view, key, self.today), self.worker_id(key, name)
        jobs = [job for job in self.view["jobs"] if is_open(job, self.view) and order_number(job) and self.normalize(self.who(job)) == self.normalize(name)]
        did, seen = [], set()
        for entry in reversed(self.entries):
            if entry.source == key and entry.day >= since and entry.kind not in {"phone", "quiet", "attended", "hired"} and entry.key not in seen:
                seen.add(entry.key)
                did.append(f"{day_text(entry.day)} — {describe(entry, self.view['results'][entry.key])}")
        others = "".join(f"<option>{escape(other)}</option>" for phone, other in self.staff.items() if phone != key)
        person = f'<input type="hidden" name="back" value="workers-{here}"><input type="hidden" name="person" value="{escape(name)}">'
        instead = f'<label>من يستلم رسائل الطلبات بدلًا منه؟<select name="instead"><option value="">لا أحد</option>{others}</select></label>'
        role = self.hired[key][1] if key in self.hired else "الإدارة"
        about = [escape(role)] if role else []
        if key in self.staff:
            about.append(f'<a href="tel:{escape(key)}" dir="ltr">0{escape(key[4:])}</a>')
        wages = sum(entry.amount for lines in self.view["purses"].values() for entry, _ in lines.values() if entry.kind == "purse_out" and entry.day[:7] == self.today[:7]
                    and entry.detail.startswith(WAGE + " | ") and key in self.hired and self.normalize(entry.name) == self.hired[key][0])
        if wages:
            about.append(f"قبض هذا الشهر {wages:,} ₪")
        about.append(away_text(away[1]) if away else "في العمل")
        return self.page(name, (
            f'<p><a href="/site/workers">كل العمال</a></p><h1>{escape(name)}</h1><p>{" — ".join(about)}</p>'
            + (self.away_box(name, *away, back=f"workers-{here}") if away else "")
            + (self.attendance(key, name, back, day) if key in self.hired else "")
            + f"<h2>الطلبات التي عنده <span>({len(jobs)})</span></h2>" + ('<ul class="log">' + "".join(
                f'<li><a href="/site/order/{order_number(job)}">طلب {order_number(job)}</a> — {escape(job.name)} — {escape(stage_text(job, self.view))}</li>' for job in jobs) + "</ul>"
               if jobs else '<p class="empty">لا يوجد عنده طلب مفتوح الآن.</p>')
            + "<h2>ماذا أنجز <span>(آخر 30 يومًا)</span></h2>" + (f'<details><summary>{len(did)} من الأعمال المسجّلة باسمه</summary><ul class="log">'
               + "".join(f"<li>{escape(line)}</li>" for line in did[:60]) + "</ul></details>" if did else '<p class="empty">لم يسجّل شيئًا بنفسه.</p>')
            + ("" if key in self.staff else "<h2>رقم الهاتف</h2>" + self.form("/site/worker", person
               + '<div class="row"><label>رقمه غير مسجّل، فلا تصله رسائل<input name="phone" type="tel" dir="ltr" maxlength="20" required></label><button class="plain">إضافة الرقم</button></div>'))
            + ("" if away else "<h2>إجازة أو توقيف</h2><details><summary>إدخاله في إجازة أو توقيفه عن العمل</summary>"
               + self.form("/site/quiet", person + '<div class="row"><label>آخر يوم في الإجازة<input type="date" name="until" required></label>'
                           + instead + '<button class="plain">إدخاله في إجازة</button></div>') + "<br>"
               + self.form("/site/quiet", person + '<div class="row">' + instead + '<button class="danger" name="stop" value="1" '
                           f'data-confirm="توقيف {escape(name)} عن العمل حتى ترجعه أنت؟ لا تصله رسائل، وتبقى طلباته عنده حتى تحوّلها.">توقيفه عن العمل</button></div>')
               + '<p class="empty">الإجازة تنتهي وحدها بعد آخر يوم. التوقيف يبقى حتى ترجعه أنت. الطلبات تبقى عنده حتى تحوّلها.</p></details>')), "/site/workers")

    def last_edit(self, key):
        entry = self.view["editors"].get(key)
        return f"آخر تعديل: {escape(self.person(entry.source))} في {day_text(entry.day)}" if entry else ""

    def edit_box(self, job, editing=False):
        """All the order's own information in one form, for managers."""
        if not self.manager or self.view["statuses"][job.key] == CANCELLED:
            return ""
        phone, shop = self.view["phones"].get(self.normalize(job.name)), self.normalize(job.name) == self.normalize(SHOP)
        work = order_work(job).removeprefix(REPAIR) if free(job) else order_work(job)
        who = "" if shop else (
            f'<label>اسم الزبون<input name="name" required minlength="2" maxlength="120" list="names" value="{escape(job.name)}"></label>'
            f'<datalist id="names">{self.known_names()}</datalist>'
            f'<label>رقم الهاتف<input name="phone" type="tel" dir="ltr" maxlength="20" value="{f"0{phone[4:]}" if phone else ""}"></label>')
        price = "" if free(job) else f'<label>السعر بالشيكل<input name="price" inputmode="numeric" required value="{job.amount}"></label>'
        return f'<details id="edit"{" open" if editing else ""}><summary>تعديل معلومات الطلب</summary><div class="box">' + self.form(f"/site/order/{order_number(job)}", (
            f'<input type="hidden" name="seen" value="{stamp(job)}">{who}'
            f'<label>الشغل: المقاس والعدد والنوع<textarea name="work" rows="3" required maxlength="500">{escape(work)}</textarea></label>'
            f'<div class="row">{price}<label>موعد التسليم<input type="date" name="until" value="{escape(job.due)}"></label></div>'
            '<button name="edit" value="1">حفظ التعديل</button>'))\
            + '<p class="empty">يظهر التعديل للجميع باسمك، وتصل رسالة إلى من عنده الطلب. لا تصل رسالة إلى الزبون.' + (
                "" if free(job) else " إذا تغيّر السعر يتغير حساب الزبون معه، وما دفعه يبقى محسوبًا.") + "</p></div></details>"

    def order_page(self, job, editing=False):
        number, stage = order_number(job), self.view["statuses"][job.key]
        due, opened, money = self.view["dues"][job.key], is_open(job, self.view), self.money(job)
        path, frozen = f"/site/order/{number}", self.view["frozen"].get(job.key)
        passed = {name for name, _ in self.view["history"][job.key]}
        steps = "".join(
            f'<li class="{"now" if name == stage and opened else "past" if name in passed else ""}">{escape(name)}</li>'
            for name in (("تصميم",) if first_stage(job) == "تصميم" or "تصميم" in passed else ()) + ("طباعة", "تحضير", "تركيب", DELIVERED) + ((stage,) if stage in {"تنفيذ", "جاهز"} else ()))
        steps += "" if free(job) or self.crew else f'<li class="{"past" if not due and stage != CANCELLED and job.key not in self.view["held"] else "now" if stage == DELIVERED else ""}">الدفع</li>'
        phone = self.view["phones"].get(self.normalize(job.name))
        facts = [("الزبون", escape(job.name)),
                 ("الهاتف", f'<a href="tel:0{phone[4:]}" dir="ltr">0{phone[4:]}</a>' if phone else "غير مسجّل"),
                 ("الشغل", escape(self.work(job))), *([("المطلوب منك", self.todo(job))] if self.crew and stage != DELIVERED else []), ("عند", escape(self.who(job)) if opened else "—"),
                 ("التسليم", day_text(job.due) or "—" if frozen else self.due(job).replace("التسليم ", "").replace("</span><span", "</span><br><span") or day_text(job.due) or "—")]
        if money:
            facts += [] if free(job) else [("السعر", f"{job.amount:,} ₪"), ("الباقي", f"{due:,} ₪")]
            facts.append(("الدفع", "<br>".join(self.payment(job))))
        if self.last_edit(job.key):
            facts.append(("آخر تعديل", self.last_edit(job.key).removeprefix("آخر تعديل: ")))
        parts = [f"<h1>طلب {number} — {escape(job.name)}</h1>"]
        handed = self.handed(job) if opened else None
        if handed:
            parts.append(f'<p class="empty" data-seen="{escape(handed.key)}">في مسؤوليتك. حوّله إليك {escape(self.person(handed.source))} في {day_text(handed.day)}.</p>')
        parts.append("<p>هذا الطلب ملغي.</p>" if stage == CANCELLED else f'<ul class="steps">{steps}</ul>')
        if frozen:
            parts.append(f'<div class="flash"><b>هذا الطلب مجمّد منذ {day_text(frozen.day)}</b>، جمّده {escape(self.person(frozen.source))}. الشغل عليه متوقف حتى إشعار آخر.{"<br>السبب: " + self.why(job) if self.why(job) else ""}{self.freeze(job)}</div>')
        if money and self.taken(job.key):
            parts.append(self.taken(job.key))
        if not opened and stage != CANCELLED:
            parts.append("<p>هذا الطلب مغلق.</p>" if free(job) else "<p>هذا الطلب مغلق: تم التسليم والدفع بالكامل.</p>")
        parts.append('<div class="box"><dl>' + "".join(f"<dt>{name}</dt><dd>{value}</dd>" for name, value in facts) + "</dl></div>" + self.edit_box(job, editing))
        files = self.design_links(job.key) + (self.design_add(job.key, path, unfolded=True) if opened else "")
        if files:
            parts.append(f'<div class="box"><h2>ملف التصميم</h2>{files}</div>')
        if opened and stage != DELIVERED and not frozen:
            buttons = "".join(
                f'<button name="stage" value="{escape(name)}"{"" if index == 0 else " class=plain"}'
                + (f' data-confirm="{self.warning(job)}"' if name == "جاهز" else "") + f">{self.button(job, name)}</button>"
                for index, name in enumerate(self.following(job)))
            parts.append(f'<div class="box"><h2>المرحلة التالية</h2>{self.form(path, f'<div class="row big">{buttons}</div>')}</div>')
        if opened and stage != DELIVERED and not frozen:
            parts.append('<div class="box"><h2>' + ("موعد التصميم والتسليم" if stage == "تصميم" else "موعد التسليم") + '</h2>' + self.form(path, (
                f'<div class="row"><label>اختر التاريخ الجديد<input type="date" name="extend" required min="{self.today}" value="{escape(job.due) if job.due >= self.today else ""}"></label>'
                '<label>السبب، إن أردت<input name="why" maxlength="300"></label><button>حفظ الموعد</button></div>'))
                + '<p class="empty">إذا تأخر الشغل، اختر تاريخًا أبعد: يظهر للجميع أن الطلب ما زال قيد العمل، ويُحفظ التغيير باسمك. لا تصل رسالة إلى الزبون.</p></div>')
        if opened and due and money and stage == "تركيب" and not frozen:
            parts.append(f'<div class="box"><h2>انتهى التركيب ودُفع الباقي {due:,} ₪؟</h2>' + self.form(path, self.paid_buttons("close", 1, due, job.name, finished=True)) + "</div>")
        if opened and due and money:
            parts.append('<div class="box"><h2>دفع الزبون</h2>' + f"<p>كل الباقي: <b>{due:,} ₪</b></p>{self.pay_now(job)}<p>أو جزءًا منه:</p>" + self.form(path, (
                f'<div class="row"><label>المبلغ بالشيكل<input name="pay" inputmode="numeric" required value="{due}"></label>'
                '<label>طريقة الدفع<select name="method"><option>كاش</option><option>تحويل</option></select></label>'
                "<button>تسجيل الدفعة</button></div>")) + "<br>" + self.form(path, (
                '<div class="row"><label>لم يدفع بعد؟ متى سيدفع<input type="date" name="promise" required></label>'
                '<button class="plain">حفظ موعد الدفع</button></div>')) + "</div>")
        give = self.transfer(job) if opened and not frozen else ""
        if give:
            parts.append(f'<div class="box"><h2>الطلب عند {escape(self.who(job))}. تحويله إلى</h2>{give}'
                         '<p class="empty">من يستلمه تصله رسالة واتساب، ويتابعه حتى ' + ("ينتهي" if self.crew else "الدفع") + '.</p></div>')
        if opened:
            parts.append('<div class="box"><h2>إضافة تفاصيل</h2>' + self.form(path, (
                '<label>المقاس، النوع، أو أي ملاحظة<textarea name="note" rows="2" maxlength="500" required></textarea></label>'
                '<button class="plain">حفظ</button>')) + "</div>" + self.changes(job, path, stage))
        hold = "" if frozen else self.freeze(job)
        if hold:
            parts.append(f'<div class="box"><h2>توقف الشغل مؤقتًا؟</h2>{hold}<p class="empty">الطلب المجمّد لا يُلغى، ولا تصل عنه تذكيرات. تصل رسالة إلى من عنده الطلب عند التجميد وعند الرجوع، ولا تصل إلى الزبون.</p></div>')
        if self.drop(job):
            parts.append(f'<div class="box"><h2>لا تريد هذا الطلب؟</h2>{self.drop(job)}<p class="empty">يخرج من القوائم، ويبقى مكتوبًا في السجل من حذفه ومتى. لا تصل رسالة إلى الزبون.</p></div>')
        notes = self.notes(job)
        if notes:
            parts.append('<div class="box"><h2>تفاصيل وملاحظات</h2><ul class="log">'
                         + "".join(f"<li>{escape(note)}</li>" for note in notes) + "</ul></div>")
        parts.append('<div class="box"><h2>ما حدث حتى الآن</h2><ul class="log">' + "".join(
            f"<li>{escape(line)}</li>" for line in self.timeline(job, money)) + "</ul></div>")
        return self.page(f"طلب {number}", "".join(parts))

    def button(self, job, name):
        stage = self.view["statuses"][job.key]
        return ("تم التركيب" if stage == "تركيب" else "خلص الشغل" if free(job) or self.crew else "استلمه الزبون") if name == DELIVERED else (
            f"{FINISHED[stage]}، {BUTTONS[name]}" if stage in FINISHED else BUTTONS[name])

    def changes(self, job, path, stage):
        """The less common changes, folded away."""
        def one(label, field, button):
            return self.form(path, f'<div class="row"><label>{label}{field}</label><button class="plain">{button}</button></div>')

        parts = []
        if self.manager:
            options = "".join(f"<option>{escape(name)}</option>" for name in STAGES if name != stage)
            parts.append(one("تصحيح المرحلة", f'<select name="stage" data-ready="{self.warning(job)}">{options}</select>', "تغيير"))
        return "<details><summary>تغيير موعد التسليم أو المرحلة</summary>" + "".join(
            f'<div class="box">{part}</div>' for part in parts) + "</details>" if parts else ""

    def notes(self, job):
        about = re.compile(rf"طلب رقم {order_number(job)}(?!\d)\s*:?\s*")
        notes = [about.sub("", entry.detail, count=1) for entry in reversed(self.entries)
                 if entry.kind == "note" and about.search(entry.detail)]
        if self.crew:
            return list(filter(None, map(without_money, notes)))
        return [note for note in notes if self.money(job) or not note.startswith(WHY_FROZEN) or without_money(note)]

    def timeline(self, job, money):
        lines = []
        for entry in self.entries:
            text = None
            if entry.key == job.key:
                text = f"فُتح الطلب، والمرحلة: {first_stage(job)}"
            elif entry.kind == "status" and same_order(entry.detail.partition(" | ")[2], job):
                text = f"المرحلة: {entry.detail.partition(' | ')[0]}"
            elif entry.kind == "handler" and same_order(entry.detail.split(" | ", 2)[2], job):
                stage, person, _ = entry.detail.split(" | ", 2)
                text = f"انتقل إلى {person}، والمرحلة: {stage}"
            elif entry.kind in {"pay_later", "pay_review"} and same_order(entry.detail, job):
                text = "انتقل إلى «بانتظار الدفع»" if entry.kind == "pay_later" else "رجع إلى انتظار الموافقة"
            elif entry.kind in {"frozen", "unfrozen"} and same_order(entry.detail, job):
                text = "جُمّد الطلب" if entry.kind == "frozen" else "رجع الطلب إلى العمل"
            elif self.view["edits"].get(entry.key, ("",))[0] == job.key:
                changes = [(what, *(without_money(value) if what == "الشغل" and not money else value for value in values))
                           for what, *values in self.view["edits"][entry.key][1] if money or what != "السعر"]
                changes = [change for change in changes if change[1] != change[2]]
                text = "عُدّل الطلب — " + changes_text(changes) if changes else None
            elif entry.kind == "reschedule" and same_order(entry.detail, job):
                text = f"موعد التسليم: {day_text(entry.due)}"
            elif entry.kind == "design" and design_parts(entry)[0] == job.key:
                text = f"رُفع ملف التصميم: {design_parts(entry)[2]}"
            elif entry.kind == "receipt" and money and re.match(rf"طلب رقم {order_number(job)}(?!\d)", entry.detail):
                text = f"دفع الزبون {entry.amount:,} ₪"
            elif entry.kind == "receipt_void" and money and re.match(rf"طلب رقم {order_number(job)}(?!\d)", entry.detail.partition(" | ")[2]):
                text = f"حُذفت دفعة لم تُستلم: {entry.amount:,} ₪"
            elif entry.kind == "received" and money and re.match(rf"طلب رقم {order_number(job)}(?!\d)", entry.detail.partition(" | ")[2]):
                text = f"تأكّد استلام {entry.amount:,} ₪"
            if text:
                by = self.person(entry.source)
                lines.append(f"{day_text(entry.day)} — {text}" + (f" — سجّله {by}" if by else ""))
        return lines

    def new_page(self, values=None):
        values = {name: escape(text) for name, text in (values or {}).items()}
        known = self.known_names() if self.manager else ""
        kinds = "".join(f'<label><input type="radio" name="kind" value="{kind}" required{" checked" if values.get("kind") == kind else ""}>'
                        f"<span>{FREE_KINDS.get(kind, kind)}</span></label>" for kind in KINDS)
        body = '<h1>طلب جديد</h1><p><a class="act" href="/site/sales">زبون سريع: الشغل خلص ودُفع الآن</a></p>' + "<p class=empty>إذا كان الزبون جديدًا، يُسجَّل وحده مع طلبه.</p><div class=box>" + self.form("/site/new", f"""<input type="hidden" name="back" value="1">
<fieldset><legend>نوع العمل</legend><div class="kinds">{kinds}</div></fieldset>
<label id="who">اسم الزبون الكامل<input name="name" required minlength="2" maxlength="120" list="names" value="{values.get("name", "")}"></label>
<datalist id="names">{known}</datalist>
<label><span id="about">التفاصيل: المقاس والعدد والنوع</span><textarea name="work" rows="3" required maxlength="450">{values.get("work", "")}</textarea></label>
<div id="money"><div class="row"><label>السعر بالشيكل<input name="price" inputmode="numeric" required value="{values.get("price", "")}"></label>
<label>العربون، إن دُفع<input name="deposit" inputmode="numeric" value="{values.get("deposit", "")}"></label></div><br></div>
<div class="row"><label>موعد التسليم<input type="date" name="due" value="{values.get("due", "")}"></label>
<label id="call">هاتف الزبون<input name="phone" type="tel" dir="ltr" value="{values.get("phone", "")}"></label></div><br>
{self.design_field(html.unescape(values.get("design", "")))}<button>فتح الطلب</button>""") + '</div><p class="empty">يظهر الطلب مباشرة في الطلبات الجارية عند المصمم، وتصله رسالة واتساب بالتفاصيل. الزبون الجديد تصله رسالة ترحيب بأن العمل بدأ، إذا كتبت رقم هاتفه. التصليح يذهب مباشرة إلى التنفيذ، ولا يتغير حساب الزبون.</p>'
        return self.page("طلب جديد", body, "/site/new")

    def stock_page(self, rows):
        """Every item with what is left of it. Using some takes it off; the count can also be set or emptied."""
        if rows is None:
            return self.page("المخزون", '<h1>المخزون</h1><p class="empty">المخزون غير متاح الآن. حدّث الصفحة بعد دقيقة.</p>', "/site/stock")
        groups = {}
        for _, cells in rows:
            groups.setdefault(cells[1] or "أصناف أخرى", []).append(cells)
        names = f'<datalist id="groups">{"".join(f"<option value={chr(34)}{escape(name)}{chr(34)}>" for name in groups)}</datalist>'

        def fields(cells=("", "", "", "", ""), name="item", size="spec"):
            item, category, spec, _, unit = map(escape, cells[:5])
            return (f'<label>الصنف<input name="{name}" required minlength="2" maxlength="120" value="{item}"></label>'
                    f'<div class="row"><label>المقاس أو النوع<input name="{size}" maxlength="200" value="{spec}"></label>'
                    f'<label>الوحدة، مثل رول أو لوح<input name="unit" required maxlength="45" value="{unit}"></label></div>'
                    f'<label>الفئة، إن أردت<input name="category" maxlength="120" list="groups" value="{category}"></label>')

        parts = ""
        for group, items in groups.items():
            cards = ""
            for cells in items:
                item, _, spec, left, unit = map(escape, cells[:5])
                hidden = f'<input type="hidden" name="item" value="{item}"><input type="hidden" name="spec" value="{spec}">'
                empty = re.fullmatch(r"0(?:[.,]0+)?", left.strip())
                label = item + (f" ({spec})" if spec else "")
                cards += (f'<div class="card"><b>{label}</b><p>الموجود: <strong{" class=late" if empty else ""}>{"خلص" if empty else (left + " " + unit) if left.strip() else "غير مسجّل"}</strong></p>'
                          + self.form("/site/stock", hidden + (
                              '<label>الكمية<input name="quantity" inputmode="decimal" required maxlength="11"></label><div class="row">'
                              '<button name="change" value="remove">استعملت</button><button class="plain" name="change" value="add">وصل جديد</button>'
                              '<button class="plain" name="change" value="set">هذا هو الموجود</button></div>'))
                          + "<details><summary>تعديل الصنف، أو خلص كله</summary>"
                          + self.form("/site/stock", hidden + fields(cells, "name", "size") + '<br><button name="change" value="edit">حفظ التعديل</button>')
                          + ("" if empty else "<br>" + self.form("/site/stock", hidden + f'<button class="danger" name="change" value="zero" data-confirm="خلص كل الموجود من {label}؟ تصير الكمية صفرًا.">خلص كله</button>'))
                          + "</details></div>")
            parts += f'<h2>{escape(group)} <span>({len(items)})</span></h2><div class="grid">{cards}</div>'
        return self.page("المخزون", f'<h1>المخزون <span>({len(rows)} صنف)</span></h1>{names}'
                         f'<details{"" if rows else " open"}><summary>إضافة صنف جديد</summary><div class="box">'
                         + self.form("/site/stock", fields() + '<label>الكمية الموجودة<input name="quantity" inputmode="decimal" required maxlength="11"></label><br>'
                                     '<button name="change" value="new">إضافة إلى المخزون</button>')
                         + '</div></details><p class="empty">اكتب كم استعملت فينقص العدد وحده، وكم وصل فيزيد. كل تغيير يُحفظ باسمك.</p>'
                         + (parts or '<p class="empty">المخزون فارغ الآن.</p>'), "/site/stock")

    def my_memos(self):
        """Only the memos of the person signed in: the next one first, then those whose message was already sent."""
        mine = ((number, entry, sent) for number, (entry, sent) in self.view["memos"].items() if reminder_parts(entry)[2] == self.me)
        return sorted(mine, key=lambda item: (bool(item[2]), item[1].due, reminder_parts(item[1])[1]))

    def memo_page(self, values=None):
        tomorrow = (date.fromisoformat(self.today) + timedelta(days=1)).isoformat()
        values, cards = {name: escape(text) for name, text in (values or {}).items()}, ""

        def fields(text="", day=tomorrow, at="08:00"):
            return (f'<label>ماذا تريد أن تتذكر؟<textarea name="text" rows="2" required minlength="2" maxlength="450">{text}</textarea></label>'
                    f'<div class="row"><label>يوم التذكير<input type="date" name="day" required min="{self.today}" value="{day}"></label>'
                    f'<label>الساعة<input type="time" name="time" required min="07:00" max="21:50" value="{at}"></label></div><br>')

        def called(day):
            return "اليوم" if day == self.today else "غدًا" if day == tomorrow else day_text(day)

        for number, entry, sent in self.my_memos():
            _, at, _, text = reminder_parts(entry)
            facts = f'<span class="good">أُرسل التذكير {called(sent)}</span>' if sent else f'<span class="soon">يصلك على الواتساب {called(entry.due)} الساعة {at}</span>'
            by = self.person(entry.source)
            if by and entry.source != self.me:
                facts += f"<span>كتبها {escape(by)}</span>"
            cards += (f'<div class="card"><b>{escape(text)}</b><div class="facts">{facts}</div><div class="go">'
                      + self.form("/site/memo", f'<button name="done" value="{number}">خلص</button>') + "</div><details><summary>"
                      + ("ذكّرني مرة أخرى" if sent else "تغيير الموعد أو النص") + "</summary>"
                      + self.form("/site/memo", fields(escape(text), tomorrow if sent or entry.due < self.today else entry.due, at)
                                  + f'<button name="edit" value="{number}">حفظ</button>') + "</details></div>")
        return self.page("مذكراتي", f'<h1>مذكراتي <span>({len(self.my_memos())})</span></h1>'
                         '<p class="empty">هذه الصفحة لك وحدك. ما تكتبه هنا، أو ترسله في الواتساب مثل «ذكّرني بكذا»، يبقى حتى تضغط «خلص»، وتصلك رسالة واتساب في موعده.</p>'
                         f'<div class="box">{self.form("/site/memo", fields(values.get("text", ""), values.get("day", tomorrow), values.get("time", "08:00")) + "<button>حفظ المذكرة</button>")}</div>'
                         + (f'<br><div class="grid">{cards}</div>' if cards else '<p class="empty">لا توجد مذكرات الآن.</p>'), "/site/memo")

    def deal_fields(self, values, button):
        return (f'<label>اسم صاحب العرض<input name="name" required minlength="2" maxlength="120" list="names" value="{values.get("name", "")}"></label>'
                f'<label>ماذا يريد؟ المقاس والعدد والنوع<textarea name="work" rows="3" required minlength="2" maxlength="450">{values.get("work", "")}</textarea></label>'
                f'<div class="row"><label>السعر، إن عُرف<input name="price" inputmode="numeric" value="{values.get("price", "")}"></label>'
                f'<label>الهاتف، إن عُرف<input name="phone" type="tel" dir="ltr" maxlength="20" value="{values.get("phone", "")}"></label></div>'
                f'<label>متى نتابع معه؟ إن أردت<input type="date" name="due" value="{values.get("due", "")}"></label><br>{button}')

    def follower(self, values):
        chosen = "".join(f'<option{" selected" if values.get("person") == escape(name) else ""} value="{escape(name)}">{escape(shown)}</option>' for name, shown in self.managers)
        return f'<label>من يتابعها؟ إن أردت<select name="person"><option value="">بلا مسؤول بعد</option>{chosen}</select></label><br>'

    def my_deals(self):
        """The possible deals this person follows, the ones to call first."""
        return sorted(((number, deal) for number, deal in self.view["deals"].items() if self.is_me(self.view["deal_holders"].get(number, ""))),
                      key=lambda item: (item[1].due or "9999", -item[0])) if self.manager else []

    def follow(self, deal):
        return (f'<span class="{"late" if deal.due < self.today else "soon"}">المتابعة {"اليوم" if deal.due == self.today else day_text(deal.due)}</span>') if deal.due else ""

    def deals_page(self, values=None):
        """Offers that nobody agreed on yet, like a diary: the ones to follow up first, then the newest."""
        values, cards = {name: escape(text) for name, text in (values or {}).items()}, ""
        for number, deal in sorted(self.view["deals"].items(), key=lambda item: (item[1].due or "9999", -item[0])):
            _, phone, work = deal_parts(deal)
            hidden, call = f'<input type="hidden" name="seen" value="{stamp(deal)}">', f"0{phone[4:]}" if phone else ""
            facts = [f"<span>السعر {deal.amount:,} ₪</span>" if deal.amount else "<span>بلا سعر بعد</span>"]
            if phone:
                facts.append(f'<span>الهاتف <a href="tel:{call}" dir="ltr">{call}</a></span>')
            facts.append(self.follow(deal))
            holder = self.view["deal_holders"].get(number, "")
            facts.append(f"<span>المسؤول عنها: {escape(holder)}</span>" if holder else "<span>بلا مسؤول بعد</span>")
            facts.append(f"<span>سجّلها {escape(self.person(deal.source))} في {day_text(deal.day)}</span>")
            if self.last_edit(f"deal {number}"):
                facts.append(f'<span>{self.last_edit(f"deal {number}")}</span>')
            approve = "<details><summary>موافقة: تصير طلبًا</summary>" + self.form("/site/deals", hidden + (
                f'<div class="row"><label>السعر المتفق عليه<input name="price" inputmode="numeric" required value="{deal.amount or ""}"></label>'
                '<label>العربون، إن دُفع<input name="deposit" inputmode="numeric"></label></div>'
                f'<label>موعد التسليم<input type="date" name="until" min="{self.today}"></label><br>'
                f'<button name="approve" value="{number}" data-confirm="الموافقة على صفقة {escape(deal.name)}؟ يُفتح طلب في التصميم، ويُضاف السعر إلى حساب الزبون.">موافقة، وإرسالها إلى التصميم</button>')) + "</details>" if (
                    self.approver or self.is_me(holder)) else '<p class="empty">الموافقة عند سالم وإدارة المطبعة والمصمم، أو عند المسؤول عن الصفقة.</p>'
            shown = {"name": escape(deal.name), "work": escape(work), "price": str(deal.amount or ""), "phone": call, "due": deal.due}
            hand = "".join(f'<option value="{escape(name)}">{escape(shown_name)}</option>'
                           for name, shown_name in self.managers if self.normalize(name) != self.normalize(holder))
            hand = f'<details><summary>تحويل المسؤولية</summary>{self.form("/site/deals", hidden + f"""<label>من يتابعها؟<select name="person" required><option value="">اختر الاسم</option>{hand}</select></label><br><button name="hand" value="{number}">تحويل الصفقة</button>""")}</details>'
            cards += (f'<div class="card" id="d{number}"><b>{number} — {escape(deal.name)}</b><p>{escape(work)}</p><div class="facts">{"".join(facts)}</div>{approve}{hand}'
                      f'<details><summary>تعديل</summary>{self.form("/site/deals", hidden + self.deal_fields(shown, f"""<button name="edit" value="{number}">حفظ التعديل</button>"""))}</details>'
                      f'<details><summary>لم تتم الصفقة</summary>{self.form("/site/deals", hidden + f"""<button class="danger" name="drop" value="{number}" data-confirm="إخراج صفقة {escape(deal.name)} من القائمة؟ تبقى محفوظة في السجل.">لم تتم، أخرجها من القائمة</button>""")}</details></div>')
        waiting = self.view["deals"].values()
        total = sum(deal.amount for deal in waiting)
        return self.page("صفقات محتملة", f'<h1>صفقات محتملة <span>({len(waiting)})</span></h1><datalist id="names">{self.known_names()}</datalist>'
                         '<p class="empty">عروض لم يُتفق عليها بعد. لا تدخل في الطلبات ولا في حساب الزبون، ولا تصل عنها رسالة إلى الزبون. عند الموافقة تصير طلبًا وتبدأ من التصميم.</p>'
                         f'<details{"" if waiting and not values else " open"}><summary>تسجيل صفقة محتملة</summary><div class="box">{self.form("/site/deals", self.deal_fields(values, self.follower(values) + "<button>حفظ الصفقة</button>"))}</div></details>'
                         + (f"<p>مجموع الأسعار المكتوبة: <b>{total:,} ₪</b></p>" if total else "")
                         + (f'<div class="grid">{cards}</div>' if cards else '<p class="empty">لا توجد صفقات محتملة الآن.</p>'), "/site/deals")

    def may_void(self, sale):
        return self.manager or sale.source == self.me

    def sales_page(self, back=0, values=None, part=""):
        """Quick sales: a form, one day's list, and its month by day. Only managers also see what customers paid on orders."""
        values = {name: escape(text) for name, text in (values or {}).items()}
        part = part if part in {"cash", "day", "month"} else ""
        self.sent_from = f"sales-{part}" if part else ""

        def path(away, where):
            return f"/site/sales?s={where}&amp;d={away}" if part else f"/site/sales?d={away}#{where}" if away else f"/site/sales#{where}"

        today = date.fromisoformat(self.today)
        shown = today - timedelta(days=back)
        day, month = shown.isoformat(), shown.isoformat()[:7]
        this_month, label = month == self.today[:7], f"{month[5:]}/{month[:4]}"
        holders = "".join(f'<option{" selected" if values.get("holder") == escape(person) else ""}>{escape(person)}</option>' for person in dict.fromkeys(self.staff.values()))
        form = self.form("/site/sales", f"""<label>ماذا بِيع؟<input name="work" required minlength="2" maxlength="300" placeholder="مثل: 100 كرت" value="{values.get("work", "")}"></label>
<div class="row"><label>المبلغ بالشيكل<input name="amount" inputmode="numeric" required value="{values.get("amount", "")}"></label>
<label>طريقة الدفع<select name="method"><option>كاش</option><option{" selected" if values.get("method") == "تحويل" else ""}>تحويل</option><option class="wait"{" selected" if values.get("method") == LATER else ""}>{LATER}</option></select></label></div><br>
<label>اسم الزبون، ولازم إذا لم يدفع بعد<input name="name" maxlength="120" value="{values.get("name", "")}"></label>
<label class="later">عند من الشغل الآن؟<select name="holder"><option value="">خلص الشغل</option>{holders}</select></label>
<label class="later">متى سيدفع؟ إن عُرف<input type="date" name="promise" min="{self.today}" value="{values.get("promise", "")}"></label>
{self.design_field(html.unescape(values.get("design", "")), extra=' class="later"')}<button>سجّل البيع</button>""")
        sold = [sale for sale in self.view["sales"] if sale.day == day]
        spent = [entry for entry in self.view["expenses"] + self.view["returned"] if entry.day == day]

        def line(entry, text, *facts):
            undo = self.form("/site/sales", f'<button class="danger" name="void" value="{escape(entry.key)}" data-confirm='
                             f'"إلغاء هذا السطر بمبلغ {entry.amount:,} ₪؟ ألغِه فقط إذا سُجّل بالخطأ.">إلغاء</button>') if self.may_void(entry) else ""
            facts = " — ".join(escape(fact) for fact in (*facts, self.person(entry.source)) if fact)
            return (f'<div class="sale"><div>{escape(text)}<div class="facts">{facts}</div></div>'
                    f"{undo}<strong>{entry.amount:,} ₪</strong></div>")

        lines = "".join(line(sale, sale.detail.rpartition(" | ")[0], sale.name if sale.name != QUICK else "", sale.detail.rpartition(" | ")[2])
                        for sale in reversed(sold))
        quick = list(self.view["quick"].values())
        owed = sum(sale.amount for sale in self.view["unpaid"])
        name = "اليوم" if not back else "أمس" if back == 1 else f"يوم {day_text(day)}"
        links = f'<a href="{path(back + 1, "day")}">اليوم السابق</a>' + (
            f' — <a href="{path(back - 1, "day")}">اليوم التالي</a>' if back else "")

        def paid(start):
            return sum(row.amount for row in self.view["receipts"] if row.kind == "receipt" and row.day.startswith(start))

        rows = ""
        for number in range(31, 0, -1):
            one = f"{month}-{number:02}"
            sales, orders = sales_total(self.view, one), paid(one) if self.manager else 0
            if one <= self.today and (sales or orders):
                away = (today - date.fromisoformat(one)).days
                rows += (f'<tr><td><a href="{path(away, "day")}">{one[8:]}/{one[5:7]}</a></td><td>{sales:,}</td>'
                         + (f"<td>{orders:,}</td><td>{sales + orders:,}</td>" if self.manager else "") + "</tr>")
        total, orders = sales_total(self.view, month), paid(month) if self.manager else 0
        more = "<th>دفعات الطلبات والديون</th><th>المجموع</th>" if self.manager else ""
        table = (f"<table><thead><tr><th>اليوم</th><th>بيع سريع</th>{more}</tr></thead><tbody>{rows}</tbody><tfoot><tr><td>الشهر</td>"
                 f"<td>{total:,}</td>{f'<td>{orders:,}</td><td>{total + orders:,}</td>' if self.manager else ''}</tr></tfoot></table>"
                 if rows else '<p class="empty">لم يُسجَّل شيء في هذا الشهر.</p>')
        months = f'<a href="{path(back + shown.day, "month")}">الشهر السابق</a>' + (
            "" if this_month else f' — <a href="{path(0, "month")}">هذا الشهر</a>')
        out = sum(entry.amount for entry in self.view["expenses"] if entry.day.startswith(month))
        spend = self.form("/site/sales", f"""<div class="row"><label>لماذا؟<input name="why" required minlength="2" maxlength="300" placeholder="مثل: قهوة للمكتب" value="{values.get("why", "")}"></label>
<label>المبلغ بالشيكل<input name="spent" inputmode="numeric" required value="{values.get("spent", "")}"></label></div><br><button>سجّل المصروف</button>""")
        count = ("<details><summary>المبلغ الموجود فعلًا مختلف؟ صحّحه</summary>" + self.form("/site/sales", (
            '<div class="row"><label>عدّ الكاش واكتب كم يوجد الآن<input name="counted" inputmode="numeric" required></label>'
            '<button class="plain" data-confirm="هل هذا هو المبلغ الموجود فعلًا في الصندوق الآن؟">حفظ</button></div>')) + "</details>") if self.manager else ""
        main = self.form("/site/sales", (
            '<div class="row"><label>نقل مبلغ إلى الصندوق الرئيسي<input name="main" inputmode="numeric" required></label>'
            '<button class="plain" data-confirm="نقل هذا المبلغ من الصندوق الصغير إلى الصندوق الرئيسي؟">نقل</button></div>')) if self.manager else ""
        back_to_main = sum(entry.amount for entry in self.view["returned"] if entry.day.startswith(month))
        cash = (f'<div class="box" id="cash"><h2>{CASH}: {self.view["cash"]:,} ₪</h2>'
                '<p class="empty">يدخله البيع السريع المدفوع كاش فقط، وتُصرف منه حاجات المكتب. التحويل لا يدخله.</p>'
                f'{spend}<br>{main}<h2>ما خرج من الصندوق {name} <span>({len(spent)})</span></h2>'
                + ("".join(line(entry, entry.detail) for entry in reversed(spent)) or '<p class="empty">لا يوجد.</p>')
                + f'<p>صُرف {"هذا الشهر" if this_month else f"في شهر {label}"}: {out:,} ₪<br>نُقل إلى الصندوق الرئيسي: {back_to_main:,} ₪</p>{count}</div>')
        days = f'<div class="box" id="day"><h2>الطلبات السريعة {name} <span>({len(sold)})</span></h2>{lines or "<p class=empty>لا يوجد بيع سريع في هذا اليوم.</p>"}<p>{links}</p></div>'
        whole_month = f'<div class="box" id="month"><h2>شهر {label}، بالشيكل</h2>{table}<p>{months}</p></div>'
        if part:
            return self.page("الطلبات السريعة", '<p><a class="act" href="/site/sales">رجوع إلى الطلبات السريعة</a></p>' + {"cash": cash, "day": days, "month": whole_month}[part], "/site/sales")
        at = f"&amp;d={back}" if back else ""
        body = (f'<h1>الطلبات السريعة</h1><nav class="tiles"><a href="/site/sales?s=cash{at}" style="background:#8a5300"><strong>{self.view["cash"]:,} ₪</strong>{CASH}</a>'
                f'<a href="/site/sales?s=day{at}" style="background:#17694a"><strong>{sales_total(self.view, day):,} ₪</strong>بيع سريع {name}</a>'
                f'<a href="/site/sales?s=month{at}" style="background:#1c4587"><strong>{total:,} ₪</strong>بيع سريع {"هذا الشهر" if this_month else f"شهر {label}"}</a></nav>'
                f'<div class="box"><h2>زبون سريع</h2>{form}</div>'
                + (f'<div class="box" id="unpaid"><h2>شغل سريع مفتوح <span>({len(quick)})</span></h2><p>لم يُدفع بعد: {owed:,} ₪</p>{self.quick_cards(quick, "sales")}'
                   '<p class="empty">يُحسب المبلغ في المبيعات في اليوم الذي يُستلم فيه، والكاش ينتقل إلى «المال معي» عند من يستلمه من مسؤولي القبض.</p></div>' if quick else "") +
                f'{days}{cash}{whole_month}'
                '<p class="empty">البيع السريع لا يفتح طلبًا، ولا يغيّر حساب أي زبون، ولا يرسل رسالة. إذا دفع الزبون جزءًا فقط، افتح له طلبًا جديدًا.</p>')
        return self.page("الطلبات السريعة", body, "/site/sales")

    def chat_page(self, rows, busy=False):
        """This person's conversation with the shop's assistant, the same one as on WhatsApp."""
        talk = "".join(f'<p class="me">{escape(asked)}</p><p class="shop">{escape(reply)}</p>' for asked, reply in rows)
        if busy:
            talk = '<p class="shop">تُجاب رسالة أخرى الآن. حدّث الصفحة بعد لحظات لترى المحادثة.</p>'
        hint = "اكتب أمرًا أو سؤالًا أو تحديثًا…" if self.manager else f"اكتب مثلًا: طلب 5 {'خلص' if self.crew else 'جاهز'}"
        about = ('<p class="empty">اكتب بحرية وسيُنفَّذ فورًا، مثل: «أحمد دفع 500 كاش»، «طلب 3 خلصت الطباعة»، '
                 "«ابعث لعماد أن القارمة جاهزة».</p>" if self.manager else "")
        tips = "".join(f'<button type="button" class="plain" data-say="{text}">{text}</button>'
                       for text in ("ملخص اليوم", "التقرير اليومي", "قائمة الشغل")) if self.manager else ""
        form = self.form("/site/chat", f'<label><textarea name="text" rows="1" maxlength="4000" required '
                         f'aria-label="{hint}" placeholder="{hint}"></textarea></label><button data-wait="جارٍ الرد…">إرسال</button>')
        return self.page("محادثة", f'<h1>محادثة</h1>{about}<div class="chat" aria-live="polite">{talk}</div>'
                         f'<div class="tips" id="end">{tips}</div>' + form.replace("<form ", '<form class="say" ', 1), "/site/chat")

    def today_page(self, back):
        day = (date.fromisoformat(self.today) - timedelta(days=back)).isoformat()
        groups, seen = {}, set()
        for entry in self.entries:
            if entry.day == day and entry.key not in seen and not entry.kind.startswith("reminder"):  # memos are private
                seen.add(entry.key)
                groups.setdefault(self.person(entry.source) or "بلا اسم", []).append(
                    describe(entry, self.view["results"][entry.key]))
        links = f'<p><a href="/site/today?d={back + 1}">اليوم السابق</a>' + (
            f' — <a href="/site/today?d={back - 1}">اليوم التالي</a>' if back else "") + "</p>"
        body = f"<h1>ماذا أُنجز {'اليوم' if back == 0 else 'أمس' if back == 1 else ''} {day_text(day)}</h1>{links}"
        for name, lines in groups.items():
            body += (f'<div class="box"><h2>{escape(name)} <span>({len(lines)})</span></h2><ul class="log">'
                     + "".join(f"<li>{escape(line)}</li>" for line in lines) + "</ul></div>")
        return self.page("ماذا أُنجز", body + ("" if groups else '<p class="empty">لم يُسجَّل شيء في هذا اليوم.</p>'), "/site/today")
