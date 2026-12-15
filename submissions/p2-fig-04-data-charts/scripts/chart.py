"""Deterministic editable chart SVG and datum-level provenance in physical points."""

from __future__ import annotations

from dataclasses import dataclass
import math
import re
import unicodedata
import xml.etree.ElementTree as ET


PRESETS = {
    "nature_single_col": {"width": 85 * 72 / 25.4, "height": 249, "font": 7, "stroke": .55},
    "double_col": {"width": 178 * 72 / 25.4, "height": 260, "font": 7.4, "stroke": .65},
    "presentation_slide": {"width": 720, "height": 309, "font": 12, "stroke": 1.05},
}

COLORS = ("#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#000000", "#F0E442")
DASHES = ("", "5 2.6", "1 2.4", "5 2 1 2", "3 3", "7 2 1 2", "9 3", "2 2 5 2")
SHAPES = ("circle", "square", "diamond", "triangle", "triangle-down", "hexagon", "pentagon", "octagon")
STATS = ("min", "q1", "median", "q3", "max")
KINDS = {"grouped_bar": "bar", "line": "line", "bar": "bar", "scatter": "scatter",
         "box": "boxplot", "boxplot": "boxplot", "heatmap": "heatmap"}
MISSING = {"", "na", "nan", "n/a", "null", "none"}
ERROR_TYPES = {"SD": "standard deviation", "SEM": "standard error of the mean",
               "95% CI": "95% confidence interval"}
INK = "#20252B"
GRID = "#D8DEE4"
FONT_STACK = "Arial, Helvetica, Noto Sans, Noto Sans CJK SC, sans-serif"


def fmt(value):
    return format(value, ".15g")


def _tick_format(ticks, size, width):
    """Keep distinct tick text legible with an explicit scale or offset if needed."""
    def labels_for(values):
        for precision in (6, 8, 10, 12, 15, 17):
            labels = [format(value, f".{precision}g") if value else "0" for value in values]
            if len(set(labels)) == len(values):
                return labels
        raise ValueError("axis ticks cannot be labeled distinctly")

    labels = labels_for(ticks)
    if max(_text_width(label, size) for label in labels) <= width:
        return labels, ""
    span = ticks[-1] - ticks[0]
    offset = ticks[0] if abs(ticks[0]) > 20 * span else 0
    exponent = math.floor(math.log10(span))
    factor = 10.0 ** exponent
    if factor and (abs(exponent) >= 2 or offset):
        labels = labels_for([(value - offset) / factor for value in ticks])
        scale_note = f"tick × 1e{exponent:+d}" if exponent else "tick"
        if offset:
            sign = "+" if offset > 0 else "−"
            scale_note += f" {sign} {format(abs(offset), '.17g')}"
        return labels, scale_note
    return labels, ""


def _node(parent, tag, **attrs):
    cleaned = {}
    for key, val in attrs.items():
        if val is None:
            continue
        attr = key.rstrip("_").replace("_", "-")
        cleaned[attr] = fmt(val) if isinstance(val, float) and attr != "data-tick-value" else str(val)
    return ET.SubElement(parent, tag, cleaned)


def _numeric(raw):
    if _missing(raw):
        return None
    try:
        parsed = float(raw)
        if math.isfinite(parsed):
            return parsed
    except (TypeError, ValueError):
        pass
    return None


def _missing(raw):
    return raw is None or str(raw).strip().casefold() in MISSING


def _ordered(values):
    # Insertion order defines categorical positions and preserves native table order.
    return list(dict.fromkeys(values))


def color_ramp(fraction):
    return "rgb(%s%%,%s%%,%s%%)" % (
        fmt(92 - 72 * fraction), fmt(97 - 59 * fraction), fmt(100 - 30 * fraction))


def _tint(color, amount):
    channels = (int(color[start:start + 2], 16) for start in (1, 3, 5))
    return "#" + "".join(f"{round(255 - (255-channel)*amount):02x}" for channel in channels)


def _text_width(text, size):
    width = 0.0
    for char in text:
        if unicodedata.combining(char):
            continue
        if unicodedata.east_asian_width(char) in {"W", "F"}:
            width += 1.06
        elif char in "MW@%&":
            width += .88
        elif char in "ijlI1.,:; !|'":
            width += .37
        else:
            width += .64
    return width * size


def _wrap(label, size, width, max_lines):
    """Fit native SVG text in its slot and retain the full value separately on truncation."""
    label = " ".join(str(label).split())
    if not label:
        return [], False
    words = label.split()
    lines = []
    current = ""
    for word in words:
        prefix = current + " " if current else ""
        if _text_width(prefix + word, size) <= width:
            current = prefix + word
            continue
        if current:
            lines.append(current)
            current = ""
        for char in word:
            if current and _text_width(current + char, size) > width:
                lines.append(current)
                current = ""
            current += char
    if current:
        lines.append(current)
    if len(lines) <= max_lines:
        return lines, False
    lines = lines[:max_lines]
    last = lines[-1]
    while last and _text_width(last + "…", size) > width:
        last = last[:-1]
    lines[-1] = last + "…"
    return lines, True


def _scale(values, include_zero=False, padding=0, requested=None):
    if requested is not None:
        if not isinstance(requested, list) or len(requested) != 2:
            raise ValueError("axis range requires two increasing numeric limits")
        lo, hi = map(float, requested)
        if (not all(math.isfinite(val) for val in (lo, hi, hi - lo)) or lo >= hi
                or any(value < lo or value > hi for value in values)
                or (include_zero and not lo <= 0 <= hi)):
            raise ValueError("requested axis range fails to contain all displayed values and its required baseline")
        return list(dict.fromkeys([lo + (hi - lo) * (step / 4) for step in range(4)] + [hi]))
    if not values:
        return [0.0, .25, .5, .75, 1.0]
    low, high = min(values), max(values)
    if include_zero:
        low, high = min(0.0, low), max(0.0, high)
    if low == high:
        span = max(abs(low) * .1, 1e-100) if low else 1.0
        low, high = low - span, high + span
    high += (high - low) * padding
    size = high - low
    # Very small/large inputs remain valid scalars, but a nonrepresentable span cannot be rendered accurately.
    if not math.isfinite(size) or size <= 0 or size / 4 == 0:
        raise ValueError("data range is outside the representable SVG linear-axis span")
    base = 10 ** math.floor(math.log10(size / 4))
    if base == 0:
        raise ValueError("data range is too small for stable SVG tick spacing")
    step = next((base * multiplier for multiplier in (1, 2, 2.5, 5, 10)
                 if base * multiplier >= size / 4), base * 10)
    left = math.floor(low / step + 1e-12)
    right = math.ceil(high / step - 1e-12)
    ticks = [index * step for index in range(left, right + 1)]
    if (len(ticks) < 2 or not all(math.isfinite(value) for value in ticks)
            or any(a >= b for a, b in zip(ticks, ticks[1:]))):
        # A narrow range centered on a large offset can lose the last tick to rounding.
        ticks = [low, low + size / 2, high]
    return list(dict.fromkeys(ticks))


@dataclass
class Datum:
    row_index: int
    row: dict
    series: str
    x: str | float
    y: str | float
    numbers: dict
    raw: dict
    unit: str
    n: int | None
    error: tuple | None


class Panel:
    def __init__(self, config, table, preset, font):
        self.config = config
        self.table = table
        self.kind = KINDS.get(config.get("type"))
        self.panel_id = config.get("panel_id")
        self.source_id = config.get("source_id")
        self.preset = preset
        self.font = font
        self.size = preset["font"]
        self.stroke = preset["stroke"]
        self.uncertainty = []
        self.bindings = []
        if not isinstance(self.panel_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", self.panel_id):
            raise ValueError("panel_id must be a nonempty ASCII identifier")
        if self.kind is None:
            raise ValueError(f"panel {self.panel_id}: unsupported chart type {config.get('type')!r}")
        self.x = self._axis("x")
        self.y = self._axis("y", optional=(self.kind == "boxplot"))
        self.value = self._axis("value") if self.kind == "heatmap" else {}
        default_x = "category" if self.kind in ("bar", "boxplot", "heatmap") else "numeric"
        self.x_kind = self.x.get("kind", default_x)
        if self.x_kind not in ("numeric", "category") or (default_x == "category" and self.x_kind != default_x):
            raise ValueError(f"panel {self.panel_id}: invalid x axis kind for {self.kind}")
        self.y_kind = "category" if self.kind == "heatmap" else "numeric"
        self.stats = config.get("statistics", {})
        if self.kind == "boxplot":
            if not isinstance(self.stats, dict) or set(self.stats) != set(STATS):
                raise ValueError(f"panel {self.panel_id}: boxplot requires the five source statistics {STATS}")
            for column in self.stats.values():
                self._check_column(column)
        self.series_config = config.get("series") or {}
        if isinstance(self.series_config, str):
            self.series_config = {"column": self.series_config}
        if not isinstance(self.series_config, dict):
            raise ValueError(f"panel {self.panel_id}: series must map to a source column")
        self.series_column = self.series_config.get("column")
        if self.series_column is not None:
            self._check_column(self.series_column)
        if self.kind == "heatmap" and self.series_column:
            raise ValueError("a heatmap uses its two categorical axes and one color measurement")
        self.labels = self.series_config.get("labels", {})
        if not isinstance(self.labels, dict):
            raise ValueError("series labels must map source names to display names")
        self.hidden = config.get("hidden_series", [])
        if not isinstance(self.hidden, list) or any(not isinstance(value, str) for value in self.hidden):
            raise ValueError("hidden_series must be a list of source series names")
        self.error_spec = config.get("error") or {}
        self.error_type = None
        if self.error_spec and self.kind in ("boxplot", "heatmap"):
            raise ValueError(f"{self.kind} does not display a separate error specification")
        if self.error_spec:
            if not isinstance(self.error_spec, dict):
                raise ValueError("error requires an object")
            self.error_type = self.error_spec.get("type")
            if self.error_type not in ERROR_TYPES:
                self.issue("error_type_missing", "Error definition unreported or unsupported; error geometries omitted")
                self.error_type = None
            if self.error_spec.get("display", "bars") not in ("band", "bars"):
                raise ValueError("error display must be band or bars")
            if self.error_spec.get("display") == "band" and self.kind != "line":
                raise ValueError("error bands require a line chart")
            for name in ("column", "lower", "upper", "n_column"):
                if self.error_spec.get(name):
                    self._check_column(self.error_spec[name])
            if self.error_type and not (self.error_spec.get("column") or
                                        (self.error_spec.get("lower") and self.error_spec.get("upper"))):
                self.issue("error_columns_missing", "No source field supplies the requested error geometry")
        self.series_keys = self._series_keys()
        if not self.series_keys and self.hidden and self.kind != "heatmap":
            self.issue("all_series_hidden", "The series filter removed every source series")
        retained = [row for row in self.table["rows"] if self._series(row) in self.series_keys]
        self.x_unit = self._resolve_unit(self.x, self.x_kind, "x", retained)
        self.y_unit = self._resolve_unit(self.y, self.y_kind, "y", retained)
        self.value_unit = self._resolve_unit(self.value, "numeric", "color", retained) if self.value else ""
        self.categories_x, self.categories_y, self.rows = self._read_rows()
        self.significance = self._significance()
        self.regressions = self._regressions()
        self.output_series = self._active_series()
        self.series_slots = {name: index for index, name in enumerate(self.output_series)}

    def issue(self, code, message, **details):
        self.uncertainty.append({"code": code, "classification": "unverified_or_missing",
                                 "panel_id": self.panel_id, "message": message, **details})

    def _check_column(self, column):
        if not isinstance(column, str) or column not in self.table["columns"]:
            raise ValueError(f"panel {self.panel_id}: source {self.source_id!r} has no column {column!r}")

    def _axis(self, key, optional=False):
        axis = self.config.get(key, {})
        if not isinstance(axis, dict):
            raise ValueError(f"panel {self.panel_id}: {key} requires an axis object")
        if not optional or axis.get("column") is not None:
            self._check_column(axis.get("column"))
        if axis.get("unit_column") is not None:
            self._check_column(axis.get("unit_column"))
        for name in ("label", "unit"):
            if axis.get(name) is not None and not isinstance(axis[name], str):
                raise ValueError(f"panel {self.panel_id}: {key}.{name} must be text")
        return axis

    def _series(self, row):
        return row.get(self.series_column, "") if self.series_column else ""

    def _series_keys(self):
        self.source_series = _ordered(self._series(row) for row in self.table["rows"]
                                      if not self.series_column or not _missing(self._series(row)))
        if not self.source_series and not self.series_column:
            self.source_series = [""]
        unknown = set(self.hidden) - set(self.source_series)
        if unknown:
            raise ValueError(f"panel {self.panel_id}: hidden_series contains unknown series {sorted(unknown)!r}")
        unknown_labels = set(self.labels) - set(self.source_series)
        if unknown_labels:
            self.issue("legend_mapping_unmatched", "Some legend label keys do not name source series",
                       unmatched_series=sorted(unknown_labels))
        return [name for name in self.source_series if name not in self.hidden]

    def _series_id(self, name):
        return f"{self.panel_id}-s{self.source_series.index(name) + 1}"

    def _element_id(self, datum):
        return f"{self.panel_id}-r{datum.row_index}"

    def _series_style(self, name):
        index = self.source_series.index(name)
        cycle = index // len(COLORS)
        position = index % len(COLORS)
        return {"color": COLORS[position], "dash": DASHES[(position + cycle) % len(DASHES)],
                "marker": SHAPES[(position + 3 * cycle) % len(SHAPES)]}

    def _active_series(self):
        if self.kind == "heatmap":
            return []
        seen = {row.series for row in self.rows}
        names = [name for name in self.series_keys if name in seen]
        if names != self.series_keys:
            self.issue("series_without_data", "A source series has no drawable numeric values",
                       series=[name for name in self.series_keys if name not in seen])
        return names

    def _resolve_unit(self, axis, kind, role, rows):
        configured = (axis.get("unit") or "").strip()
        if _missing(configured):
            configured = ""
        column = axis.get("unit_column")
        if not column and kind == "numeric" and role in ("y", "color") and "unit" in self.table["columns"]:
            column = "unit"
        if column:
            raw = [row.get(column, "").strip() for row in rows]
            observed = set(value for value in raw if not _missing(value))
            missing = sum(_missing(value) for value in raw)
            if missing:
                self.issue("source_unit_missing", "Source rows omit the declared measurement unit",
                           axis=role, column=column, missing_rows=missing)
            if len(observed) > 1 or (configured and observed and observed != {configured}):
                self.issue("unit_conflict", "Observed source units conflict; incommensurate values omitted",
                           axis=role, column=column, observed_units=sorted(observed), configured_unit=configured)
                setattr(self, f"_{role}_unit_conflict", True)
                return ""
            if not configured and len(observed) == 1 and not missing:
                configured = next(iter(observed))
        if kind == "numeric" and not configured:
            self.issue("unit_missing", "Numeric axis unit is unreported", axis=role, column=axis.get("column"))
        return configured

    def _cell(self, row, column):
        return {"column": column, "raw_value_str": row.get(column, "")}

    def _read_rows(self):
        xs, ys, data = [], [], []
        seen_cells = set()
        for index, row in enumerate(self.table["rows"], start=1):
            series = self._series(row)
            if self.series_column and _missing(series):
                self.issue("series_missing", "Row without a series label omitted", row_index=index,
                           column=self.series_column)
                continue
            if series not in self.series_keys:
                continue
            raw = {"x": self._cell(row, self.x["column"])}
            if self.series_column:
                raw["series"] = self._cell(row, self.series_column)
            raw_x = raw["x"]["raw_value_str"]
            x = _numeric(raw_x) if self.x_kind == "numeric" else (None if _missing(raw_x) else raw_x)
            if x is None:
                self.issue("value_missing" if _missing(raw_x) else "value_invalid", "Source x value omitted",
                           row_index=index, **raw["x"])
                continue
            if self.x_kind == "category":
                xs.append(x)
            if self.kind == "heatmap":
                raw["y"] = self._cell(row, self.y["column"])
                y = raw["y"]["raw_value_str"]
                if _missing(y):
                    self.issue("category_missing", "Source heatmap category omitted", row_index=index, **raw["y"])
                    continue
                ys.append(y)
                names = {"value": self.value["column"]}
            elif self.kind == "boxplot":
                y = None
                names = self.stats
            else:
                y = None
                names = {"y": self.y["column"]}
            if any(getattr(self, f"_{axis}_unit_conflict", False) for axis in ("x", "y", "color")):
                continue
            numbers, valid = {}, True
            for key, column in names.items():
                raw[key] = self._cell(row, column)
                value = raw[key]["raw_value_str"]
                numbers[key] = _numeric(value)
                if numbers[key] is None:
                    self.issue("value_missing" if _missing(value) else "value_invalid", "Datum omitted without imputation",
                               row_index=index, **raw[key])
                    valid = False
            if not valid:
                continue
            if self.kind == "boxplot":
                sequence = [numbers[key] for key in STATS]
                if sequence != sorted(sequence):
                    self.issue("box_order_invalid", "The five box statistics are not in increasing order",
                               row_index=index, raw_statistics={key: raw[key]["raw_value_str"] for key in STATS})
                    continue
                y = numbers["median"]
            if self.kind not in ("heatmap", "boxplot"):
                y = numbers["y"]
            if self.kind in ("bar", "boxplot", "heatmap", "line"):
                key = (x, y) if self.kind == "heatmap" else (x, series)
                if key in seen_cells:
                    raise ValueError(f"panel {self.panel_id}: source rows repeat position {key!r}; "
                                     "provide a distinct category/series or source summary")
                seen_cells.add(key)
            err, n = self._read_error(row, index, y, raw)
            unit = self.value_unit if self.kind == "heatmap" else self.y_unit
            data.append(Datum(index, row, series, x, y, numbers, raw, unit, n, err))
        if not data:
            self.issue("panel_empty", "Panel has no drawable source values")
        return _ordered(xs), _ordered(ys), data

    def _read_error(self, row, index, value, raw):
        if not self.error_spec:
            return None, None
        n_column = self.error_spec.get("n_column")
        n_raw = self.error_spec.get("n")
        if n_column:
            raw["n"] = self._cell(row, n_column)
            n_raw = raw["n"]["raw_value_str"]
        n_value = _numeric(n_raw)
        n = int(n_value) if n_value is not None and n_value >= 1 and n_value == int(n_value) else None
        if n is None:
            self.issue("sample_size_missing", "No positive integral sample size n supplied",
                       row_index=index, subfield=n_column or "n")
        if self.error_type is None:
            return None, n
        column = self.error_spec.get("column")
        lower = self.error_spec.get("lower")
        upper = self.error_spec.get("upper")
        bounds = None
        if column:
            raw["error"] = self._cell(row, column)
            margin = _numeric(raw["error"]["raw_value_str"])
            if margin is not None and margin >= 0:
                bounds = (value - margin, value + margin)
        elif lower and upper:
            raw["lower"] = self._cell(row, lower)
            raw["upper"] = self._cell(row, upper)
            bounds = (_numeric(raw["lower"]["raw_value_str"]), _numeric(raw["upper"]["raw_value_str"]))
        if not bounds or not all(val is not None and math.isfinite(val) for val in bounds) or not bounds[0] <= value <= bounds[1]:
            self.issue("error_bounds_missing", "Missing or inconsistent error bounds; mark drawn without error geometry",
                       row_index=index, columns=[name for name in (column, lower, upper) if name])
            return None, n
        return bounds, n

    def _significance(self):
        requests = self.config.get("significance") or []
        if not isinstance(requests, list) or (self.kind != "bar" and requests):
            raise ValueError("significance must be a list of explicitly supplied grouped-bar comparisons")
        observed = {(datum.x, datum.series): datum for datum in self.rows}
        valid = []
        for item in requests:
            if not isinstance(item, dict):
                raise ValueError("each significance comparison must be an object")
            evidence = item.get("evidence")
            meaning = item.get("meaning")
            label = item.get("label")
            if not all(isinstance(value, str) and value.strip() for value in (evidence, meaning, label)):
                self.issue("significance_unverified", "Significance annotation omitted without label, meaning and source locator")
                continue
            category = str(item.get("category", ""))
            left, right = str(item.get("left", "")), str(item.get("right", ""))
            if left in self.hidden or right in self.hidden:
                continue
            if left == right or (category, left) not in observed or (category, right) not in observed:
                self.issue("significance_missing_data", "Comparison does not identify two plotted bars", category=category)
                continue
            valid.append((observed[category, left], observed[category, right], label, meaning, evidence))
        return valid

    def _regressions(self):
        requests = self.config.get("regression") or []
        if isinstance(requests, dict):
            requests = [requests]
        if not isinstance(requests, list) or (requests and (self.kind != "scatter" or self.x_kind != "numeric")):
            raise ValueError("regression requires numeric scatter coordinates and supplied parameters")
        valid = []
        for item in requests:
            if not isinstance(item, dict):
                raise ValueError("each regression must be an object")
            slope, intercept = _numeric(item.get("slope")), _numeric(item.get("intercept"))
            evidence, series = item.get("evidence"), item.get("series")
            if series in self.hidden:
                continue
            samples = [datum.x for datum in self.rows if series is None or series == datum.series]
            if slope is None or intercept is None or not isinstance(evidence, str) or not evidence.strip() or len(set(samples)) < 2:
                self.issue("regression_unverified", "Regression omitted without parameters, source locator, and distinct plotted x values")
                continue
            points = [(x, slope * x + intercept) for x in (min(samples), max(samples))]
            if not all(math.isfinite(y) for _, y in points):
                self.issue("regression_unverified", "Regression parameters give nonfinite endpoint predictions")
                continue
            valid.append((item, points))
        return valid

    def _layout(self, bounds, show_color):
        self.left, self.top, self.width, self.height = bounds
        font = self.size
        self.x0 = self.left + max(42, font * 4.75)
        self.x1 = self.left + self.width - (max(41, font * 4.9) if show_color else 12)
        self.y0 = self.top + max(30, font * 3.5)
        self.y1 = self.top + self.height - max(124, font * 13.2)
        if self.x1 - self.x0 < 49 or self.y1 - self.y0 < 57:
            raise ValueError(f"panel {self.panel_id}: preset cannot legibly fit this panel grid")
        self.x_ticks = []
        self.y_ticks = []
        self.color_ticks = []
        if self.x_kind == "numeric":
            self.x_ticks = _scale([datum.x for datum in self.rows], requested=self.x.get("range"))
        if self.y_kind == "numeric":
            values = []
            for datum in self.rows:
                values.extend(datum.numbers.values())
                if datum.error:
                    values.extend(datum.error)
            for _, points in self.regressions:
                values.extend(y for _, y in points)
            self.y_ticks = _scale(values, include_zero=self.kind == "bar",
                                  padding=min(.95, .15 * len(self.significance)),
                                  requested=self.y.get("range"))
        if self.kind == "heatmap":
            self.color_ticks = _scale([datum.numbers["value"] for datum in self.rows],
                                      requested=self.value.get("range"))
        self.x_slots = {category: self.x0 + (index + .5) * self._category_width()
                        for index, category in enumerate(self.categories_x)}
        step_y = (self.y1 - self.y0) / max(1, len(self.categories_y))
        self.y_slots = {category: self.y0 + (index + .5) * step_y
                        for index, category in enumerate(self.categories_y)}

    def _category_width(self):
        return (self.x1 - self.x0) / max(1, len(self.categories_x))

    def _px(self, value):
        if self.x_kind == "category":
            return self.x_slots[value]
        t = (value - self.x_ticks[0]) / (self.x_ticks[-1] - self.x_ticks[0])
        return self.x0 + t * (self.x1 - self.x0)

    def _py(self, value):
        if self.y_kind == "category":
            return self.y_slots[value]
        t = (value - self.y_ticks[0]) / (self.y_ticks[-1] - self.y_ticks[0])
        return self.y1 - t * (self.y1 - self.y0)

    def _color_y(self, value):
        return self.y1 - (self.y1 - self.y0) * self._fraction(value)

    def _fraction(self, value):
        return (value - self.color_ticks[0]) / (self.color_ticks[-1] - self.color_ticks[0])

    def _bar_slot(self, datum):
        slot = self._category_width() * .76 / max(1, len(self.series_slots))
        index = self.series_slots[datum.series]
        return self._px(datum.x) + (index - (len(self.series_slots) - 1) / 2) * slot, slot * .87

    def _line(self, layer, x1, y1, x2, y2, color=INK, stroke=None, dash=None, **attrs):
        return _node(layer, "line", x1=x1, y1=y1, x2=x2, y2=y2, stroke=color,
                     stroke_width=self.stroke if stroke is None else stroke,
                     stroke_dasharray=dash or None, **attrs)

    def _text(self, layer, text, x, y, size=None, anchor="start", weight=None, angle=None, **attrs):
        if any(ord(char) < 32 or char == "�" or unicodedata.category(char) == "Co" for char in text):
            raise ValueError(f"panel {self.panel_id}: label contains unsupported XML characters")
        element = _node(layer, "text", x=x, y=y, fill=INK, font_family=self.font,
                        font_size=self.size if size is None else size, font_weight=weight, text_anchor=anchor,
                        transform=f"rotate({angle} {fmt(x)} {fmt(y)})" if angle is not None else None,
                        **attrs)
        element.text = text
        return element

    def _wrapped_text(self, layer, label, x, y, size, width, max_lines, *, anchor="start",
                      weight=None, angle=None, monitor=True, **attrs):
        lines, cut = _wrap(label, size, width, max_lines)
        if cut and monitor:
            self.issue("text_shortened", "Label shortened to fit; editable SVG retains the original label",
                       text=label, role=attrs.get("data_role"))
        for index, line in enumerate(lines):
            self._text(layer, line, x, y + index * size * 1.19, size, anchor, weight, angle,
                       data_line_index=index, data_full_label=label if cut else None, **attrs)

    def _title(self, axes):
        raw = str(self.config.get("title") or "").strip()
        title = f"{self.panel_id}  {raw}" if raw else self.panel_id
        self._wrapped_text(axes, title, self.left + 5, self.top + self.size * 1.39, self.size * 1.07,
                           self.width - 11, 2, weight="bold", data_role="panel-title")

    def _axis_label(self, axis, unit, role, kind, scale_note=""):
        default = axis.get("column") or ("Value" if role != "x" else "Category")
        label = (axis.get("label") or default).strip()
        suffix = f"({unit or 'unit unreported'})" if unit or kind == "numeric" else ""
        if scale_note:
            suffix += f"; {scale_note}"
        return label, suffix

    def _write_axis_label(self, layer, caption, suffix, role, unit, x, y, width, angle=None):
        label = " ".join(filter(None, (caption, suffix)))
        size = self.size
        lines, cut = _wrap(label, size, width, 2)
        for ratio in (.93, .85):
            if not cut:
                break
            size = self.size * ratio
            lines, cut = _wrap(label, size, width, 2)
        if cut and suffix:
            # Allocate the suffix a full line so a long axis title cannot hide its unit.
            caption_lines, caption_cut = _wrap(caption, size, width, 1)
            suffix_lines, suffix_cut = _wrap(suffix, size, width, 1)
            if not suffix_cut:
                lines, cut = caption_lines + suffix_lines, caption_cut
        if cut:
            self.issue("text_shortened", "Label shortened to fit; editable SVG retains the original label",
                       text=label, axis=role)
        for index, text in enumerate(lines):
            xx, yy = (x + index * size * .98, y) if angle else (x, y + index * size * 1.19)
            self._text(layer, text, xx, yy, size, "middle" if role != "color" else "start",
                       angle=angle, data_role="axis-label", data_axis=role, data_axis_unit=unit,
                       data_line_index=index, data_full_label=label if cut else None)

    def _axes(self, layer):
        self._title(layer)
        size = self.size * .83
        self._line(layer, self.x0, self.y0, self.x0, self.y1, data_role="axis", data_axis="y")
        self._line(layer, self.x0, self.y1, self.x1, self.y1, data_role="axis", data_axis="x")
        y_scale_note = ""
        x_scale_note = ""
        if self.y_kind == "numeric":
            labels, y_scale_note = _tick_format(self.y_ticks, size, self.x0 - self.left - 5 - self.size * 2.0)
            for value, label in zip(self.y_ticks, labels):
                y = self._py(value)
                baseline = self.kind == "bar" and value == 0
                self._line(layer, self.x0, y, self.x1, y, color=INK if baseline else GRID,
                           stroke=self.stroke if baseline else .5, data_role="baseline" if baseline else "grid")
                self._line(layer, self.x0 - 3, y, self.x0, y, data_axis="y", data_tick_value=value)
                self._text(layer, label, self.x0 - 5, y + size * .33, size, "end",
                           data_axis="y", data_role="tick-label", data_tick_value=value)
            if self.kind == "bar" and 0 not in self.y_ticks:
                baseline = self._py(0)
                self._line(layer, self.x0, baseline, self.x1, baseline, data_role="baseline", data_tick_value=0)
        else:
            step = (self.y1 - self.y0) / max(1, len(self.y_slots))
            stride = max(1, math.ceil((size * 1.55) / step))
            for index, (category, y) in enumerate(self.y_slots.items()):
                self._line(layer, self.x0 - 3, y, self.x0, y, data_axis="y", data_tick_category=category)
                if index % stride == 0:
                    self._wrapped_text(layer, category, self.x0 - 5, y + size * .33, size,
                                       self.x0 - self.left - self.size * 2.0, 1, anchor="end",
                                       data_axis="y", data_role="tick-label", data_tick_category=category)
            if stride > 1:
                self.issue("category_labels_thinned", "Selected category labels omitted for legibility",
                           axis="y", label_stride=stride)
        if self.x_kind == "numeric":
            spacing = (self.x1 - self.x0) / max(1, len(self.x_ticks) - 1)
            right_margin = self.left + self.width - self.x1
            labels, x_scale_note = _tick_format(self.x_ticks, size, max(14, right_margin * 1.9))
            widest = max(_text_width(label, size) for label in labels)
            stride = max(1, math.ceil((widest + 2) / spacing))
            for index, (value, label) in enumerate(zip(self.x_ticks, labels)):
                x = self._px(value)
                self._line(layer, x, self.y1, x, self.y1 + 3, data_axis="x", data_tick_value=value)
                if index % stride == 0:
                    anchor = "end" if x + _text_width(label, size) / 2 > self.left + self.width - 1 else "middle"
                    self._text(layer, label, x, self.y1 + 4 + size, size, anchor,
                               data_axis="x", data_role="tick-label", data_tick_value=value)
        else:
            step = self._category_width()
            stride = max(1, math.ceil((size * 1.48) / step))
            for index, (category, x) in enumerate(self.x_slots.items()):
                self._line(layer, x, self.y1, x, self.y1 + 3, data_axis="x", data_tick_category=category)
                if index % stride:
                    continue
                width = step * stride - 2
                attrs = {"data_axis": "x", "data_role": "tick-label", "data_tick_category": category}
                _, truncated = _wrap(category, size, width, 2)
                if not truncated or width >= size * 3.5:
                    self._wrapped_text(layer, category, x, self.y1 + 4 + size, size, width, 2,
                                       anchor="middle", **attrs)
                else:
                    allowed = (max(30, self.size * 3.6) - self.size * .9 - size * 1.4) / .83
                    self._wrapped_text(layer, category, x + size * .2, self.y1 + size * 1.4, size,
                                       allowed, 1, anchor="end", angle=-56, **attrs)
            if stride > 1:
                self.issue("category_labels_thinned", "Selected category labels omitted for legibility",
                           axis="x", label_stride=stride)
        x_label, x_unit = self._axis_label(self.x, self.x_unit, "x", self.x_kind, x_scale_note)
        x_center = max(self.left + self.width / 2, (self.x0 + self.x1) / 2)
        x_width = 2 * min(x_center - self.left - 3, self.left + self.width - x_center - 3)
        self._write_axis_label(layer, x_label, x_unit, "x", self.x_unit, x_center,
                               self.y1 + max(30, self.size * 3.6), x_width)
        y_label, y_unit = self._axis_label(self.y, self.y_unit, "y", self.y_kind, y_scale_note)
        self._write_axis_label(layer, y_label, y_unit, "y", self.y_unit, self.left + self.size * .95,
                               (self.y0 + self.y1) / 2 + 5, self.y1 - self.y0 + 25, angle=-90)

    def _marker(self, parent, x, y, r, style, **attrs):
        fill = style["color"]
        shape = style["marker"]
        attrs.update(fill=fill, stroke=INK, stroke_width=self.stroke, data_marker=shape)
        if shape == "circle":
            return _node(parent, "circle", cx=x, cy=y, r=r, **attrs)
        if shape == "square":
            return _node(parent, "rect", x=x - r, y=y - r, width=2 * r, height=2 * r, **attrs)
        vertices = {
            "diamond": ((0, -1), (1, 0), (0, 1), (-1, 0)),
            "triangle": ((0, -1), (1, 1), (-1, 1)),
            "triangle-down": ((-1, -1), (1, -1), (0, 1)),
            "hexagon": ((-.55, -1), (.55, -1), (1, 0), (.55, 1), (-.55, 1), (-1, 0)),
            "pentagon": ((0, -1), (1, -.22), (.64, 1), (-.64, 1), (-1, -.22)),
            "octagon": ((-.48, -1), (.48, -1), (1, -.48), (1, .48),
                        (.48, 1), (-.48, 1), (-1, .48), (-1, -.48)),
        }
        points = " ".join(f"{fmt(x + r * px)},{fmt(y + r * py)}" for px, py in vertices[shape])
        return _node(parent, "polygon", points=points, **attrs)

    def _bind(self, datum, mark, primary):
        elem = self._element_id(datum)
        series = self._series_id(datum.series)
        raw = datum.raw[primary]
        err_type = self.error_type if datum.error else None
        self.bindings.append({"element_id": elem, "datum_id": f"{self.source_id}:{datum.row_index}:{raw['column']}",
                              "panel_id": self.panel_id, "series_id": series, "source_id": self.source_id,
                              "file": self.table["file"], "row_index": datum.row_index, "column": raw["column"],
                              "raw_value_str": raw["raw_value_str"], "unit": datum.unit,
                              "error_bar_type": err_type, "sample_size_n": datum.n,
                              "error_rendered": datum.error is not None, "coordinates": datum.raw})
        return {"data_element_id": elem, "data_source_id": self.source_id, "data_source_row": datum.row_index,
                "data_source_col": raw["column"], "data_raw_value": raw["raw_value_str"],
                "data_series_id": series, "data_mark": mark, "data_unit": datum.unit,
                "data_error_bar_type": err_type, "data_sample_size_n": datum.n}

    def _error_bar(self, layer, datum, x, cap):
        low, high = (self._py(value) for value in datum.error)
        rid = self._element_id(datum)
        self._line(layer, x, low, x, high, data_error_for=rid)
        for y, role in ((low, "lower"), (high, "upper")):
            self._line(layer, x - cap, y, x + cap, y, data_error_cap_for=rid, data_bound=role)

    def _draw_bars(self, marks, errors):
        yzero = self._py(0)
        for datum in self.rows:
            x, width = self._bar_slot(datum)
            y = self._py(datum.y)
            style = self._series_style(datum.series)
            _node(marks, "rect", x=x - width / 2, y=min(y, yzero), width=width, height=abs(y - yzero),
                  fill=style["color"], stroke=INK, stroke_width=self.stroke, stroke_dasharray=style["dash"] or None,
                  data_baseline_y=yzero, **self._bind(datum, "bar", "y"))
            if datum.error:
                self._error_bar(errors, datum, x, min(width * .38, self.size * .58))

    def _ordered_runs(self, series, require_error=False):
        # Missing y or error values create visible gaps instead of invented interpolation.
        present = {datum.row_index: datum for datum in self.rows if datum.series == series}
        ordered = []
        for row_index, row in enumerate(self.table["rows"], start=1):
            if self._series(row) != series:
                continue
            raw = row.get(self.x["column"], "")
            x = _numeric(raw) if self.x_kind == "numeric" else self.x_slots.get(raw)
            if x is not None:
                ordered.append((x, present.get(row_index)))
            # If x itself is missing, there is no scientifically meaningful gap position.
        ordered.sort(key=lambda item: item[0])
        runs = []
        for _, datum in ordered:
            if datum is None or require_error and datum.error is None:
                if runs and runs[-1]:
                    runs.append([])
            else:
                if not runs:
                    runs.append([])
                runs[-1].append(datum)
        return [run for run in runs if run]

    def _draw_xy(self, trends, marks, errors):
        band = self.error_spec.get("display") == "band"
        if self.kind == "line":
            for series in self.output_series:
                style = self._series_style(series)
                series_id = self._series_id(series)
                if band:
                    for run in self._ordered_runs(series, require_error=True):
                        if len(run) == 1:
                            self._error_bar(errors, run[0], self._px(run[0].x), self.size * .48)
                            continue
                        upper = [(self._px(datum.x), self._py(datum.error[1])) for datum in run]
                        lower = [(self._px(datum.x), self._py(datum.error[0])) for datum in reversed(run)]
                        points = " ".join(f"{fmt(x)},{fmt(y)}" for x, y in upper + lower)
                        _node(trends, "polygon", points=points, fill=_tint(style["color"], .21), stroke="none",
                              data_role="error-band", data_series_id=series_id,
                              data_elements=" ".join(self._element_id(datum) for datum in run))
                for run in self._ordered_runs(series):
                    if len(run) < 2:
                        continue
                    points = " ".join(f"{fmt(self._px(datum.x))},{fmt(self._py(datum.y))}" for datum in run)
                    _node(trends, "polyline", points=points, fill="none", stroke=style["color"],
                          stroke_width=self.stroke * 1.28, stroke_dasharray=style["dash"] or None,
                          data_role="series-line", data_series_id=series_id,
                          data_elements=" ".join(self._element_id(datum) for datum in run))
        for datum in self.rows:
            x, y = self._px(datum.x), self._py(datum.y)
            self._marker(marks, x, y, self.size * .43, self._series_style(datum.series),
                         **self._bind(datum, "point", "y"))
            if datum.error and not band:
                self._error_bar(errors, datum, x, self.size * .51)
        for item, points in self.regressions:
            (x1, y1), (x2, y2) = points
            color = self._series_style(item["series"])["color"] if item.get("series") is not None else INK
            self._line(trends, self._px(x1), self._py(y1), self._px(x2), self._py(y2),
                       color=color, dash="5 3", data_role="regression", data_evidence=item["evidence"],
                       data_slope=item["slope"], data_intercept=item["intercept"])

    def _draw_boxes(self, marks):
        for datum in self.rows:
            center, width = self._bar_slot(datum)
            left, right = center - width / 2, center + width / 2
            style = self._series_style(datum.series)
            source = self._bind(datum, "box", "median")
            group = _node(marks, "g", **source)
            values = {key: self._py(datum.numbers[key]) for key in STATS}
            # Separate whisker segments preserve their exact source bounds and leave the IQR editable.
            for inner, outer in (("q1", "min"), ("q3", "max")):
                self._line(group, center, values[inner], center, values[outer], data_role="box-whisker")
            _node(group, "rect", x=left, y=values["q3"], width=width, height=values["q1"] - values["q3"],
                  fill=style["color"], stroke=INK, stroke_width=self.stroke, stroke_dasharray=style["dash"] or None,
                  data_role="box-rectangle")
            for key in STATS:
                half = width / (3 if key in ("min", "max") else 2)
                self._line(group, center - half, values[key], center + half, values[key], color=INK,
                           stroke=self.stroke * (1.55 if key == "median" else 1), data_stat=key)

    def _draw_heat(self, marks, legend):
        width = self._category_width()
        height = (self.y1 - self.y0) / max(1, len(self.categories_y))
        if self.categories_x and self.categories_y:
            _node(marks, "rect", x=self.x0, y=self.y0, width=self.x1 - self.x0, height=self.y1 - self.y0,
                  fill="#DBDDE0", data_role="heat-missing-background")
        for datum in self.rows:
            fraction = self._fraction(datum.numbers["value"])
            _node(marks, "rect", x=self._px(datum.x) - width / 2, y=self._py(datum.y) - height / 2,
                  width=width, height=height, fill=color_ramp(fraction), stroke="#FFFFFF",
                  stroke_width=.5, **self._bind(datum, "cell", "value"))
        start = self.x1 + max(4.5, self.size * .66)
        bar_width = max(6, self.size * .94)
        steps = 72
        height = (self.y1 - self.y0) / steps
        for index in range(steps):
            fraction = (index + .5) / steps
            y = self.y1 - (index + 1) * height
            _node(legend, "rect", x=start, y=y, width=bar_width, height=height,
                  fill=color_ramp(fraction), data_role="color-step", data_color_fraction=fraction)
        _node(legend, "rect", x=start, y=self.y0, width=bar_width, height=self.y1 - self.y0,
              fill="none", stroke=INK, stroke_width=self.stroke, data_role="color-outline")
        size = self.size * .77
        x = start + bar_width
        labels, scale_note = _tick_format(self.color_ticks, size, self.left + self.width - x - 6)
        for value, label in zip(self.color_ticks, labels):
            y = self._color_y(value)
            self._line(legend, x, y, x + 2.5, y, data_axis="color", data_tick_value=value)
            self._text(legend, label, x + 4, y + size * .33, size,
                       data_axis="color", data_role="tick-label", data_tick_value=value)
        label, unit = self._axis_label(self.value, self.value_unit, "color", "numeric", scale_note)
        # Color title sits in the annotation row to retain the full figure width for physical tick labels.
        self._write_axis_label(legend, label, unit, "color", self.value_unit, self.left + 5,
                               self.y1 + max(53, self.size * 5.9), self.width - 11)
        if len(self.rows) < len(self.categories_x) * len(self.categories_y):
            self._text(legend, "Gray cells: value unreported", self.left + 5, self.y1 + max(76, self.size * 8.4),
                       size, data_role="heat-missing-note")

    def _legend(self, layer):
        count = len(self.output_series)
        if not count:
            return []
        size = self.size * .88
        ncols = max(1, min(4, math.ceil(count / 3)))
        if count > 12:
            raise ValueError(f"panel {self.panel_id}: too many active series for a legible legend; split into panels")
        slot = (self.width - 12) / ncols
        results = []
        for index, source_name in enumerate(self.output_series):
            style = self._series_style(source_name)
            series_id = self._series_id(source_name)
            label = self.labels.get(source_name, source_name or self.y.get("label") or self.y.get("column") or "Data")
            if not isinstance(label, str) or not label.strip():
                self.issue("legend_label_missing", "Empty legend display name replaced by its source series name",
                           series_id=series_id)
                label = source_name or "Data"
            x = self.left + 6 + (index % ncols) * slot
            y = self.y1 + max(55, self.size * 5.75) + (index // ncols) * size * 1.4
            box = size * .85
            attrs = {"data_role": "legend-symbol", "data_series_id": series_id}
            if self.kind in ("bar", "boxplot"):
                _node(layer, "rect", x=x, y=y - box, width=box * 1.95, height=box, fill=style["color"],
                      stroke=INK, stroke_width=self.stroke, stroke_dasharray=style["dash"] or None, **attrs)
            else:
                if self.kind == "line":
                    self._line(layer, x, y - box / 2, x + box * 1.95, y - box / 2, color=style["color"],
                               dash=style["dash"], data_role="legend-line", data_series_id=series_id)
                self._marker(layer, x + box, y - box / 2, box * .43, style, **attrs)
            self._wrapped_text(layer, label, x + box * 2.4, y, size, slot - box * 2.5, 1,
                               data_role="legend-label", data_series_id=series_id)
            results.append({"series_id": series_id, "source_name": source_name, "label": label, **style})
        displayed = [row["label"] for row in results]
        if len(set(displayed)) != len(displayed):
            self.issue("legend_labels_ambiguous", "Different source series share the same legend label",
                       labels=displayed)
        return results

    def _annotations(self, layer):
        size = self.size * .83
        if self.error_spec:
            sample_sizes = sorted({datum.n for datum in self.rows if datum.n is not None})
            unknown = any(datum.n is None for datum in self.rows) or not sample_sizes
            if not sample_sizes:
                sample_text = "n unreported"
            elif len(sample_sizes) == 1:
                sample_text = f"n = {sample_sizes[0]}"
            else:
                sample_text = f"n = {sample_sizes[0]}–{sample_sizes[-1]} (per mark in source map)"
            if unknown and sample_sizes:
                sample_text += "; some n unreported"
            if self.error_type:
                error_name = ERROR_TYPES[self.error_type]
                text = f"{self.error_type} ({error_name}); {sample_text}"
            else:
                text = f"Error definition unreported; {sample_text}"
            self._wrapped_text(layer, text, self.left + 5, self.y1 + max(88, self.size * 9.2),
                               size, self.width - 11, 2, data_role="error-definition",
                               data_error_bar_type=self.error_type, data_sample_size_n=sample_text)
        if self.significance:
            top = min(self._py(datum.error[1] if datum.error else datum.y) for datum in self.rows)
            top = min(top, self._py(0))
            step = (top - self.y0) / (len(self.significance) + .55)
            if step < size * 1.3:
                raise ValueError(f"panel {self.panel_id}: axis range leaves insufficient space for significance brackets")
            for index, (left, right, label, meaning, evidence) in enumerate(self.significance):
                x1, x2 = sorted((self._bar_slot(left)[0], self._bar_slot(right)[0]))
                y = top - (index + .65) * step
                group = _node(layer, "g", data_role="significance", data_evidence=evidence,
                              data_meaning=meaning, data_left_element=self._element_id(left),
                              data_right_element=self._element_id(right))
                self._line(group, x1, y, x2, y)
                self._line(group, x1, y, x1, y + size * .47)
                self._line(group, x2, y, x2, y + size * .47)
                self._text(group, label, (x1 + x2) / 2, y - size * .35, size, "middle",
                           data_role="significance-symbol")
            explanation = "; ".join(_ordered(f"{label} {meaning}" for _, _, label, meaning, _ in self.significance))
            self._wrapped_text(layer, explanation, self.left + 5, self.y1 + max(111, self.size * 11.85),
                               size, self.width - 11, 2, data_role="significance-definition")
        if self.regressions:
            notes = []
            for item, _ in self.regressions:
                intercept = float(item["intercept"])
                sign = "−" if intercept < 0 else "+"
                notes.append(f"y = {item['slope']} × x {sign} {fmt(abs(intercept))} ({item['evidence']})")
            self._wrapped_text(layer, "; ".join(notes), self.left + 5, self.y1 + max(110, self.size * 11.65),
                               size, self.width - 11, 2, data_role="regression-source")

    def draw(self, root, bounds, show_color):
        self._layout(bounds, show_color)
        group = _node(root, "g", id=f"panel-{self.panel_id}", data_panel_id=self.panel_id,
                      data_chart_type=self.kind, data_source_id=self.source_id, data_x_kind=self.x_kind,
                      data_y_kind=self.y_kind, data_panel_x=self.left, data_panel_y=self.top,
                      data_panel_width=self.width, data_panel_height=self.height, data_plot_x=self.x0,
                      data_plot_y=self.y0, data_plot_width=self.x1 - self.x0, data_plot_height=self.y1 - self.y0)
        axes, trends, marks, errors, legend, annotations = (
            _node(group, "g", id=f"panel-{self.panel_id}-{name}", data_layer=name)
            for name in ("axes", "trends", "data", "errors", "legend", "annotations")
        )
        self._axes(axes)
        if self.kind == "bar":
            self._draw_bars(marks, errors)
        elif self.kind in ("line", "scatter"):
            self._draw_xy(trends, marks, errors)
        elif self.kind == "boxplot":
            self._draw_boxes(marks)
        elif self.kind == "heatmap":
            self._draw_heat(marks, legend)
        series = self._legend(legend)
        self._annotations(annotations)
        return {"panel_id": self.panel_id, "source_id": self.source_id, "chart_type": self.kind,
                "plot_bounds_pt": [self.x0, self.y0, self.x1 - self.x0, self.y1 - self.y0],
                "axes": {"x": {"unit": self.x_unit, "kind": self.x_kind, "ticks": self.x_ticks or self.categories_x},
                         "y": {"unit": self.y_unit, "kind": self.y_kind, "ticks": self.y_ticks or self.categories_y},
                         **({"color": {"unit": self.value_unit, "kind": "numeric", "ticks": self.color_ticks}}
                            if self.kind == "heatmap" else {})},
                "series": series, "drawable_data": len(self.rows), "bound_elements": len(self.bindings)}


def render(spec, tables):
    """Render all panels with independent groups and aligned plot rectangles."""
    style = spec.get("style", "double_col")
    if style not in PRESETS:
        raise ValueError(f"unknown style preset {style!r}")
    preset = PRESETS[style]
    font = spec.get("font_stack", FONT_STACK)
    if isinstance(font, list) and font and all(isinstance(value, str) for value in font):
        font = ", ".join(font)
    if not isinstance(font, str) or not font.strip():
        raise ValueError("font_stack must be a nonempty string or list of font names")
    panels = spec.get("panels", [])
    if not isinstance(panels, list) or not panels:
        raise ValueError("render needs at least one source-bound panel")
    objects = []
    ids = set()
    for config in panels:
        if not isinstance(config, dict):
            raise ValueError("each panel specification must be an object")
        source_id = config.get("source_id")
        if source_id not in tables:
            raise ValueError(f"panel {config.get('panel_id')}: unresolved source_id {source_id!r}")
        panel = Panel(config, tables[source_id], preset, font)
        if panel.panel_id in ids:
            raise ValueError(f"duplicate panel_id {panel.panel_id!r}")
        ids.add(panel.panel_id)
        objects.append(panel)
    show_color = any(panel.kind == "heatmap" for panel in objects)
    default_columns = min(len(objects), 1 if style == "nature_single_col" else 2)
    columns = spec.get("columns", default_columns)
    if isinstance(columns, bool) or not isinstance(columns, int) or not 1 <= columns <= 8:
        raise ValueError("columns must be an integer between 1 and 8")
    outer = 8
    gap = 9
    width = preset["width"]
    panel_width = (width - 2 * outer - (columns - 1) * gap) / columns
    panel_height = preset["height"]
    row_count = math.ceil(len(objects) / columns)
    height = row_count * panel_height + (row_count - 1) * gap + 2 * outer
    root = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg", "width": fmt(width) + "pt",
                              "height": fmt(height) + "pt", "viewBox": f"0 0 {fmt(width)} {fmt(height)}",
                              "data-style": style, "role": "img"})
    if spec.get("title"):
        _node(root, "title").text = str(spec["title"])
    _node(root, "rect", x=0, y=0, width=width, height=height, fill="#FFFFFF", data_role="paper")
    summaries, bindings, uncertainty = [], [], []
    for index, panel in enumerate(objects):
        origin = (outer + (index % columns) * (panel_width + gap),
                  outer + (index // columns) * (panel_height + gap))
        summaries.append(panel.draw(root, (*origin, panel_width, panel_height), show_color))
        bindings.extend(panel.bindings)
        uncertainty.extend(panel.uncertainty)
    ET.indent(root, space="  ")
    svg = '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"
    return {"svg": svg, "bindings": bindings, "panels": summaries, "uncertainty": uncertainty}
