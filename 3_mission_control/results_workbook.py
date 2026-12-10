"""CASES_ROOT\\Mission Control results <run>.xlsx - the reviews Mission Control sent back for one run (user, 2026-11-30).

Stdlib only (an .xlsx is a zip of XML files).  Aptos 11, two real Excel tables, no legends: the UK reviewers know the
colours.  Rewritten from RUNTIME_ROOT\\mission-control\\<run>\\results\\*.json every time; a copy open in Excel ->
a time-stamped copy beside it.  Holds customer data: it stays on the approved storage, never committed or uploaded.

  Review    one row per instruction: Status (Pass green / Review amber / Fail red / MC failed red / Not finished
            amber / Still running grey), case, client, work type, accounts, dates, SLA, processor, authoriser, comment, findings, challenger note,
            file check (a warning is amber: someone must read that file by hand), bundle
  Findings  one row per finding: case, status, finding, expected value, register value, client, account, work type.
            Table style Dark 9, no banded rows: instead each instruction's rows share one fill, alternating
            grey (#F2F2F2, 'White, Background 1, Darker 5%') / pale blue (#E9F2FB) per instruction (user, 2026-12-04);
            the Status column keeps its own colours.
"""
from __future__ import annotations

import datetime
import io
import os
import re
import uuid
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

FONT = '<sz val="11"/>{color}<name val="Aptos"/><family val="2"/>'
# (font colour, bold, fill) per look; xf index = position + 1 (0 is Excel's default)
LOOKS = ["text", "wrap", "date", "head", "Pass", "Review", "Fail", "MC failed", "Still running", "Not finished", "late", "warning",
         "text1", "wrap1", "text2", "wrap2"]
BANDS = {"1": "F2F2F2", "2": "E9F2FB"}                # Findings: one fill per instruction, alternating
STATUS = {"Pass": ("006100", "C6EFCE"), "Review": ("9C5700", "FFEB9C"), "Fail": ("9C0006", "FFC7CE"),
          "MC failed": ("9C0006", "FFC7CE"), "Still running": ("595959", "EDEDED"),
          "Not finished": ("9C5700", "FFEB9C")}
RANK = {"Fail": 0, "MC failed": 1, "Review": 2, "Not finished": 2, "Still running": 3, "Pass": 4}
BAD_XML =re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")
EPOCH = datetime.datetime(1899, 12, 30)


# Give each run's results file a predictable name for the app and the operator.
def name_for(run: str) -> str:
    return f"Mission Control results {run}.xlsx"


def col(n: int) -> str:
    out = ""
    while n:
        n, rest = divmod(n - 1, 26)
        out = chr(65 + rest) + out
    return out


def when(value):
    """An ISO date/time from Mission Control -> an Excel date number (UK-shown by its format); else the text."""
    text = str(value or "").strip()
    try:
        moment = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    return (moment.replace(tzinfo=None) - EPOCH).total_seconds() / 86400


# Describe the colours and formatting that make the review results readable in Excel.
def styles_xml() -> str:
    fonts = [FONT.format(color=""), "<b/>" + FONT.format(color="")]
    fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>']
    xfs = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>']
    top = '<alignment vertical="top"/>'
    for look in LOOKS:
        font, fill, fmt, align = 0, 0, 0, top
        if look[-1:] in BANDS:
            fills.append(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{BANDS[look[-1]]}"/>'
                         '<bgColor indexed="64"/></patternFill></fill>')
            fill = len(fills) - 1
            if look.startswith("wrap"):
                align = '<alignment vertical="top" wrapText="1"/>'
        elif look == "wrap":
            align = '<alignment vertical="top" wrapText="1"/>'
        elif look == "date":
            fmt = 164
        elif look == "head":
            font = 1
        elif look in STATUS or look in ("late", "warning"):
            colour, back = STATUS.get(look) or (("9C0006", "") if look == "late" else ("9C5700", "FFEB9C"))
            fonts.append(("<b/>" if look in STATUS else "") + FONT.format(color=f'<color rgb="FF{colour}"/>'))
            font = len(fonts) - 1
            if back:
                fills.append(f'<fill><patternFill patternType="solid"><fgColor rgb="FF{back}"/>'
                             '<bgColor indexed="64"/></patternFill></fill>')
                fill = len(fills) - 1
            if look == "warning":
                align = '<alignment vertical="top" wrapText="1"/>'
        xfs.append(f'<xf numFmtId="{fmt}" fontId="{font}" fillId="{fill}" borderId="0" xfId="0" applyNumberFormat="1" '
                   f'applyFont="1" applyFill="1" applyAlignment="1">{align}</xf>')
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<numFmts count="1"><numFmt numFmtId="164" formatCode="dd/mm/yyyy hh:mm"/></numFmts>'
            f'<fonts count="{len(fonts)}">' + "".join(f"<font>{f}</font>" for f in fonts) + "</fonts>"
            f'<fills count="{len(fills)}">{"".join(fills)}</fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
            '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


# Collect the sheets and supporting parts that make up the finished workbook.
class Book:
    """Sheets of (value, look) rows, each sheet one Excel table named like the sheet."""

    def __init__(self):
        self.sheets, self.strings, self.index = [], [], {}

    def sheet(self, name: str, heads: list, widths: list, rows: list, style: str = "TableStyleMedium2",
              stripes: bool = True):
        self.sheets.append((name, heads, widths, rows, style, stripes))

    def _s(self, text: str) -> int:
        if text not in self.index:
            self.index[text] = len(self.strings)
            self.strings.append(text)
        return self.index[text]

    def _cell(self, ref: str, value, look: str) -> str:
        style = LOOKS.index(look) + 1
        if value is None or value == "":
            return f'<c r="{ref}" s="{style}"/>'
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f'<c r="{ref}" s="{style}"><v>{value}</v></c>'
        return f'<c r="{ref}" s="{style}" t="s"><v>{self._s(BAD_XML.sub("", str(value))[:32767])}</v></c>'

    def _sheet(self, n: int, heads: list, widths: list, rows: list) -> tuple:
        rows = rows or [[("", "text")] * len(heads)]         # a table needs one row under its header
        last = f"{col(len(heads))}{len(rows) + 1}"
        selected = ' tabSelected="1"' if n == 1 else ""
        xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
               'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
               f'<dimension ref="A1:{last}"/><sheetViews><sheetView{selected} '
               'showGridLines="0" zoomScale="100" workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
               'activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft" activeCell="A2" sqref="A2"/>'
               '</sheetView></sheetViews><sheetFormatPr defaultRowHeight="15"/><cols>']
        xml += [f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths, 1)]
        xml.append('</cols><sheetData><row r="1" ht="20" customHeight="1">')
        xml += [self._cell(f"{col(i)}1", h, "head") for i, h in enumerate(heads, 1)]
        xml.append("</row>")
        for r, row in enumerate(rows, 2):
            xml.append(f'<row r="{r}">' + "".join(self._cell(f"{col(i)}{r}", v, look)
                                                  for i, (v, look) in enumerate(row, 1)) + "</row>")
        xml.append('</sheetData><pageMargins left="0.5" right="0.5" top="0.6" bottom="0.6" header="0.3" footer="0.3"/>'
                   '<pageSetup orientation="landscape" fitToHeight="0"/>'
                   '<tableParts count="1"><tablePart r:id="rId1"/></tableParts></worksheet>')
        return "".join(xml), last

    def bytes(self) -> bytes:
        bodies, tables = [], []
        for n, (name, heads, widths, rows, style, stripes) in enumerate(self.sheets, 1):
            body, last = self._sheet(n, heads, widths, rows)
            bodies.append(body)
            tables.append('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                          f'<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="{n}" '
                          f'name="{name}" displayName="{name}" ref="A1:{last}" totalsRowShown="0">'
                          f'<autoFilter ref="A1:{last}"/><tableColumns count="{len(heads)}">'
                          + "".join(f'<tableColumn id="{i}" name="{escape(h)}"/>' for i, h in enumerate(heads, 1))
                          + f'</tableColumns><tableStyleInfo name="{style}" showFirstColumn="0" '
                          f'showLastColumn="0" showRowStripes="{int(stripes)}" showColumnStripes="0"/></table>')
        k = len(self.sheets)
        ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
        pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
        ct = "application/vnd.openxmlformats-officedocument.spreadsheetml"
        head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        book = (head + '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                f'xmlns:r="{ns}"><bookViews><workbookView activeTab="0"/></bookViews><sheets>'
                + "".join(f'<sheet name="{escape(s[0])}" sheetId="{i}" r:id="rId{i}"/>'
                          for i, s in enumerate(self.sheets, 1)) + "</sheets></workbook>")
        rels = (head + f'<Relationships xmlns="{pkg}">'
                + "".join(f'<Relationship Id="rId{i}" Type="{ns}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                          for i in range(1, k + 1))
                + f'<Relationship Id="rId{k + 1}" Type="{ns}/styles" Target="styles.xml"/>'
                + f'<Relationship Id="rId{k + 2}" Type="{ns}/sharedStrings" Target="sharedStrings.xml"/>'
                + "</Relationships>")
        strings = (head + '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   f'count="{len(self.strings)}" uniqueCount="{len(self.strings)}">'
                   + "".join(f'<si><t xml:space="preserve">{escape(s)}</t></si>' for s in self.strings) + "</sst>")
        types_ = (head + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                  f'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                  '<Default Extension="xml" ContentType="application/xml"/>'
                  f'<Override PartName="/xl/workbook.xml" ContentType="{ct}.sheet.main+xml"/>'
                  f'<Override PartName="/xl/styles.xml" ContentType="{ct}.styles+xml"/>'
                  f'<Override PartName="/xl/sharedStrings.xml" ContentType="{ct}.sharedStrings+xml"/>'
                  + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{ct}.worksheet+xml"/>'
                            f'<Override PartName="/xl/tables/table{i}.xml" ContentType="{ct}.table+xml"/>'
                            for i in range(1, k + 1)) + "</Types>")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("[Content_Types].xml", types_)
            z.writestr("_rels/.rels", head + f'<Relationships xmlns="{pkg}"><Relationship Id="rId1" '
                       f'Type="{ns}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
            z.writestr("xl/workbook.xml", book)
            z.writestr("xl/_rels/workbook.xml.rels", rels)
            z.writestr("xl/styles.xml", styles_xml())
            for i, (body, table) in enumerate(zip(bodies, tables), 1):
                z.writestr(f"xl/worksheets/sheet{i}.xml", body)
                z.writestr(f"xl/worksheets/_rels/sheet{i}.xml.rels", head + f'<Relationships xmlns="{pkg}">'
                           f'<Relationship Id="rId1" Type="{ns}/table" Target="../tables/table{i}.xml"/></Relationships>')
                z.writestr(f"xl/tables/table{i}.xml", table)
            z.writestr("xl/sharedStrings.xml", strings)               # last: the cells above filled it
        return buf.getvalue()


REVIEW = [("Status", 14), ("Case", 38), ("Client", 14), ("Work type", 24), ("Accounts", 18), ("Received", 17),
          ("Completed", 17), ("Within SLA", 12), ("Processor", 18), ("Authoriser", 18), ("Comment", 60),
          ("Findings", 11), ("Challenger note", 50), ("File check", 30), ("Date checked", 17), ("Bundle", 40)]
FINDINGS = [("Case", 38), ("Status", 14), ("Finding", 34), ("Expected value", 40), ("Register value", 40),
            ("Client", 14), ("Account", 14), ("Work type", 24)]


def _text(value) -> str:
    if isinstance(value, list):
        return ", ".join(_text(v) for v in value)
    if isinstance(value, dict):
        return ", ".join(f"{k}: {_text(v)}" for k, v in value.items())
    return "" if value is None else str(value)


def _sla(value):
    if isinstance(value, bool):
        return ("Yes", "text") if value else ("No", "late")
    text = _text(value)
    return text, "late" if text.strip().lower() in ("no", "false") else "text"


# Organise the returned bundle and instruction results into workbook rows.
def build(entries: list) -> bytes:
    """entries: one per bundle {groupId, clientId, subWorktype, instructionIds, accounts ({instructionId: account
    number}), outcome (reviewed / failed / not finished / running), fileWarning, review, error}, in the order to show."""
    review, findings = [], []
    for e in entries:
        client, work, gid = e.get("clientId", ""), e.get("subWorktype", ""), e.get("groupId", "")
        if e.get("outcome") != "reviewed":
            status = {"running": "Still running", "not finished": "Not finished"}.get(e.get("outcome"), "MC failed")
            for iid in e.get("instructionIds") or [""]:
                review.append([(status, status), (iid, "text"), (client, "text"), (work, "text")]
                              + [("", "text")] * 6 + [(e.get("error", ""), "wrap")] + [("", "text")] * 4
                              + [(gid, "text")])
            continue
        warning = str(e.get("fileWarning") or "none")
        check = ("OK", "text") if warning.strip().lower() == "none" else (warning, "warning")
        for i in (e.get("review") or {}).get("instructions") or []:
            if not isinstance(i, dict):
                continue
            status = _text(i.get("status")).strip().title()
            look = status if status in STATUS else "text"
            found = [f for f in i.get("findings") or [] if isinstance(f, dict)]
            iid = _text(i.get("instructionId") or i.get("caseId"))
            account = (e.get("accounts") or {}).get(iid) or _text(i.get("accounts"))
            dated = [(when(i.get(k)), "date") if isinstance(when(i.get(k)), float) else (_text(i.get(k)), "text")
                     for k in ("receivedDate", "completedDate", "dateChecked")]
            review.append([(status, look), (_text(i.get("caseId")), "text"), (client, "text"),
                           (_text(i.get("workType")) or work, "text"), (_text(i.get("accounts")), "wrap"),
                           dated[0], dated[1], _sla(i.get("withinSla")), (_text(i.get("processor")), "text"),
                           (_text(i.get("authoriser")), "text"), (_text(i.get("comment")), "wrap"),
                           (len(found), "text"), (_text(i.get("challengerNote")), "wrap"), check, dated[2],
                           (gid, "text")])
            for f in found:
                findings.append([(_text(i.get("caseId")), "text"), (status, look), (_text(f.get("label")), "wrap"),
                                 (_text(f.get("expectedValue")), "wrap"), (_text(f.get("registerValue")), "wrap"),
                                 (client, "text"), (account, "text"), (_text(i.get("workType")) or work, "text"),
                                 iid])
    review.sort(key=lambda r: RANK.get(r[0][0], len(RANK)))         # what needs a person first; stable otherwise
    findings.sort(key=lambda r: RANK.get(r[1][0], len(RANK)))   # stable: an instruction's rows stay together
    book = Book()
    book.sheet("Review", [h for h, _ in REVIEW], [w for _, w in REVIEW], review)
    book.sheet("Findings", [h for h, _ in FINDINGS], [w for _, w in FINDINGS], banded(findings), "TableStyleDark9",
               stripes=False)
    return book.bytes()


def banded(rows: list) -> list:
    """Findings rows (each ending with its instruction ID) -> the same rows, every cell but Status filled with its
    instruction's band: 1st instruction grey, 2nd pale blue, 3rd grey ..."""
    out, band, last = [], "2", object()
    for *cells, iid in rows:
        if iid != last:
            band, last = "1" if band == "2" else "2", iid
        out.append([c if n == 1 else (c[0], (c[1] if c[1] in ("text", "wrap") else "text") + band)
                    for n, c in enumerate(cells)])
    return out


# Save the run's Excel workbook and use another filename if the original is open.
def save(folder, run: str, entries: list):
    """Writes the workbook -> its path, or None.  Open in Excel -> '<name> <time>.xlsx' beside it.  Never raises."""
    try:
        data = build(entries)
        path = Path(folder) / name_for(run)
        for target in (path, path.with_name(f"{path.stem} {datetime.datetime.now():%Y-%m-%d %H%M%S}.xlsx")):
            tmp = target.with_name(f".{target.name}.tmp-{uuid.uuid4().hex[:8]}")
            try:
                tmp.write_bytes(data)
                os.replace(tmp, target)
                return target
            except OSError:
                try:
                    tmp.unlink()
                except OSError:
                    pass
    except Exception:                                       # noqa: BLE001 - the raw results are safe on disk
        pass
    return None
