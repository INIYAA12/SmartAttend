"""Input validation shared by the web forms and every CSV import.

Each cleaner returns (clean_value, error). `error` is None when the value is
acceptable, otherwise a short human-readable message. Nothing here touches the
database except `canonical_department`, which only reads.
"""

import csv
import io
import re

MAX_CSV_ROWS = 5000
MAX_CSV_BYTES = 2 * 1024 * 1024

_NAME_PUNCT = " .'-"
_DISPOSABLE_DOMAINS = {
    "mailinator.com", "10minutemail.com", "guerrillamail.com", "tempmail.com", "temp-mail.org",
    "yopmail.com", "trashmail.com", "throwawaymail.com", "getnada.com", "sharklasers.com",
    "dispostable.com", "maildrop.cc", "fakeinbox.com", "mintemail.com",
}
_PLACEHOLDER_DOMAINS = {"test.com", "test.test", "example.com", "example.org", "example.net",
                        "email.com", "mail.com.com", "abc.com", "xyz.com", "domain.com"}
_PLACEHOLDER_LOCALS = {"test", "tester", "abc", "abcd", "asdf", "qwerty", "xyz", "none", "na", "null",
                       "noemail", "nomail", "demo", "sample", "user", "email"}
_EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)*\.[a-z]{2,24}$")


def clean_person_name(value, label="Name"):
    """Letters, spaces and . ' - only. No digits or symbols."""
    v = re.sub(r"\s+", " ", (value or "").strip())
    if not v:
        return None, f"{label} is required."
    if len(v) < 2 or len(v) > 100:
        return None, f"{label} must be 2–100 characters."
    if not v[0].isalpha():
        return None, f"{label} must start with a letter."
    bad = [c for c in v if not (c.isalpha() or c in _NAME_PUNCT)]
    if bad:
        return None, f"{label} can only contain letters (no digits or symbols like '{bad[0]}')."
    if sum(c.isalpha() for c in v) < 2:
        return None, f"{label} must contain at least 2 letters."
    if re.search(r"(--|''|\.\.|-\s|\s-|'\s|\s')", v):
        return None, f"{label} has misplaced punctuation."
    if v.islower() or v.isupper():
        v = v.title()
    return v, None


def clean_email(value, required=True):
    v = (value or "").strip().lower()
    if not v:
        return (None, "Email is required.") if required else (None, None)
    if len(v) > 120:
        return None, "Email is too long."
    if not _EMAIL_RE.match(v) or ".." in v:
        return None, f"'{value.strip()}' is not a valid email address."
    local, domain = v.rsplit("@", 1)
    if len(local) > 64 or local.startswith(".") or local.endswith("."):
        return None, "Email has an invalid name part."
    if domain in _DISPOSABLE_DOMAINS:
        return None, "Disposable/temporary email addresses are not accepted."
    if domain in _PLACEHOLDER_DOMAINS or local in _PLACEHOLDER_LOCALS or len(set(local)) == 1:
        return None, "That looks like a placeholder email. Enter the real address."
    return v, None


def clean_cgpa(value):
    """Optional. Plain decimal 0–10 with at most 2 decimals (rejects nan, inf, 1e3, negatives)."""
    v = (value or "").strip()
    if not v:
        return None, None
    if not re.fullmatch(r"\d{1,2}(\.\d{1,2})?", v):
        return None, "CGPA must be a number like 8.4 (digits only, 0–10)."
    f = float(v)
    if not 0 <= f <= 10:
        return None, "CGPA must be between 0 and 10."
    return f, None


def clean_year(value):
    v = (value or "").strip()
    if v not in {"1", "2", "3", "4"}:
        return None, "Year must be 1, 2, 3 or 4."
    return v, None


def clean_semester(value, year=None):
    v = (value or "").strip()
    if v not in {str(i) for i in range(1, 9)}:
        return None, "Semester must be a number from 1 to 8."
    if year and int(v) not in (2 * int(year) - 1, 2 * int(year)):
        return None, f"Semester {v} doesn't match year {year} (expected {2 * int(year) - 1} or {2 * int(year)})."
    return v, None


def clean_section(value):
    v = (value or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{1,2}", v):
        return None, "Section must be 1–2 letters (e.g. A)."
    return v, None


def clean_department(value, existing=None):
    """Letters, spaces, & . - only. Re-uses the spelling of an existing department (case-insensitive)."""
    v = re.sub(r"\s+", " ", (value or "").strip())
    if not v:
        return None, "Department is required."
    if len(v) < 2 or len(v) > 60:
        return None, "Department must be 2–60 characters."
    if not re.fullmatch(r"[A-Za-z][A-Za-z &.\-]*", v):
        return None, "Department can only contain letters (no digits or symbols)."
    for e in existing or []:
        if e and e.lower() == v.lower():
            return e, None
    return (v.title() if (v.islower() or v.isupper()) and len(v) > 4 else v), None


def clean_subject_code(value):
    v = (value or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9\-_.]{1,19}", v) or not re.search(r"[A-Z]", v):
        return None, "Subject code must be 2–20 characters of letters/digits (e.g. CS309) and include a letter."
    return v, None


def clean_subject_name(value):
    v = re.sub(r"\s+", " ", (value or "").strip())
    if not v:
        return None, "Subject name is required."
    if len(v) < 2 or len(v) > 120:
        return None, "Subject name must be 2–120 characters."
    if sum(c.isalpha() for c in v) < 2:
        return None, "Subject name must contain letters (not just numbers)."
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 &.,'()\-/+:]*", v):
        return None, "Subject name contains unsupported symbols."
    return v, None


def clean_exam_name(value):
    v = re.sub(r"\s+", " ", (value or "").strip())
    if not v:
        return None, "Exam name is required."
    if len(v) > 100:
        return None, "Exam name is too long (max 100 characters)."
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .,&()\-_/#+]*", v):
        return None, "Exam name has unsupported characters."
    return v, None


def clean_mark(value, maximum=None, label="Mark"):
    """A finite, non-negative number with at most 2 decimals (rejects nan/inf/1e9)."""
    raw = (value or "").strip() if isinstance(value, str) else str(value)
    if not re.fullmatch(r"\d{1,6}(\.\d{1,2})?", raw):
        return None, f"{label} '{raw}' is not a valid number."
    f = float(raw)
    if maximum is not None and f > maximum:
        return None, f"{label} {f:g} is above the maximum ({maximum:g})."
    return f, None


def clean_username(value):
    v = (value or "").strip()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9._\-]{2,31}", v):
        return None, "Username must be 3–32 characters, start with a letter, and use only letters, digits, . _ -"
    return v, None


def dept_code(department):
    words = re.findall(r"[A-Za-z]+", department or "")
    if not words:
        return "GEN"
    if len(words) == 1:
        return words[0][:4].upper()
    return "".join(w.upper() if w.isupper() else w[0].upper() for w in words)


# ---- CSV ---------------------------------------------------------------
def _norm_header(h):
    return re.sub(r"[^a-z0-9]+", "_", (h or "").strip().lower()).strip("_")


def csv_safe(value):
    """Neutralise spreadsheet formula injection in exported text cells."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def read_csv_upload(file_storage, required, aliases=None):
    """Parse an uploaded CSV. Returns (rows, error). Each row is
    {'_line': n, <normalised header>: value}. `required` are canonical column
    names; `aliases` maps alternative header names onto canonical ones."""
    aliases = aliases or {}
    if not file_storage or not file_storage.filename:
        return None, "Choose a CSV file to upload."
    if not file_storage.filename.lower().endswith(".csv"):
        return None, "Only .csv files are accepted."
    raw = file_storage.stream.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        return None, "CSV is too large (limit 2 MB)."
    if not raw.strip():
        return None, "The CSV file is empty."
    if b"\x00" in raw:
        return None, "That doesn't look like a text CSV file."
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    try:
        sample = text[:4096]
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        header = next(reader, None)
        if not header:
            return None, "The CSV has no header row."
        cols = []
        for h in header:
            n = _norm_header(h)
            cols.append(aliases.get(n, n))
        missing = [c for c in required if c not in cols]
        if missing:
            return None, "Missing required column(s): " + ", ".join(missing) + ". Download the template to see the expected headers."
        rows = []
        for i, rec in enumerate(reader, start=2):
            if not any((c or "").strip() for c in rec):
                continue
            row = {"_line": i}
            for k, c in enumerate(cols):
                row.setdefault(c, (rec[k].strip() if k < len(rec) and rec[k] is not None else ""))
            rows.append(row)
            if len(rows) > MAX_CSV_ROWS:
                return None, f"Too many rows (limit {MAX_CSV_ROWS})."
    except csv.Error as exc:
        return None, f"Couldn't read the CSV: {exc}"
    if not rows:
        return None, "The CSV has a header but no data rows."
    return rows, None
