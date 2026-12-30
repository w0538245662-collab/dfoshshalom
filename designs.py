"""Design files. They are kept in the shop's own Google Drive, because the free server loses its disk.

A small script in the shop's Google account (see google-script) hands out a short-lived permission that reaches only the
files this program created. The browser then sends the file straight to Google, so a large one never passes through here.
"""
import hashlib
import hmac
import json
import re
import time
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

API = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id"
FOLDER_NAME, FOLDER_TYPE = "تصاميم المطبعة", "application/vnd.google-apps.folder"
LARGEST = 500 * 1024 * 1024
TOKEN_SECONDS = 600
lock = Lock()
known = {"token": None, "until": 0.0, "folder": None}


class DesignsUnavailable(Exception):
    """Google Drive did not answer, or the script is not connected."""


def valid_link(url, secret):
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.netloc == "script.google.com" and parts.path.endswith("/exec") and len(secret) >= 32


def ask(url, headers=None, body=None, method=None):
    """Returns (response headers, parsed JSON)."""
    try:
        with urlopen(Request(url, data=body, headers=headers or {}, method=method), timeout=20) as response:
            text = response.read(1048576)
            return response.headers, json.loads(text) if text.strip() else {}
    except HTTPError as error:
        with error:
            print(f"Design storage refused ({error.code})", flush=True)
            if error.code in {401, 403, 404}:
                known.update(token=None, folder=None)  # asked for again next time
        raise DesignsUnavailable from error
    except (URLError, OSError, ValueError) as error:
        print(f"Design storage unavailable ({type(error).__name__})", flush=True)
        raise DesignsUnavailable from error


def token(link):
    with lock:
        if known["token"] is None or time.monotonic() > known["until"]:
            url, secret = link
            now = str(int(time.time()))
            sign = hmac.new(secret.encode(), f"token:{now}".encode(), hashlib.sha256).hexdigest()
            _, answer = ask(url, {"Content-Type": "application/json"}, json.dumps({"time": now, "sign": sign}).encode())
            if not isinstance(answer, dict) or not isinstance(answer.get("token"), str):
                print("Design script refused", flush=True)
                raise DesignsUnavailable
            known.update(token=answer["token"], until=time.monotonic() + TOKEN_SECONDS)
        return known["token"]


def drive(link, url, content=None, method=None, headers=None):
    return ask(url, {"Authorization": f"Bearer {token(link)}", **({"Content-Type": "application/json; charset=utf-8"} if content is not None else {}),
                     **(headers or {})}, json.dumps(content).encode() if content is not None else None, method)


def folder(link):
    if known["folder"] is None:
        query = f"name = '{FOLDER_NAME}' and mimeType = '{FOLDER_TYPE}' and trashed = false"
        found = drive(link, API + "?" + urlencode({"q": query, "fields": "files(id)", "orderBy": "createdTime"}))[1].get("files")
        known["folder"] = found[0]["id"] if found else drive(
            link, API + "?fields=id", {"name": FOLDER_NAME, "mimeType": FOLDER_TYPE})[1]["id"]
    return known["folder"]


def clean_name(name):
    """The name without anything that would break a ledger row; the ending is kept."""
    name = " ".join(re.sub(r"[\x00-\x1f\x7f\u200e\u200f\u202a-\u202e\u2066-\u2069|/\\]", " ", name).split()) or "تصميم"
    stem, dot, ending = name.rpartition(".")
    return f"{stem[:100]}.{ending}" if dot and stem and len(ending) <= 8 else name[:100]


def start(link, name, size, kind, origin):
    """Open an upload. Returns the address the browser sends the file to; it accepts this one file only."""
    if not re.fullmatch(r"[0-9]{1,12}", size) or not 0 < int(size) <= LARGEST:
        raise ValueError("الملف فارغ أو أكبر من 500 ميغا.")
    if not re.fullmatch(r"[\w.+-]{1,60}/[\w.+-]{1,100}", kind, re.ASCII):
        kind = "application/octet-stream"
    headers, _ = drive(link, UPLOAD, {"name": clean_name(name), "parents": [folder(link)]}, headers={
        "X-Upload-Content-Type": kind, "X-Upload-Content-Length": size, "Origin": origin})
    address = headers.get("Location") or ""
    if not address.startswith("https://www.googleapis.com/upload/drive/"):
        raise DesignsUnavailable
    return address


def attach(link, file_id):
    """Check that the file arrived in our folder and let whoever has its address download it. Returns its name."""
    if not re.fullmatch(r"[\w-]{10,100}", file_id, re.ASCII):
        raise DesignsUnavailable
    _, found = drive(link, f"{API}/{quote(file_id)}?fields=name,parents,trashed")
    if folder(link) not in found.get("parents", []) or found.get("trashed"):
        raise DesignsUnavailable
    drive(link, f"{API}/{quote(file_id)}/permissions?fields=id", {"role": "reader", "type": "anyone"})
    return clean_name(found["name"])
