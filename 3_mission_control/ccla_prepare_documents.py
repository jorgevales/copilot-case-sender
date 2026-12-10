"""
CCLA Static Oversight - prepare case files for the review bundle.

Turns each file into one or more entries for the bundle's top-level "documents" list:
  {documentId, instructionId, fileName, fileType, uploadedAt, mapOriginLabel, contentBase64}
plus two keys for the packer only (bundles.run_documents takes them out before sending):
  preparationNote   what was done to the file (e.g. image wrapped in PDF)
  fileIssue         why the file may not be readable (locked, damaged, empty, unsupported) - the packer lists these
                    for the agents in documentMap.fileIssues.  A file with an issue is STILL sent (as it is), so
                    Mission Control reports it as an unreadable file and the rest of the bundle goes on.

What it does, per file type (the merged workflow takes ONLY the ROUTED_TYPES below - it has no image route):
  PDF                         -> sent as is (application/pdf); checked for a PDF header and a password
  JPG, PNG, TIFF, GIF, BMP    -> wrapped in a PDF (one page per image frame, each at most A4-sized: see images_to_pdf),
                                 sent as application/pdf (without Pillow: sent as the image, flagged CONVERSION FAILED)
  XLSX, DOCX                  -> sent as is; a password-protected or damaged file is flagged
  CSV, HTML, TXT, JSON        -> sent as is with the exact type Mission Control routes on
  XLS, ODS                    -> converted to XLSX with LibreOffice (if installed)
  DOC, RTF, ODT               -> converted to DOCX with LibreOffice (if installed)
  PPT, PPTX                   -> converted to PDF with LibreOffice (if installed)
  EML (saved e-mail)          -> headers and body as text/plain, plus each attachment as its own entry
  MSG (Outlook e-mail)        -> same as EML if the extract_msg package is installed
  Anything else, or a conversion that fails -> sent with its own type; the workflow marks it
                                 CONVERSION FAILED and the final file warns the UK reviewer.
  Any PDF over 10 pages (pypdf) -> split into parts of up to 10 pages, one entry each (see split_long_pdf).

Bulk: prepare_many() prepares many files at once in parallel workers; one broken file never stops the others.
Temporary files (LibreOffice, .msg) go under TEMP_DIR (set by the caller to a folder under RUNTIME_ROOT), never the
system drive.  Uses only the Python standard library plus Pillow (images) and pypdf (locked-PDF check), both optional.
Nothing is uploaded anywhere.
Test from the command line:  python ccla_prepare_documents.py <file> [<file> ...]
"""
import base64, concurrent.futures, io, json, logging, mimetypes, os, shutil, subprocess, sys, tempfile, zipfile
from email import policy
from email.parser import BytesParser
from pathlib import Path

PDF = "application/pdf"
ROUTED_TYPES = {  # exact values the conversion workflow's Conditions check
    ".pdf": PDF,
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".csv": "text/csv",
    ".html": "text/html", ".htm": "text/html",
    ".txt": "text/plain",
    ".json": "application/json",
}
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".tif": "image/tiff",
               ".tiff": "image/tiff", ".gif": "image/gif", ".bmp": "image/bmp"}
LIBREOFFICE_TARGET = {".xls": "xlsx", ".ods": "xlsx", ".doc": "docx", ".rtf": "docx", ".odt": "docx",
                      ".ppt": "pdf", ".pptx": "pdf"}
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # a password-protected .docx/.xlsx is stored in this (old Office) container
TEMP_DIR = None                           # the caller sets a folder under RUNTIME_ROOT (no writes on the system drive)
WORKERS = 8
MAX_SIDE = 2480                           # px: a longer image side is scaled down to this (A4 long side at ~212 dpi)
A4_LONG_INCHES = 11.69
A4_LONG_PT = 842                          # the vision step rejects bigger pages (run c445b681: a 55x41-inch page)
PAGES_PER_PART = 10                       # longer PDFs are split: scanned pages take a lot of memory in Mission Control
logging.getLogger("pypdf").setLevel(logging.ERROR)   # a damaged PDF is flagged in fileIssue, not as console noise


# Describe one review document and attach its contents to that record.
def _entry(document_id, instruction_id, file_name, file_type, uploaded_at, origin, data, note="", issue=""):
    e = {"documentId": document_id, "instructionId": instruction_id, "fileName": file_name,
         "fileType": file_type, "uploadedAt": uploaded_at, "mapOriginLabel": origin,
         "contentBase64": base64.b64encode(data).decode("ascii")}
    if note:
        e["preparationNote"] = note  # for your own log; the workflow does not use it
    if issue:
        e["fileIssue"] = issue
    return e


def _own_type(file_name):
    return mimetypes.guess_type(file_name)[0] or "application/octet-stream"


# Check whether a PDF can be read before trying to prepare it for review.
def pdf_problem(data):
    """'' when the PDF looks readable, else why not (no header, or it needs a password to open)."""
    if b"%PDF" not in data[:1024]:
        return "damaged PDF (no PDF header)"
    if b"/Encrypt" not in data:
        return ""
    try:
        from pypdf import PdfReader
    except ImportError:
        return "encrypted PDF (may need a password to open)"
    try:
        r = PdfReader(io.BytesIO(data))
        # an owner-password-only PDF (print/copy restrictions) opens with an empty password: that one is readable
        return "" if not r.is_encrypted or r.decrypt("") else "password-protected PDF"
    except Exception:
        return "password-protected or damaged PDF"


def office_problem(data):
    if data[:8] == OLE:
        return "password-protected Office file"
    return "" if zipfile.is_zipfile(io.BytesIO(data)) else "damaged Office file (not a valid .docx/.xlsx)"


# Put images into a PDF when that is the usable review format.
def images_to_pdf(data):
    """Wrap an image (every frame of a multi-page TIFF/GIF) in a PDF, one page per frame, no page bigger than A4:
    a side over MAX_SIDE px is scaled down (proportions kept, LANCZOS), each page RGB or L stored as JPEG quality 85,
    resolution = max(longest side px / 11.69, 150) - the longest side of all pages, so every page fits."""
    from PIL import Image, ImageSequence
    img = Image.open(io.BytesIO(data))
    pages = []
    for frame in ImageSequence.Iterator(img):
        if frame.mode in ("P", "PA", "LA", "RGBA"):  # flatten transparency onto white
            f = frame.convert("RGBA")
            bg = Image.new("RGB", f.size, "white"); bg.paste(f, mask=f.split()[3]); f = bg
        else:
            f = frame.convert("L" if frame.mode in ("1", "L") else "RGB")   # a copy: the frames share one image
        if max(f.size) > MAX_SIDE:
            scale = MAX_SIDE / max(f.size)
            f = f.resize((max(1, round(f.width * scale)), max(1, round(f.height * scale))), Image.Resampling.LANCZOS)
        pages.append(f)
    longest = max(max(p.size) for p in pages)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], quality=85,
                  resolution=max(longest / A4_LONG_INCHES, 150.0))
    return out.getvalue()


def oversized_pages(pdf):
    """How many pages have a MediaBox longest side over A4 (842 pt); 0 when pypdf is not installed."""
    try:
        from pypdf import PdfReader
    except ImportError:
        return 0
    return sum(max(float(p.mediabox.width), float(p.mediabox.height)) > A4_LONG_PT
               for p in PdfReader(io.BytesIO(pdf)).pages)


# Break a long PDF into smaller parts when the review needs them.
def split_long_pdf(e):
    """A PDF entry over PAGES_PER_PART pages -> one entry per part of up to that many pages, same documentId,
    instructionId, uploadedAt and mapOriginLabel, fileName '<name> (pages 11-20 of 34)' (the workflow's page markers
    restart at 1 in each part: the name carries the real range).  pypdf missing or unable to read it -> sent whole."""
    if e["fileType"] != PDF or not e["contentBase64"]:
        return [e]
    try:
        from pypdf import PdfReader, PdfWriter
        reader = PdfReader(io.BytesIO(base64.b64decode(e["contentBase64"])))
        total = len(reader.pages)
        if total <= PAGES_PER_PART:
            return [e]
        parts = []
        for start in range(0, total, PAGES_PER_PART):
            end = min(start + PAGES_PER_PART, total)
            writer, buf = PdfWriter(), io.BytesIO()
            for n in range(start, end):
                writer.add_page(reader.pages[n])
            writer.write(buf)
            parts.append({**e, "fileName": f"{e['fileName']} (pages {start + 1}-{end} of {total})",
                          "contentBase64": base64.b64encode(buf.getvalue()).decode("ascii")})
        return parts
    except Exception:  # noqa: BLE001 - encrypted, damaged, pypdf missing: the whole file goes
        return [e]


# Use the installed office conversion tool when the file needs a different format.
def libreoffice_convert(data, ext, target):
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None
    with tempfile.TemporaryDirectory(dir=TEMP_DIR) as d:
        src = os.path.join(d, "in" + ext)
        open(src, "wb").write(data)
        # its own profile inside the temp folder: LibreOffice otherwise writes one under the user's profile
        profile = "-env:UserInstallation=" + Path(d, "lo-profile").as_uri()
        subprocess.run([exe, profile, "--headless", "--convert-to", target, "--outdir", d, src],
                       capture_output=True, timeout=180)
        out = os.path.join(d, "in." + target)
        return open(out, "rb").read() if os.path.exists(out) else None


# Keep the message and its attachments as separate items for review.
def _email_entries(msg_text, attachments, base):
    """msg_text: str; attachments: list of (name, bytes)."""
    doc_id, ins, name, up, origin = base
    out = [_entry(doc_id, ins, name + ".txt", "text/plain", up, origin, msg_text.encode("utf-8"),
                  "e-mail converted to text; attachments listed as separate documents")]
    for i, (aname, adata) in enumerate(attachments, 1):
        out += prepare_bytes(adata or b"", aname or f"attachment{i}", f"{doc_id}-ATT{i}", ins, up, origin)
    return out


# Choose how to handle the contents of a file based on its type and condition.
def prepare_bytes(data, file_name, document_id, instruction_id, uploaded_at, map_origin_label):
    ext = os.path.splitext(file_name)[1].lower()
    base = (document_id, instruction_id, file_name, uploaded_at, map_origin_label)

    def as_is(file_type, note="", issue=""):
        return [_entry(*base[:3], file_type, *base[3:], data, note, issue)]
    if not data:
        return as_is(ROUTED_TYPES.get(ext) or IMAGE_TYPES.get(ext) or _own_type(file_name), issue="empty file (0 bytes)")
    try:
        if ext == ".pdf":
            return as_is(PDF, issue=pdf_problem(data))
        if ext in (".docx", ".xlsx"):
            return as_is(ROUTED_TYPES[ext], issue=office_problem(data))
        if ext in ROUTED_TYPES:
            return as_is(ROUTED_TYPES[ext])
        if ext in IMAGE_TYPES:
            try:
                pdf = images_to_pdf(data)
                big = oversized_pages(pdf)
                return [_entry(*base[:3], PDF, *base[3:], pdf, "image wrapped in PDF for the vision route",
                               f"{big} page(s) bigger than A4 after wrapping" if big else "")]
            except ImportError:  # no Pillow: the merged workflow has no image route
                return as_is(IMAGE_TYPES[ext], issue="image could not be wrapped in a PDF (Pillow not installed): "
                                                     "Mission Control will mark it CONVERSION FAILED")
            except Exception:    # damaged, or too large to open safely (Pillow's decompression-bomb guard)
                return as_is(IMAGE_TYPES[ext], issue="damaged or unreadable image")
        if ext in LIBREOFFICE_TARGET:
            tgt = LIBREOFFICE_TARGET[ext]
            conv = libreoffice_convert(data, ext, tgt)
            if conv:
                return [_entry(*base[:3], ROUTED_TYPES["." + tgt], *base[3:], conv, f"converted {ext} to {tgt}")]
            if data[:8] == OLE and ext in (".doc", ".xls", ".ppt"):
                pass  # an ordinary old Office file: falls through to 'unsupported' (LibreOffice not available)
        if ext == ".eml":
            m = BytesParser(policy=policy.default).parsebytes(data)
            body = m.get_body(preferencelist=("plain", "html"))
            text = (f"From: {m['from']}\nTo: {m['to']}\nCc: {m['cc'] or ''}\nDate: {m['date']}\n"
                    f"Subject: {m['subject']}\n\n{body.get_content() if body else ''}")
            atts = [(p.get_filename(), p.get_payload(decode=True)) for p in m.iter_attachments()]
            return _email_entries(text, atts, base)
        if ext == ".msg":
            try:
                import extract_msg
            except ImportError:
                extract_msg = None
            if extract_msg:
                with tempfile.NamedTemporaryFile(suffix=".msg", delete=False, dir=TEMP_DIR) as t:
                    t.write(data)
                try:
                    m = extract_msg.Message(t.name)
                    text = f"From: {m.sender}\nTo: {m.to}\nCc: {m.cc or ''}\nDate: {m.date}\nSubject: {m.subject}\n\n{m.body or ''}"
                    atts = [(a.longFilename or a.shortFilename, a.data) for a in m.attachments if isinstance(a.data, bytes)]
                    m.close()
                finally:
                    os.unlink(t.name)
                return _email_entries(text, atts, base)
    except Exception as exc:  # any preparation error: send the original so the workflow flags it
        return as_is(_own_type(file_name), f"preparation failed ({type(exc).__name__})",
                     "could not be prepared - sent as it is")
    # unsupported type, or LibreOffice / extract_msg not available
    return as_is(_own_type(file_name), issue=f"unsupported file type ({ext or 'no extension'}): Mission Control "
                                             "will mark it CONVERSION FAILED")


# Read an individual file from the case folder and prepare it for the bundle.
def prepare_file(path, document_id, instruction_id, uploaded_at, map_origin_label):
    """Returns a LIST of entries (an e-mail can produce several, a long PDF one per part).  A file that cannot be read
    gives one entry with no content and a fileIssue (the bundle still goes)."""
    try:
        data = open(path, "rb").read()
    except OSError as exc:
        return [_entry(document_id, instruction_id, os.path.basename(path), _own_type(path), uploaded_at,
                       map_origin_label, b"", issue=f"file could not be read ({type(exc).__name__})")]
    entries = prepare_bytes(data, os.path.basename(path), document_id, instruction_id, uploaded_at, map_origin_label)
    return [part for e in entries for part in split_long_pdf(e)]


# Prepare several documents together and collect their results.
def prepare_many(jobs, workers=WORKERS):
    """Bulk: jobs = [(path, document_id, instruction_id, uploaded_at, map_origin_label), ...] -> one list of entries
    per job, in the same order.  Parallel workers; one broken file never stops the others."""
    with concurrent.futures.ThreadPoolExecutor(max(1, workers)) as pool:
        return list(pool.map(lambda j: prepare_file(*j), jobs))


if __name__ == "__main__":
    jobs = [(p, f"DOC-{n}", "TEST-INS-1", "2026-11-02T09:00:00Z", "unknown") for n, p in enumerate(sys.argv[1:], 1)]
    for entries in prepare_many(jobs):
        for e in entries:
            print(json.dumps({k: (v[:40] + "...") if k == "contentBase64" else v for k, v in e.items()}))
