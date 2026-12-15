"""Editable DrawingML charts with linked SpreadsheetML source data."""

from decimal import Decimal, InvalidOperation
from io import BytesIO

from deck_package import NS, Package, add, node, q

CHART_TYPE = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
WORKBOOK_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
SHEET_PREFIX = "application/vnd.openxmlformats-officedocument.spreadsheetml."
PALETTE = ["accent1", "accent2", "accent3", "accent4", "accent5", "accent6"]


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("Chart source values must be numeric")
    try:
        result = Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError(f"Chart value is not numeric: {value!r}") from error
    if not result.is_finite():
        raise ValueError(f"Chart value is not finite: {value!r}")
    if len(result.as_tuple().digits) > 15 and any(result.as_tuple().digits[15:]):
        raise ValueError(f"Excel would round source precision: {value!r}")
    if result and not -307 <= result.adjusted() <= 305:
        raise ValueError(f"Chart value is beyond workbook numeric bounds: {value!r}")
    return str(result)


def chart_data(visual):
    categories, series = visual.get("categories"), visual.get("series")
    if not isinstance(categories, list) or not 1 <= len(categories) <= 12 or any(
            not isinstance(label, str) or not label.strip() for label in categories):
        raise ValueError("Chart needs 1–12 labeled categories")
    if not isinstance(series, list) or not 1 <= len(series) <= 6:
        raise ValueError("Chart needs 1–6 labeled series")
    normalized = []
    for entry in series:
        values = entry.get("values") if isinstance(entry, dict) else None
        if not isinstance(values, list) or len(categories) != len(values) or not isinstance(
                entry.get("name"), str) or not entry["name"].strip():
            raise ValueError("Chart series name or category alignment is missing")
        normalized.append((entry["name"], [number(value) for value in values]))
    kind = visual.get("chart_type", "column")
    if kind not in {"column", "bar", "line"}:
        raise ValueError("Chart type must be column, bar or line")
    return categories, normalized, kind


def workbook(categories, series):
    package = Package()
    book_part, sheet_part = "xl/workbook.xml", "xl/worksheets/sheet1.xml"
    book = node("s:workbook")
    rid = package.connect(book_part, "worksheet", sheet_part)
    add(add(book, "s:sheets"), "s:sheet", {q("r:id"): rid}, name="Data", sheetId=1)
    package.put(book_part, book, SHEET_PREFIX + "sheet.main+xml")
    package.connect("", "officeDocument", book_part)
    sheet = node("s:worksheet")
    data = add(sheet, "s:sheetData")
    rows = [["Category", *(label for label, _ in series)]]
    rows.extend([label, *(values[index] for _, values in series)] for index, label in enumerate(categories))
    for row_index, row in enumerate(rows, 1):
        record = add(data, "s:row", r=row_index)
        for column, value in enumerate(row):
            coordinate = chr(ord("A") + column) + str(row_index)
            if row_index == 1 or column == 0:
                cell = add(record, "s:c", r=coordinate, t="inlineStr")
                add(add(cell, "s:is"), "s:t", {"{http://www.w3.org/XML/1998/namespace}space": "preserve"}).text = value
            else:
                add(add(record, "s:c", r=coordinate), "s:v").text = value
    package.put(sheet_part, sheet, SHEET_PREFIX + "worksheet+xml")
    return package.as_bytes()


def _ref(parent, name, formula, points, numeric=False):
    ref = add(add(parent, f"c:{name}"), "c:numRef" if numeric else "c:strRef")
    add(ref, "c:f").text = "Data!" + formula
    cache = add(ref, "c:numCache" if numeric else "c:strCache")
    if numeric:
        add(cache, "c:formatCode").text = "General"
    add(cache, "c:ptCount", val=len(points))
    for index, point in enumerate(points):
        add(add(cache, "c:pt", idx=index), "c:v").text = point


def _chart_axis(plot, category, axis_id, counterpart, position):
    axis = add(plot, "c:catAx" if category else "c:valAx")
    add(axis, "c:axId", val=axis_id)
    add(add(axis, "c:scaling"), "c:orientation", val="minMax")
    add(axis, "c:delete", val=0)
    add(axis, "c:axPos", val=position)
    if not category:
        add(axis, "c:majorGridlines")
        add(axis, "c:numFmt", formatCode="General", sourceLinked=1)
    add(axis, "c:majorTickMark", val="none")
    add(axis, "c:minorTickMark", val="none")
    add(axis, "c:tickLblPos", val="nextTo")
    add(axis, "c:crossAx", val=counterpart)
    add(axis, "c:crosses", val="autoZero")
    if category:
        add(axis, "c:auto", val=1)
        add(axis, "c:lblAlgn", val="ctr")
        add(axis, "c:lblOffset", val=100)
    else:
        add(axis, "c:crossBetween", val="between")


def chart_xml(categories, series, kind, language, rid):
    chart_space = node("c:chartSpace")
    add(chart_space, "c:date1904", val=0)
    add(chart_space, "c:lang", val=language)
    chart = add(chart_space, "c:chart")
    add(chart, "c:autoTitleDeleted", val=1)
    plot = add(chart, "c:plotArea")
    add(plot, "c:layout")
    line = kind == "line"
    graph = add(plot, "c:lineChart" if line else "c:barChart")
    if not line:
        add(graph, "c:barDir", val="bar" if kind == "bar" else "col")
    add(graph, "c:grouping", val="standard" if line else "clustered")
    add(graph, "c:varyColors", val=0)
    for index, (label, values) in enumerate(series):
        column = chr(ord("B") + index)
        entry = add(graph, "c:ser")
        add(entry, "c:idx", val=index)
        add(entry, "c:order", val=index)
        end = len(categories) + 1
        _ref(entry, "tx", f"${column}$1", [label])
        shape = add(entry, "c:spPr")
        ink = add(shape, "a:ln", w=31500) if line else shape
        add(add(ink, "a:solidFill"), "a:schemeClr", val=PALETTE[index])
        if line:
            add(add(entry, "c:marker"), "c:symbol", val="circle")
        _ref(entry, "cat", f"$A$2:$A${end}", categories)
        _ref(entry, "val", f"${column}$2:${column}${end}", values, numeric=True)
    if not line:
        add(graph, "c:gapWidth", val=90)
    add(graph, "c:axId", val=51201)
    add(graph, "c:axId", val=51202)
    _chart_axis(plot, True, 51201, 51202, "l" if kind == "bar" else "b")
    _chart_axis(plot, False, 51202, 51201, "b" if kind == "bar" else "l")
    if len(series) > 1:
        legend = add(chart, "c:legend")
        add(legend, "c:legendPos", val="b")
        add(legend, "c:layout")
        add(legend, "c:overlay", val=0)
    add(chart, "c:plotVisOnly", val=1)
    add(chart, "c:dispBlanksAs", val="gap")
    add(add(chart_space, "c:externalData", {q("r:id"): rid}), "c:autoUpdate", val=0)
    return chart_space


def add_chart(package, slide_part, visual, language):
    categories, series, kind = chart_data(visual)
    workbook_part = package.new_path("ppt/embeddings", "p04Workbook", "xlsx")
    chart_part = package.new_path("ppt/charts", "p04Chart")
    package.put(workbook_part, workbook(categories, series), WORKBOOK_TYPE)
    data_rid = package.connect(chart_part, "package", workbook_part)
    package.put(chart_part, chart_xml(categories, series, kind, language, data_rid), CHART_TYPE)
    rid = package.connect(slide_part, "chart", chart_part)
    return rid, {"asset_part": chart_part, "chart_part": chart_part, "workbook_part": workbook_part,
                 "chart_type": kind}


def _cached(graph, path):
    return [element.text or "" for element in graph.findall(path + "/c:pt/c:v", NS)]


def check_chart(package, chart_part, visual=None):
    chart = package.root(chart_part)
    workbook_part = package.link(chart_part, "package")
    data = chart.find("c:externalData", NS)
    relation = package.relationships(chart_part).get(data.get(q("r:id"))) if data is not None else None
    if relation is None or relation.part != workbook_part:
        return "chart does not bind its editable data workbook"
    workbook_package = Package.read(BytesIO(package.parts[workbook_part]))
    book = workbook_package.link("", "officeDocument")
    sheet = workbook_package.link(book, "worksheet")
    sheets = workbook_package.root(book).findall("s:sheets/s:sheet", NS)
    if len(sheets) != 1 or sheets[0].get("name") != "Data":
        return "editable chart workbook has an invalid source sheet"
    rows = [
        [item.findtext("s:v", (item.findtext("s:is/s:t", "", NS)), NS) for item in row.findall("s:c", NS)]
        for row in workbook_package.root(sheet).findall("s:sheetData/s:row", NS)
    ]
    graph = chart.find("c:chart/c:plotArea", NS)
    entries = graph.findall("./*/c:ser", NS) if graph is not None else []
    if not entries or len(rows) < 2 or any(len(row) != len(entries) + 1 for row in rows):
        return "chart data workbook has no usable table"
    categories = [row[0] for row in rows[1:]]
    series = [(rows[0][index + 1], [row[index + 1] for row in rows[1:]]) for index in range(len(entries))]
    end = len(rows)
    for index, (entry, (name, values)) in enumerate(zip(entries, series)):
        column = chr(ord("B") + index)
        formulas = {"c:tx/c:strRef/c:f": f"Data!${column}$1", "c:cat/c:strRef/c:f": f"Data!$A$2:$A${end}",
                    "c:val/c:numRef/c:f": f"Data!${column}$2:${column}${end}"}
        if any(entry.findtext(path, "", NS) != formula for path, formula in formulas.items()):
            return "chart data references do not match the editable workbook"
        if (_cached(entry, "c:cat/c:strRef/c:strCache") != categories
                or _cached(entry, "c:tx/c:strRef/c:strCache") != [name]
                or _cached(entry, "c:val/c:numRef/c:numCache") != values):
            return "chart's plotted data and editable workbook disagree"
    if visual is not None:
        bar = graph.find("c:barChart/c:barDir", NS)
        kind = "line" if graph.find("c:lineChart", NS) is not None else "bar" if bar is not None and bar.get("val") == "bar" else "column"
        if (categories, series, kind) != chart_data(visual):
            return "chart's plotted data or type disagrees with the evidence plan"
    return None
