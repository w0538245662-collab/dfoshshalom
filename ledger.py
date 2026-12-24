"""Durable structured print-shop records backed by the existing Google Sheet."""

import os
import re
from dataclasses import astuple, dataclass
from datetime import date

TAB = "'حركات المطبعة'"
MENU_TAB = "'منيو المطبعة'"
WORKERS_TAB = "'العمال والرواتب'"
BANK_TAB = "'الأرصدة البنكية'"
INVENTORY_TAB = "'مخزون المطبعة'"
CHATS_TITLE = "محادثات واتساب"
CHATS_TAB = f"'{CHATS_TITLE}'"
CHATS_HEADER = ["معرف الرسالة", "الوقت", "المرسل", "الرسالة", "الرد"]
OPERATIONS = {
    "زبون جديد": "customer",
    "دين جديد": "debt",
    "مقبوض": "receipt",
    "دفعة مستلمة": "receipt",
    "شيك مستلم": "check",
    "شغل جديد": "job",
    "طلب جديد": "job",
    "تسجيل سعر": "price",
}
JOB_STATUSES = ("جديد", "قيد العمل", "جاهز", "تم التسليم")
AMOUNT = re.compile(r"([0-9٠-٩۰-۹]+|[0-9٠-٩۰-۹]{1,3}(?:[,٬.][0-9٠-٩۰-۹]{3})+)(?:\s*(?:₪|شيكل|شكل))?")
PAYMENT = re.compile(r"(.+?)\s+(?:دفع|دافع|دافِع)\s+(.+)")
# Plain wording such as "سجل <name> زبون جديد باقي حساب عليه 22.400" or "زبون جديد <name>".
NEW_CUSTOMER = re.compile(
    r"(?:السلام عليكم\s+)?(?:(?P<verb>سجل|سجلي|ضيف|أضف|اضف)\s+)?"
    r"(?:زبون جديد\s+(?:(?:اسمه|اسمها|الاسم)\s+)?(?P<after>.{2,120}?)|(?P<before>.{2,120}?)\s+زبون جديد)"
    r"(?:(?:\s+(?:باقي|الباقي|حساب|حسابه|دين|مبلغ|رصيد|رصيده|عليه|عليها))+\s+"
    r"(?P<amount>[0-9٠-٩۰-۹][0-9٠-٩۰-۹,٬.]*(?:\s*(?:₪|شيكل|شكل))?))?(?:\s+سجل جديد)?"
)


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

def parse_command(text, normalize):
    parts = [part.strip() for part in text.split("|")]
    prefix = normalize(parts[0])
    kind = OPERATIONS.get(prefix)
    if kind is None:
        payment = PAYMENT.fullmatch(text.strip().rstrip("."))
        if payment and AMOUNT.fullmatch(payment[2]):
            name = payment[1].strip()
            if not 2 <= len(name) <= 120:
                raise ValueError("اكتب اسم الزبون الكامل.")
            return ("receipt", name, parse_amount(payment[2]), "", "", True)
        return None
    if len(parts) < 2 or not 2 <= len(parts[1]) <= 120:
        raise ValueError("اكتب الاسم بعد علامة |.")
    name = parts[1]
    if kind == "customer" and len(parts) == 2:
        return kind, name, 0, "", "", False
    if kind in {"debt", "receipt", "check", "price"} and len(parts) == 3:
        return kind, name, parse_amount(parts[2]), "", "", False
    if kind == "job" and len(parts) in {4, 5} and 1 <= len(parts[2]) <= 500:
        due = ""
        if len(parts) == 5:
            try:
                due = date.fromisoformat(parts[4]).isoformat()
            except ValueError as error:
                raise ValueError("اكتب تاريخ التسليم بصيغة سنة-شهر-يوم.") from error
        return kind, name, parse_amount(parts[3]), parts[2], due, False
    raise ValueError("البيانات ناقصة. اكتب «طريقة التسجيل» لعرض الصيغ.")


def project(entries, normalize):
    balances = {}
    results = {}
    receipts = []
    checks = []
    jobs = []
    prices = {}
    statuses = {}
    for entry in entries:
        if entry.key in results:
            continue
        key = normalize(entry.name)
        existing_name, previous = balances.get(key, (entry.name, 0))
        balance = previous
        if entry.kind in {"opening", "adjustment"}:
            balance = entry.amount
        if entry.kind == "debt":
            balance += entry.amount
        if entry.kind == "receipt":
            balance = max(0, previous - entry.amount)
        if entry.kind in {"receipt", "historical_receipt"}:
            receipts.append(entry)
        if entry.kind == "check":
            checks.append(entry)
        if entry.kind == "job":
            jobs.append(entry)
            statuses[entry.key] = JOB_STATUSES[0]
        if entry.kind == "status":
            # detail is "status | job detail"; it applies to the latest such job so far.
            status, _, detail = entry.detail.partition(" | ")
            job = next((job for job in reversed(jobs)
                        if normalize(job.name) == key and job.detail == detail), None)
            if job:
                statuses[job.key] = status
        if entry.kind == "price":
            prices[key] = entry
        if entry.kind in {"opening", "adjustment", "customer", "debt", "receipt", "check", "job"}:
            balances[key] = (existing_name, balance)
        results[entry.key] = (existing_name, previous, balance)
    return dict(balances=balances, receipts=receipts, checks=checks, jobs=jobs,
                prices=prices, results=results, statuses=statuses)


def open_jobs(view):
    return [job for job in view["jobs"] if view["statuses"][job.key] != JOB_STATUSES[-1]]


def job_line(job, view):
    return (f"{job.name} — {job.detail} — {job.amount:,} ₪ — الحالة: {view['statuses'][job.key]}"
            + (f" — التسليم {job.due}" if job.due else ""))


def describe(entry, result):
    """Confirmation text for a saved entry; result is project()["results"][entry.key]."""
    name, previous, balance = result
    amount = entry.amount
    if entry.kind == "receipt":
        text = (f"{name} — الرصيد قبل القبض: {previous:,} ₪. "
                f"المقبوض المسجّل: {amount:,} ₪. المتبقي: {balance:,} ₪.")
        if amount > previous:
            text += f" المبلغ غير المخصّص لدين: {amount - previous:,} ₪."
        return text
    if entry.kind == "debt":
        return f"{name} — سُجّل دين بقيمة {amount:,} ₪. الرصيد المتبقي {balance:,} ₪."
    if entry.kind == "check":
        return f"سُجّل شيك مستلم باسم {name} بقيمة {amount:,} ₪، بانتظار التحصيل."
    if entry.kind == "job":
        return f"سُجّل طلب شغل باسم {name} بسعر {amount:,} ₪."
    if entry.kind == "status":
        status, _, detail = entry.detail.partition(" | ")
        return f"شغل {entry.name} ({detail}) — الحالة الآن: {status}."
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
    if entry.kind == "note":
        return f"حُفظت ملاحظة: {entry.name} — {entry.detail}"
    return f"سُجّل الزبون {name}."


class SheetLedger:
    def __init__(self, spreadsheet_id):
        self.spreadsheet_id = spreadsheet_id
        self.service = None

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
        return self.service.spreadsheets().values()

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

    def append(self, entry):
        try:
            self.values().append(
                spreadsheetId=self.spreadsheet_id,
                range=f"{TAB}!A:H",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [list(astuple(entry))]},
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
            sheets = self.values() and self.service.spreadsheets()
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
