"""A small stdlib .xlsx writer (an .xlsx is a zip of XML files, nothing to install): `Sheet` + `workbook_bytes`.
Used by the already-done log (shared/done_log.py) for 'Already sent log.xlsx'."""
from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape

WRAP = ' wrapText="1"'
SELECTED = ' tabSelected="1"'          # the tab Excel opens on
BAD_XML = re.compile("[" + re.escape("".join(map(chr, [*range(0, 9), 11, 12, *range(14, 32), 0xFFFE, 0xFFFF]))) + "]")
MAX_CELL = 32767                                      # Excel's limit per cell


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = BAD_XML.sub("", str(value))
    return text if len(text) <= MAX_CELL else text[:MAX_CELL - 40] + " ... (cut: see the Issues tab)"


# ---------------------------------------------------------------------------------------------- the sheets

# Describe the rows, headings and layout for one sheet of a workbook.
class Sheet:
    """Rows of (text, style key) cells; style key = (bold, fill, wrap, thick top border, link)."""

    def __init__(self, name: str, widths: list, frozen: bool = True, filter_: bool = True, lists=None):
        self.name, self.widths, self.frozen, self.filter = name, widths, frozen, filter_
        self.rows, self.links, self.lists = [], [], lists or {}     # lists: column number -> "A,B,C"

    def add(self, values, fill="", wrap=False, bold=False, thick=False, fills=None) -> int:
        fills = fills or {}
        self.rows.append([(_text(v), (bold, fills.get(i, fill), wrap, thick, False)) for i, v in enumerate(values)])
        return len(self.rows)

    def link(self, row: int, col: int, sheet: str, target_row: int):
        text, (bold, fill, wrap, thick, _) = self.rows[row - 1][col - 1]
        self.rows[row - 1][col - 1] = (text, (bold, fill, wrap, thick, True))
        self.links.append((f"{column_letter(col)}{row}", f"'{sheet}'!A{target_row}"))


# "Discrepancy type" sits with the timing facts, away from "Copilot result": beside the result it read as the reason
# for an Incorrect (user, 2026-11-03).  An aged case is Incorrect only because a comparison did not match.


# ---------------------------------------------------------------------------------------------- the .xlsx file

def column_letter(n: int) -> str:
    """1 -> A, 27 -> AA."""
    out = ""
    while n:
        n, rest = divmod(n - 1, 26)
        out = chr(65 + rest) + out
    return out


# Collect the appearance settings Excel uses when it displays the workbook.
class Styles:
    """cellXfs made on demand: one per (bold, fill, wrap, thick top border, link) combination."""

    def __init__(self):
        self.fills = ["", "gray125"]                # Excel's two required fills
        self.keys = [None]                          # xf 0 = default

    def index(self, key) -> int:
        if key not in self.keys:
            self.keys.append(key)
            if key[1] and key[1] not in self.fills:
                self.fills.append(key[1])
        return self.keys.index(key)

    def xml(self) -> str:
        fills = "".join('<fill><patternFill patternType="none"/></fill>' if f == "" else
                        '<fill><patternFill patternType="gray125"/></fill>' if f == "gray125" else
                        f'<fill><patternFill patternType="solid"><fgColor rgb="FF{f}"/><bgColor indexed="64"/></patternFill></fill>'
                        for f in self.fills)
        thin = '<{0} style="thin"><color rgb="FFBFBFBF"/></{0}>'
        sides = thin.format("left") + thin.format("right")
        borders = ('<border><left/><right/><top/><bottom/><diagonal/></border>'
                   f'<border>{sides}{thin.format("top")}{thin.format("bottom")}<diagonal/></border>'
                   f'<border>{sides}<top style="medium"><color rgb="FF404040"/></top>{thin.format("bottom")}<diagonal/></border>')
        xfs = ['<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>']
        for bold, fill, wrap, thick, link in self.keys[1:]:
            xfs.append(f'<xf numFmtId="0" fontId="{2 if link else 1 if bold else 0}" '
                       f'fillId="{self.fills.index(fill) if fill else 0}" borderId="{2 if thick else 1}" xfId="0" '
                       'applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1">'
                       f'<alignment vertical="top"{WRAP if wrap else ""}/></xf>')
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                '<fonts count="3"><font><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
                '<font><b/><sz val="11"/><name val="Calibri"/><family val="2"/></font>'
                '<font><u/><sz val="11"/><color rgb="FF0563C1"/><name val="Calibri"/><family val="2"/></font></fonts>'
                f'<fills count="{len(self.fills)}">{fills}</fills><borders count="3">{borders}</borders>'
                '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
                f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
                '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def _cell(ref: str, text: str, style: int) -> str:
    if not text:
        return f'<c r="{ref}" s="{style}"/>'
    if re.fullmatch(r"-?[0-9]{1,9}", text):          # counts stay numbers (sortable)
        return f'<c r="{ref}" s="{style}"><v>{text}</v></c>'
    return f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'


def _last(sh: Sheet) -> str:
    return f"{column_letter(max([len(r) for r in sh.rows] + [len(sh.widths), 1]))}{max(len(sh.rows), 1)}"


# Turn one sheet into the form that Excel can open.
def sheet_xml(sh: Sheet, styles: Styles) -> str:
    xml = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
           'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
           f'<dimension ref="A1:{_last(sh)}"/><sheetViews><sheetView{SELECTED if sh.name == "Cases" else ""} '
           'workbookViewId="0">']
    if sh.frozen:                                     # the header row stays in view
        xml.append('<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft"/>')
    xml.append('</sheetView></sheetViews><sheetFormatPr defaultRowHeight="15"/><cols>')
    xml += [f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>' for i, w in enumerate(sh.widths, 1)]
    xml.append("</cols><sheetData>")
    for n, row in enumerate(sh.rows, 1):
        xml.append(f'<row r="{n}">')
        xml += [_cell(f"{column_letter(i)}{n}", text, styles.index(key)) for i, (text, key) in enumerate(row, 1)]
        xml.append("</row>")
    xml.append("</sheetData>")
    if sh.filter and len(sh.rows) > 1:
        xml.append(f'<autoFilter ref="A1:{_last(sh)}"/>')
    if sh.lists:
        xml.append(f'<dataValidations count="{len(sh.lists)}">')
        for col, options in sh.lists.items():
            c = column_letter(col)
            xml.append(f'<dataValidation type="list" allowBlank="1" showErrorMessage="1" sqref="{c}2:{c}5000">'
                       f'<formula1>"{options}"</formula1></dataValidation>')
        xml.append("</dataValidations>")
    if sh.links:
        xml.append("<hyperlinks>" + "".join(f'<hyperlink ref="{ref}" location="{escape(loc)}"/>' for ref, loc in sh.links)
                   + "</hyperlinks>")
    xml.append('<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/></worksheet>')
    return "".join(xml)


# Pack the sheets and their settings into a finished Excel file.
def workbook_bytes(sheets: list, active: int = 0) -> bytes:
    """Any list of Sheet objects as an .xlsx file; it opens on sheet number `active` (0 = the first)."""
    styles = Styles()
    bodies = [sheet_xml(sh, styles) for sh in sheets]         # first: registers every style the sheets use
    n = len(sheets)
    names = "".join(f'<sheet name="{escape(sh.name)}" sheetId="{i}" r:id="rId{i}"/>' for i, sh in enumerate(sheets, 1))
    book = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<bookViews><workbookView activeTab="{active}"/></bookViews><sheets>{names}</sheets></workbook>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                      f'worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, n + 1))
            + f'<Relationship Id="rId{n + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
              'styles" Target="styles.xml"/></Relationships>')
    types_ = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="xml" ContentType="application/xml"/>'
              '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
              + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-'
                        'officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, n + 1))
              + '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
              '</Types>')
    root = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types_)
        z.writestr("_rels/.rels", root)
        z.writestr("xl/workbook.xml", book)
        z.writestr("xl/_rels/workbook.xml.rels", rels)
        z.writestr("xl/styles.xml", styles.xml())
        for i, body in enumerate(bodies, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", body)
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- the file on disk


