# SPDX-License-Identifier: MIT
"""Contacts Only for RECEIVING: answer a sender only when its Apple-signed validation record names one of the owner's
contacts. Receive side only: nothing here sends Apple identity material, and nothing reads any keychain.

How it decides (design: /Volumes/m5pro/bench/requests/airdrop-15-contacts-only.md, PrivateDrop §2.4, owly SPEC §7):

1. The sender's `/Discover` and `/Ask` bodies carry `SenderRecordData`: a DER CMS SignedData blob signed by Apple.
   Seen from macOS 27.3 (airdrop-16): signer `CN=AppleIDValidationRecordSigning05`, issued by "Apple Application
   Integration 2 Certification Authority" (AAI2), which Apple Root CA issued; the signed content is an XML plist
   {Version: 2, altDsID, encDsID, ValidAsOf: date, SuggestValidDuration: 2592000, ValidatedEmailHashes: [hex],
   ValidatedPhoneHashes: [hex]} (64 hex digits each: SHA-256).
2. The record is verified with `openssl cms -verify` against the pinned AAI2 certificate as the only trust anchor
   (so a certificate that merely chains to Apple Root CA through another intermediate, such as a developer
   certificate, does not pass), and the signer's CN must start with "AppleIDValidationRecordSigning". Both pinned
   certificates come from apple.com/certificateauthority; their SHA-256 (of the DER) is checked before every use.
   Records older than SuggestValidDuration + 7 days, or dated more than a day ahead, are refused (assumption: Apple
   devices refresh records well within that).
3. The owner's contacts (imported from a vCard file) are hashed with SHA-256 in several normalizations (Apple's own is
   not public; see email_forms/phone_forms) and compared with the record's hashes.

Not done: the TLS client certificate is not bound to the record (senders present self-signed certificates on
/Discover), so someone who captured a contact's record could replay it to pass this filter; the BLE short-hash
pre-filter (wake AWDL only for contacts) is optional and not implemented (this receiver keeps AWDL up for the whole
window anyway).
"""
import datetime
import hashlib
import json
import logging
import os
import plistlib
import re
import stat
import subprocess
import tempfile
import threading
import time

from .config import LIB_DIR

log = logging.getLogger("airdrop.contacts")

CERT_DIR = os.path.join(LIB_DIR, "certs")
# sha256 of the DER of the pinned certificates (apple.com/certificateauthority, fetched 2026-12-06)
PINS = {
    "apple-root-ca.pem": "b0b1730ecbc7ff4505142c49f1295e6eda6bcaed7e2c68c5be91b5a11001f024",   # Apple Root CA
    "apple-aai2-ca.pem": "d3496f4b73cd67aab9f2fcb1d5aa41f8dc457769c455c792b70ddb19e92023d6",   # Apple Application Integration 2 CA (until 2028-05-24)
}
ANCHOR = "apple-aai2-ca.pem"
SIGNER_PREFIX = "AppleIDValidationRecordSigning"
RECORD_GRACE = 7 * 86400
MAX_RECORD = 64 << 10
MAX_BOOK = 8 << 20
FILE = os.path.join(".config", "omarchy-airdrop", "contacts")     # in the owner's home


class RecordError(Exception):
    pass


# ---------------------------------------------------------------------------------------------------------- pins

def pinned_anchor(cert_dir=CERT_DIR, pins=PINS, anchor=ANCHOR):
    """Path of the trust anchor after checking every pinned certificate's SHA-256; RecordError if one differs."""
    for name, want in pins.items():
        path = os.path.join(cert_dir, name)
        try:
            der = subprocess.run(["openssl", "x509", "-in", path, "-outform", "DER"], capture_output=True,
                                 timeout=10, check=True).stdout
        except (OSError, subprocess.SubprocessError) as e:
            raise RecordError(f"pinned certificate {name}: {e}") from None
        if hashlib.sha256(der).hexdigest() != want:
            raise RecordError(f"pinned certificate {name} does not match its SHA-256 pin")
    return os.path.join(cert_dir, anchor)


# ---------------------------------------------------------------------------------------------------------- records

class Record:
    def __init__(self, hashes, signer, valid_as_of):
        self.hashes, self.signer, self.valid_as_of = hashes, signer, valid_as_of


def parse_content(data, now=None):
    """The signed plist: (set of lowercase hex hashes, ValidAsOf as unix time or None). Defensive: unknown keys are
    ignored, hashes may be hex strings or 32 raw bytes."""
    try:
        d = plistlib.loads(data)
    except Exception as e:
        raise RecordError(f"record content is not a plist: {e}") from None
    if not isinstance(d, dict):
        raise RecordError("record content is not a dictionary")
    hashes = set()
    for key in ("ValidatedEmailHashes", "ValidatedPhoneHashes"):
        v = d.get(key) or []
        for h in v if isinstance(v, list) else []:
            if isinstance(h, bytes) and len(h) == 32:
                hashes.add(h.hex())
            elif isinstance(h, str) and re.fullmatch(r"[0-9a-fA-F]{64}", h.strip()):
                hashes.add(h.strip().lower())
    valid = d.get("ValidAsOf")
    if hasattr(valid, "timestamp") and getattr(valid, "tzinfo", None) is None:
        valid = valid.replace(tzinfo=datetime.timezone.utc)        # plistlib gives naive UTC datetimes
    when = valid.timestamp() if hasattr(valid, "timestamp") else None
    if when is not None:
        now = time.time() if now is None else now
        dur = d.get("SuggestValidDuration")
        dur = dur if isinstance(dur, int) and 0 < dur < 400 * 86400 else 30 * 86400
        if when > now + 86400:
            raise RecordError("record dated in the future")
        if now - when > dur + RECORD_GRACE:
            raise RecordError("record expired")
    return hashes, when


def verify_record(blob, anchor=None, signer_prefix=SIGNER_PREFIX, now=None):
    """Verify an Apple validation record (DER CMS). Returns a Record; RecordError when it is not one."""
    if not isinstance(blob, (bytes, bytearray)) or not 100 < len(blob) <= MAX_RECORD or blob[:1] != b"\x30":
        raise RecordError("no record (not DER)")
    anchor = anchor or pinned_anchor()
    with tempfile.TemporaryDirectory(prefix="airdrop-rec-") as tmp:
        signer = os.path.join(tmp, "signer.pem")
        r = subprocess.run(["openssl", "cms", "-verify", "-inform", "DER", "-CAfile", anchor, "-partial_chain",
                            "-purpose", "any", "-signer", signer, "-out", os.path.join(tmp, "content")],
                           input=bytes(blob), capture_output=True, timeout=15)
        if r.returncode != 0:
            err = (r.stderr.decode(errors="replace").strip().splitlines() or [""])[-1][-160:]
            raise RecordError(f"signature does not verify against the pinned Apple CA ({err})")
        with open(os.path.join(tmp, "content"), "rb") as f:
            content = f.read(MAX_RECORD)
        s = subprocess.run(["openssl", "x509", "-in", signer, "-noout", "-subject", "-nameopt", "RFC2253"],
                           capture_output=True, text=True, timeout=10)
    m = re.search(r"CN=([^,]+)", s.stdout)
    cn = m.group(1).strip() if m else ""
    if not cn.startswith(signer_prefix):
        raise RecordError(f"signed by {cn or 'an unknown certificate'}, not a validation record signer")
    hashes, when = parse_content(content, now)
    return Record(hashes, cn, when)


def record_from_body(body):
    """SenderRecordData from a /Discover or /Ask plist body (bytes or an already parsed dict), or None."""
    try:
        d = plistlib.loads(body) if isinstance(body, (bytes, bytearray)) else body
    except Exception:
        return None
    rec = d.get("SenderRecordData") if isinstance(d, dict) else None
    return bytes(rec) if isinstance(rec, (bytes, bytearray)) else None


# ---------------------------------------------------------------------------------------------------------- vCard

def _unfold(text):
    return re.sub(r"\r?\n[ \t]", "", text.replace("\r\n", "\n"))


def _qp(value, charset="utf-8"):
    import quopri
    try:
        return quopri.decodestring(value.encode("latin-1", "replace")).decode(charset, "replace")
    except LookupError:
        return quopri.decodestring(value.encode("latin-1", "replace")).decode("utf-8", "replace")


def parse_vcards(text):
    """[{"name", "emails", "phones"}] from vCard 2.1/3.0/4.0 text (FN/N, EMAIL, TEL; item1. groups, TYPE params,
    quoted-printable, tel:/mailto: URIs). Cards with no email and no phone are skipped."""
    cards, cur = [], None
    for line in _unfold(text).split("\n"):
        if ":" not in line:
            continue
        head, _, value = line.partition(":")
        parts = head.split(";")
        prop = parts[0].split(".")[-1].strip().upper()
        params = [p.upper() for p in parts[1:]]
        if any("QUOTED-PRINTABLE" in p for p in params):
            cs = next((p.split("=", 1)[1] for p in params if p.startswith("CHARSET=")), "utf-8")
            value = _qp(value, cs.lower())
        value = value.strip()
        if prop == "BEGIN" and value.upper() == "VCARD":
            cur = {"name": "", "emails": [], "phones": []}
        elif prop == "END" and value.upper() == "VCARD":
            if cur and (cur["emails"] or cur["phones"]):
                if not cur["name"]:
                    cur["name"] = (cur["emails"] or cur["phones"])[0]
                cards.append(cur)
            cur = None
        elif cur is None:
            continue
        elif prop == "FN" and value:
            cur["name"] = value.replace("\\,", ",").replace("\\;", ";")
        elif prop == "N" and value and not cur["name"]:
            f = [x for x in value.split(";")]
            cur["name"] = " ".join(x for x in (f[1:2] + f[0:1]) if x).strip()
        elif prop == "EMAIL" and value:
            v = re.sub(r"^mailto:", "", value, flags=re.I)
            if v not in cur["emails"]:
                cur["emails"].append(v)
        elif prop == "TEL" and value:
            v = re.sub(r"^tel:", "", value, flags=re.I)
            if v not in cur["phones"]:
                cur["phones"].append(v)
    return cards


# ---------------------------------------------------------------------------------------------------------- normalization

def email_forms(email):
    """Strings to hash for an email address. Assumption (Apple's normalization is not public): the address trimmed and
    lowercased (Apple IDs are case-insensitive); the address as written is also tried."""
    e = email.strip()
    forms = [e.lower()]
    if e != e.lower():
        forms.append(e)
    return [f for f in forms if "@" in f]


def phone_forms(phone, country="1"):
    """Strings to hash for a phone number. Assumption (not public; PrivateDrop shows digits only): E.164 digits with
    the country code, without and with "+". Numbers written without a country code get COUNTRY (calling code, default
    1 = North America: 10 digits, or 11 starting with 1); a leading 00 (and 011 in North America) is the international
    prefix; elsewhere one leading 0 (trunk prefix) is dropped. The digits as written are also tried."""
    p = re.split(r";ext=|;|,|\s*(?:ext\.?|x)\s*\d+$", phone.strip(), flags=re.I)[0]
    plus = p.lstrip().startswith("+")
    digits = re.sub(r"\D", "", p)
    if not digits:
        return []
    cc = re.sub(r"\D", "", str(country or "")) or "1"
    if plus:
        e164 = digits
    elif digits.startswith("00"):
        e164 = digits[2:]
    elif cc == "1" and digits.startswith("011"):
        e164 = digits[3:]
    elif cc == "1":
        e164 = digits if (len(digits) == 11 and digits.startswith("1")) else ("1" + digits if len(digits) == 10 else digits)
    else:
        e164 = cc + (digits[1:] if digits.startswith("0") else digits)
    forms = [e164, "+" + e164]
    if digits not in forms:
        forms.append(digits)
    return forms


def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def contact_hashes(card, country="1"):
    out = set()
    for e in card.get("emails", []):
        out.update(sha(f) for f in email_forms(e))
    for p in card.get("phones", []):
        out.update(sha(f) for f in phone_forms(p, country))
    return out


# ---------------------------------------------------------------------------------------------------------- the book

def book_path(home):
    return os.path.join(home, FILE)


def save_book(path, cards, source=""):
    """Write the contacts file (JSON) readable by its owner only (the root daemon reads it too)."""
    d = os.path.dirname(path)
    os.makedirs(d, mode=0o700, exist_ok=True)
    os.chmod(d, 0o700)
    data = json.dumps({"version": 1, "imported": time.time(), "source": os.path.basename(source),
                       "contacts": cards}, indent=1, ensure_ascii=False)
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(data + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def read_book(path, uid=None):
    """The contacts file as a dict, or None when there is none. Refuses links, files of another owner than UID (the
    daemon reads it as root from the owner's home) and oversized files."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise ValueError(f"cannot open {path}: {e}") from None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{path} is not a regular file")
        if uid is not None and st.st_uid != uid:
            raise ValueError(f"{path} belongs to another user")
        if st.st_size > MAX_BOOK:
            raise ValueError(f"{path} is too large")
        d = json.loads(f.read(MAX_BOOK + 1))
    if not isinstance(d, dict) or not isinstance(d.get("contacts"), list):
        raise ValueError(f"{path} is not an omarchy-airdrop contacts file")
    return d


class Gate:
    """The daemon's Contacts Only filter: allow(body) -> (contact name or None, reason). Reloads the owner's contacts
    file when it changes; caches verified records by their SHA-256."""

    def __init__(self, owner, country="1", anchor=None, signer_prefix=SIGNER_PREFIX):
        self.owner, self.country = owner, country
        self.anchor, self.signer_prefix = anchor, signer_prefix
        self.lock = threading.Lock()
        self.cache = {}           # record sha256 -> (time, Record or RecordError)
        self.key = None           # (path, mtime, size) of the loaded book
        self.index = {}           # hash -> contact name
        self.count = 0
        self.updated = None

    def load(self):
        """(Re)read the owner's contacts file if it changed. Returns the number of contacts; ValueError if unusable."""
        pw = self.owner()
        if pw is None:
            raise ValueError("no owner user")
        path = book_path(pw.pw_dir)
        try:
            st = os.lstat(path)
            key = (path, st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            key = None
        with self.lock:
            if key == self.key and key is not None:
                return self.count
        d = read_book(path, pw.pw_uid) if key else None
        index = {}
        for c in (d or {}).get("contacts", []):
            if isinstance(c, dict):
                for h in contact_hashes(c, self.country):
                    index[h] = str(c.get("name") or "contact")
        with self.lock:
            self.key, self.index = key, index
            self.count = len((d or {}).get("contacts", []))
            self.updated = (d or {}).get("imported")
        return self.count

    def info(self):
        with self.lock:
            return {"count": self.count, "updated": self.updated}

    def record(self, blob):
        k = hashlib.sha256(blob).hexdigest()
        now = time.monotonic()
        with self.lock:
            hit = self.cache.get(k)
            if hit and now - hit[0] < 900:
                res = hit[1]
                if isinstance(res, RecordError):
                    raise res
                return res
        try:
            res = verify_record(blob, self.anchor, self.signer_prefix)
        except RecordError as e:
            res = e
        except (OSError, subprocess.SubprocessError) as e:
            raise RecordError(f"cannot verify: {e}") from None
        with self.lock:
            if len(self.cache) > 64:
                self.cache.clear()
            self.cache[k] = (now, res)
        if isinstance(res, RecordError):
            raise res
        return res

    def allow(self, body):
        """(contact name, None) when BODY's sender record is valid and matches a contact; else (None, reason)."""
        try:
            self.load()
        except ValueError as e:
            return None, f"contacts: {e}"
        blob = record_from_body(body)
        if blob is None:
            return None, "no sender record"
        try:
            rec = self.record(blob)
        except RecordError as e:
            return None, str(e)
        with self.lock:
            for h in rec.hashes:
                if h in self.index:
                    return self.index[h], None
        return None, "not in contacts"
