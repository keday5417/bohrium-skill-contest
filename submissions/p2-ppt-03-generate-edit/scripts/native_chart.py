"""Editable DrawingML charts with a linked miniature SpreadsheetML workbook."""

from decimal import Decimal, InvalidOperation
from io import BytesIO
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from opc import NS, add, node, q, xml


CHART_MIME = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
WORKBOOK_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SPREADSHEET_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml."
DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


class Unchartable(ValueError):
    """The supplied lexical precision cannot be represented in a native workbook."""


def validate_data(categories, series):
    if not isinstance(categories, list) or not categories or len(categories) > 1000:
        raise ValueError("Chart needs 1–1000 named categories")
    if not all(isinstance(cat, str) and cat.strip() for cat in categories):
        raise ValueError("Chart category names must be nonempty strings")
    if not isinstance(series, list) or not 1 <= len(series) <= 6:
        raise ValueError("Chart needs 1–6 named series")
    unplottable = None
    for item in series:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            raise ValueError("Chart series names must be nonempty strings")
        values = item.get("values")
        if not isinstance(values, list) or len(values) != len(categories):
            raise ValueError("A chart series must have one value per category")
        for value in values:
            if not isinstance(value, str):
                raise ValueError("Chart values must be supplied as exact strings")
            if len(value) > 128 or not DECIMAL.fullmatch(value):
                unplottable = "The exact source cells include values other than plain decimal strings."
                continue
            try:
                decimal = Decimal(value)
                digits = tuple(decimal.as_tuple().digits)
                while digits and digits[-1] == 0:
                    digits = digits[:-1]
                if len(digits) > 15 or (decimal and not -307 <= decimal.adjusted() <= 307):
                    unplottable = "The supplied decimal exceeds native worksheet precision or range."
            except InvalidOperation:
                unplottable = "The supplied decimal exceeds native worksheet precision or range."
    if unplottable:
        raise Unchartable(unplottable)


def _ref(parent, kind, formula, values):
    reference = add(parent, f"c:{kind}Ref")
    add(reference, "c:f").text = formula
    cache = add(reference, f"c:{kind}Cache")
    if kind == "num":
        add(cache, "c:formatCode").text = "General"
    add(cache, "c:ptCount", val=len(values))
    for index, value in enumerate(values):
        add(add(cache, "c:pt", idx=index), "c:v").text = value


def _axis_title(axis, title, language):
    if title:
        richer = add(add(add(axis, "c:title"), "c:tx"), "c:rich")
        add(richer, "a:bodyPr")
        add(richer, "a:lstStyle")
        run = add(add(richer, "a:p"), "a:r")
        add(run, "a:rPr", lang=language)
        add(run, "a:t").text = title


def _axis(plot, category, ident, cross, position, title="", language="en-US"):
    axis = add(plot, "c:catAx" if category else "c:valAx")
    add(axis, "c:axId", val=ident)
    add(add(axis, "c:scaling"), "c:orientation", val="minMax")
    add(axis, "c:delete", val=0)
    add(axis, "c:axPos", val=position)
    if not category:
        add(axis, "c:majorGridlines")
    _axis_title(axis, title, language)
    if not category:
        add(axis, "c:numFmt", formatCode="General", sourceLinked=0)
    add(axis, "c:majorTickMark", val="none")
    add(axis, "c:minorTickMark", val="none")
    add(axis, "c:tickLblPos", val="nextTo")
    add(axis, "c:crossAx", val=cross)
    add(axis, "c:crosses", val="autoZero")
    if category:
        add(axis, "c:auto", val=1)
        add(axis, "c:lblAlgn", val="ctr")
        add(axis, "c:lblOffset", val=100)
    else:
        add(axis, "c:crossBetween", val="between")


def _paint(parent, color):
    add(add(parent, "a:solidFill"), "a:schemeClr", val=color)


def chart_xml(categories, series, chart_type, unit, language, workbook_relation):
    root = node("c:chartSpace")
    add(root, "c:lang", val=language)
    chart = add(root, "c:chart")
    add(chart, "c:autoTitleDeleted", val=1)
    plot = add(chart, "c:plotArea")
    add(plot, "c:layout")
    line = chart_type == "line"
    layer = add(plot, "c:lineChart" if line else "c:barChart")
    if not line:
        add(layer, "c:barDir", val="bar" if chart_type == "bar" else "col")
    add(layer, "c:grouping", val="standard" if line else "clustered")
    add(layer, "c:varyColors", val=0)
    end = len(categories) + 1
    for index, item in enumerate(series):
        column = chr(ord("B") + index)
        entry = add(layer, "c:ser")
        add(entry, "c:idx", val=index)
        add(entry, "c:order", val=index)
        _ref(add(entry, "c:tx"), "str", f"Data!${column}$1", [item["name"]])
        props = add(entry, "c:spPr")
        _paint(add(props, "a:ln", w=28575) if line else props, f"accent{index + 1}")
        if line:
            marker = add(entry, "c:marker")
            add(marker, "c:symbol", val="circle")
            add(marker, "c:size", val=5)
        _ref(add(entry, "c:cat"), "str", f"Data!$A$2:$A${end}", categories)
        _ref(add(entry, "c:val"), "num", f"Data!${column}$2:${column}${end}", item["values"])
    # Only show native data labels where one common format retains every source digit.
    values = series[0]["values"]
    places = {len(v.partition(".")[2]) for v in values}
    if (len(series) == 1 and len(values) <= 8 and len(places) == 1
            and all(len(v) <= 10 and re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", v) for v in values)):
        decimals = places.pop()
        labels = add(layer, "c:dLbls")
        add(labels, "c:numFmt", formatCode="0" + ("." + "0"*decimals if decimals else ""), sourceLinked=0)
        add(labels, "c:showVal", val=1)
    if line:
        add(layer, "c:marker", val=1)
        add(layer, "c:smooth", val=0)
    else:
        add(layer, "c:gapWidth", val=85)
    for axis in (100001, 100002):
        add(layer, "c:axId", val=axis)
    horizontal = chart_type == "bar"
    _axis(plot, True, 100001, 100002, "l" if horizontal else "b")
    _axis(plot, False, 100002, 100001, "b" if horizontal else "l", unit, language)
    if len(series) > 1:
        add(add(chart, "c:legend"), "c:legendPos", val="b")
    add(chart, "c:plotVisOnly", val=1)
    add(chart, "c:dispBlanksAs", val="gap")
    external = add(root, "c:externalData", {q("r:id"): workbook_relation})
    add(external, "c:autoUpdate", val=0)
    return root


def _sheet(rows, *, numeric):
    root = node("s:worksheet")
    data = add(root, "s:sheetData")
    for row_number, row in enumerate(rows, 1):
        target = add(data, "s:row", r=row_number)
        for column, value in enumerate(row):
            address = f"{chr(ord('A') + column)}{row_number}"
            cell = add(target, "s:c", r=address)
            if numeric and row_number > 1 and column > 0:
                add(cell, "s:v").text = value
            else:
                cell.set("t", "inlineStr")
                add(add(cell, "s:is"), "s:t", {XML_SPACE: "preserve"}).text = value
    return root


def workbook(categories, series):
    """The second worksheet retains exact strings for every supplied number."""
    content = node("ct:Types")
    add(content, "ct:Default", Extension="rels", ContentType="application/vnd.openxmlformats-package.relationships+xml")
    add(content, "ct:Override", PartName="/xl/workbook.xml", ContentType=SPREADSHEET_MIME + "sheet.main+xml")
    for index in (1, 2):
        add(content, "ct:Override", PartName=f"/xl/worksheets/sheet{index}.xml",
            ContentType=SPREADSHEET_MIME + "worksheet+xml")
    root_relationships = node("rel:Relationships")
    add(root_relationships, "rel:Relationship", Id="rId1", Type=NS["r"] + "/officeDocument",
        Target="xl/workbook.xml")
    sheet_relationships = node("rel:Relationships")
    book = node("s:workbook")
    sheets = add(book, "s:sheets")
    rows = [["Category", *(item["name"] for item in series)]]
    rows.extend([name, *(item["values"][index] for item in series)] for index, name in enumerate(categories))
    for index, sheet in enumerate(("Data", "Exact source values"), 1):
        rid = f"rId{index}"
        add(sheets, "s:sheet", {q("r:id"): rid}, name=sheet, sheetId=index)
        add(sheet_relationships, "rel:Relationship", Id=rid, Type=NS["r"] + "/worksheet",
            Target=f"worksheets/sheet{index}.xml")
    entries = {
        "[Content_Types].xml": content,
        "_rels/.rels": root_relationships,
        "xl/workbook.xml": book,
        "xl/_rels/workbook.xml.rels": sheet_relationships,
        "xl/worksheets/sheet1.xml": _sheet(rows, numeric=True),
        "xl/worksheets/sheet2.xml": _sheet(rows, numeric=False),
    }
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for path, root in entries.items():
            entry = ZipInfo(path)
            entry.compress_type = ZIP_DEFLATED
            archive.writestr(entry, xml(root))
    return buffer.getvalue()
