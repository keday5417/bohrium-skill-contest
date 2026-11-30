"""Normalize native PDF extraction and per-page OCR to physical-page coordinates."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
import importlib
import io
import re
import shutil
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET

from probe_env import installed_languages, run_command


@dataclass
class Line:
    text: str
    box: tuple | None
    block: str
    size: float = 0
    words: list = field(default_factory=list)
    spans: list = field(default_factory=list)
    confidence: float = 0.94
    sideways: bool = False
    bold: bool | None = None


@dataclass
class Page:
    number: int
    width: float | None
    height: float | None
    method: str
    lines: list = field(default_factory=list)
    images: list = field(default_factory=list)
    rules: list = field(default_factory=list)
    native_tables: list = field(default_factory=list)
    label: str | None = None
    flags: list = field(default_factory=list)
    text_layer_ratio: float | None = None


class PDFUnavailable(Exception):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def warning(code, detail):
    return {"code": code, "detail": detail}


def garbled_ratio(text):
    if not text.strip():
        return 0.0
    cid = re.compile(r"\(cid\s*:\s*\d+\)", re.I)
    bad = sum(len(match[0]) for match in cid.finditer(text))
    bad += sum(c == "\ufffd" or unicodedata.category(c) in ("Co", "Cn")
               or (unicodedata.category(c) == "Cc" and not c.isspace()) for c in text)
    return round(bad / sum(not c.isspace() for c in text), 5)


def union(boxes):
    boxes = [box for box in boxes if box is not None]
    if not boxes:
        return None
    return (
        min(box[0] for box in boxes), min(box[1] for box in boxes),
        max(box[2] for box in boxes), max(box[3] for box in boxes),
    )


def midpoint(box):
    return (box[1] + box[3]) / 2


def group_rows(items, box_of, tolerance):
    """Cluster the vertical centers of geometry in a single horizontal strip."""
    rows = []
    center = None
    for item in sorted(items, key=lambda item: midpoint(box_of(item))):
        y = midpoint(box_of(item))
        if center is None or y - center > tolerance:
            rows.append([])
            center = y
        rows[-1].append(item)
    return [sorted(row, key=lambda item: box_of(item)[0]) for row in rows]


def group_words(words, threshold):
    parts = []
    for word in words:
        if not parts or word[1][0] - parts[-1][-1][1][2] > threshold:
            parts.append([])
        parts[-1].append(word)
    return parts


def words_to_lines(words, prefix, confidence):
    lines = []
    for idx, row in enumerate(group_rows(words, lambda word: word[1], 3)):
        for part, segment in enumerate(group_words(row, 15)):
            box = union(word[1] for word in segment)
            lines.append(Line(" ".join(word[0] for word in segment), box, f"{prefix}.{idx}.{part}",
                              box[3] - box[1], segment, confidence=confidence))
    return lines


def fitz_page(fitz, raw, number, find_tables, page_labels):
    rect = raw.rect
    page = Page(number, rect.width, rect.height, "fitz")
    # PyMuPDF text/drawing coordinates are unrotated. Transform to the visual page.
    def box(value):
        return tuple(fitz.Rect(value) * raw.rotation_matrix)

    if page_labels:
        page.label = raw.get_label() or None
    flags = getattr(fitz, "TEXTFLAGS_DICT", 0) & ~getattr(fitz, "TEXT_PRESERVE_IMAGES", 4)
    blocks = raw.get_text("dict", flags=flags)["blocks"]
    words = {}
    for x0, y0, x1, y1, text, block, line, _ in raw.get_text("words"):
        words.setdefault((block, line), []).append((text, box((x0, y0, x1, y1))))
    for block in blocks:
        for idx, line in enumerate(block.get("lines", [])):
            spans = [
                {"text": span["text"], "bbox": box(span["bbox"]), "size": span["size"],
                 "font": span["font"], "flags": span["flags"]}
                for span in line["spans"]
            ]
            text = "".join(span["text"] for span in spans).strip()
            if text:
                direction = line.get("dir", (1, 0))
                vertical = abs(direction[1]) > 0.5
                page.lines.append(Line(text, box(line["bbox"]), str(block["number"]),
                                       max(s["size"] for s in spans),
                                       words.get((block["number"], idx), []), spans,
                                       confidence=0.96,
                                       sideways=vertical != bool(raw.rotation % 180)))
    try:
        page.images = [box(image["bbox"]) for image in raw.get_image_info()]
    except Exception:
        pass
    if hasattr(raw, "get_drawings"):
        try:
            for drawing in raw.get_drawings():
                rule = box(drawing["rect"])
                if rule[2] - rule[0] >= 16 and rule[3] - rule[1] <= 2:
                    page.rules.append(rule)
        except Exception:
            pass
    if find_tables(page) and not raw.rotation and hasattr(raw, "find_tables"):
        try:
            page.native_tables = table_objects(raw.find_tables().tables, "fitz")
        except Exception as exc:
            page.flags.append(warning("NATIVE_TABLE_ENGINE_ERROR", type(exc).__name__))
    return page


def table_objects(tables, method):
    return [
        {"bbox": tuple(table.bbox), "rows": table.extract(),
         "cell_boxes": [[tuple(cell) if cell else None for cell in row.cells] for row in table.rows],
         "method": f"{method}_grid"} for table in tables
    ]


def plumber_page(raw, number, find_tables):
    page = Page(number, raw.width, raw.height, "pdfplumber")
    def box(word):
        return (word["x0"], word["top"], word["x1"], word["bottom"])

    # Most page origins are zero, but cropped media may carry a translation.
    ox, oy = raw.bbox[:2]
    def local(bounds):
        return bounds[0] - ox, bounds[1] - oy, bounds[2] - ox, bounds[3] - oy

    upright, rotated = [], []
    for word in raw.extract_words():
        (upright if word.get("upright", True) else rotated).append(
            (word["text"], local(box(word))))
    page.lines = words_to_lines(upright, "p", 0.92)
    page.lines.extend(Line(text, bounds, f"margin.{idx}", sideways=True)
                      for idx, (text, bounds) in enumerate(rotated))
    page.images = [local(box(image)) for image in raw.images]
    page.rules = [local(box(line)) for line in raw.horizontal_edges
                  if line["x1"] - line["x0"] >= 16]
    if find_tables(page):
        try:
            page.native_tables = table_objects(raw.find_tables(), "pdfplumber")
            for table in page.native_tables:
                table["bbox"] = local(table["bbox"])
                table["cell_boxes"] = [[local(cell) if cell else None for cell in row]
                                       for row in table["cell_boxes"]]
        except Exception as exc:
            page.flags.append(warning("NATIVE_TABLE_ENGINE_ERROR", type(exc).__name__))
    return page


def xml_box(node):
    return tuple(float(node.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))


def poppler_pages(path, remaining):
    tool = shutil.which("pdftotext")
    if not tool:
        raise ImportError("pdftotext unavailable")
    proc = run_command([tool, "-bbox-layout", "-enc", "UTF-8", str(path), "-"],
                       timeout=remaining(), check=False)
    if proc.returncode:
        error = proc.stderr.decode("utf-8", errors="replace").strip()
        if re.search(r"password|encrypt", error, re.I):
            raise PDFUnavailable("ENCRYPTED", error)
        raise RuntimeError(error[:400] or f"pdftotext exit {proc.returncode}")
    # The local XML parser does not fetch the XHTML DTD. Preserve illegal C0 glyphs as U+FFFD.
    data = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", "\ufffd".encode(), proc.stdout)
    root = ET.fromstring(data)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    for number, element in enumerate(root.findall(".//page"), 1):
        page = Page(number, float(element.attrib["width"]), float(element.attrib["height"]),
                    "pdftotext_bbox")
        for block_idx, block in enumerate(element.findall(".//block")):
            for node in block.findall("line"):
                words = [(word.text or "", xml_box(word)) for word in node.findall("word")]
                text = " ".join(word[0] for word in words).strip()
                if text:
                    bounds = xml_box(node)
                    sideways = (bounds[3] - bounds[1] > 2 * max(1, bounds[2] - bounds[0])
                                and len(text) >= 5)
                    page.lines.append(Line(text, bounds, str(block_idx), bounds[3] - bounds[1],
                                           words, confidence=0.94, sideways=sideways))
        yield page


def pdf_heading_evidence(path, pages, remaining):
    """Supplement geometry with Poppler font runs and outline labels when available."""
    tool = shutil.which("pdftohtml")
    if not tool:
        return []
    try:
        proc = run_command([tool, "-xml", "-stdout", "-i", "-nomerge", "-noroundcoord",
                            "-fontfullname", "-zoom", "1", str(path)], timeout=remaining(12))
        xml = ET.fromstring(re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b" ", proc.stdout))
    except (OSError, subprocess.SubprocessError, ET.ParseError):
        return []

    def text_key(text):
        return "".join(unicodedata.normalize("NFKC", text).split())

    bold_font = re.compile(r"bold|demi|black|heavy", re.I)
    fonts = {}
    page_map = {page.number: page for page in pages}
    for item in xml.iter("page"):
        page = page_map.get(int(item.get("number", "0")))
        if page is None or page.method not in {"pdftotext_bbox", "pdfplumber"}:
            continue
        fonts.update((font.get("id"), font.get("family", "")) for font in item.findall("fontspec"))
        runs = {}
        for entry in item.findall("text"):
            key = text_key("".join(entry.itertext()))
            if not key:
                continue
            family = fonts.get(entry.get("font"), "")
            is_bold = bool(bold_font.search(family) or any(
                text_key("".join(run.itertext())) == key for run in entry.iter("b")))
            runs.setdefault(key, []).append((float(entry.get("left", "0")),
                                            float(entry.get("top", "0")), is_bold))
        for line in page.lines:
            if line.box:
                x, y = line.box[:2]
                nearby = [(abs(x-left) + abs(y-top), bold)
                          for left, top, bold in runs.get(text_key(line.text), [])
                          if abs(x-left) <= 5 and abs(y-top) <= max(5, line.size * .6)]
                if nearby:
                    line.bold = min(nearby)[1]
    return [(int(item.get("page")), "".join(item.itertext()).strip())
            for item in xml.iter("item")
            if item.get("page", "").isdigit() and "".join(item.itertext()).strip()]


def reader_pages(path, backend, remaining, find_tables, progress):
    if backend == "pdftotext":
        return list(poppler_pages(path, remaining))
    module = importlib.import_module(backend)
    pages = []
    if backend == "fitz":
        if not hasattr(module, "open"):
            raise ImportError("fitz module does not expose the PyMuPDF API")
        with module.open(str(path)) as document:
            if document.needs_pass:
                raise PDFUnavailable("ENCRYPTED", "PDF requires a password")
            labels = document.get_page_labels() if hasattr(document, "get_page_labels") else []
            for idx, raw in enumerate(document):
                try:
                    remaining()
                    pages.append(fitz_page(module, raw, idx + 1, find_tables, labels))
                except subprocess.TimeoutExpired:
                    return timed_out(pages, len(document))
                except Exception as exc:
                    pages.append(failed_page(idx + 1, backend, exc))
                progress(len(pages), len(document))
    elif backend == "pdfplumber":
        with module.open(str(path)) as document:
            for idx, raw in enumerate(document.pages):
                try:
                    remaining()
                    pages.append(plumber_page(raw, idx + 1, find_tables))
                except subprocess.TimeoutExpired:
                    return timed_out(pages, len(document.pages))
                except Exception as exc:
                    pages.append(failed_page(idx + 1, backend, exc))
                progress(len(pages), len(document.pages))
    else:
        with path.open("rb") as stream:
            reader = module.PdfReader(stream, strict=False)
            if reader.is_encrypted and not reader.decrypt(""):
                raise PDFUnavailable("ENCRYPTED", "PDF requires a password")
            for idx, raw in enumerate(reader.pages):
                try:
                    remaining()
                    width = float(raw.mediabox.width)
                    height = float(raw.mediabox.height)
                    if int(raw.get("/Rotate", 0)) % 180:
                        width, height = height, width
                    page = Page(idx + 1, width, height, "pypdf_text",
                                flags=[warning("NO_COORDINATES", "pypdf text order is unverified")])
                    for j, text in enumerate((raw.extract_text() or "").splitlines()):
                        if text.strip():
                            page.lines.append(Line(text.strip(), None, str(j), confidence=0.48))
                    pages.append(page)
                except subprocess.TimeoutExpired:
                    return timed_out(pages, len(reader.pages))
                except Exception as exc:
                    pages.append(failed_page(idx + 1, backend, exc))
                progress(len(pages), len(reader.pages))
    return pages


def failed_page(number, backend, exc):
    return Page(number, None, None, backend,
                flags=[warning("PAGE_EXTRACT_ERROR", f"{type(exc).__name__}: {exc}"[:350])])


def timed_out(pages, count):
    pages.extend(Page(number, None, None, "unavailable",
                      flags=[warning("TIME_BUDGET", "Native extraction deadline reached")])
                 for number in range(len(pages) + 1, count + 1))
    return pages


def text_metrics(page):
    return measurements("".join(line.text for line in page.lines))


def measurements(text):
    return sum(char.isalnum() for char in text), garbled_ratio(text)


def extract_native(path, remaining, find_tables, progress):
    diagnostics, preferred = [], []
    for backend in ("fitz", "pdfplumber", "pdftotext", "pypdf"):
        if preferred and all(not needs_native_fallback(page) for page in preferred):
            break
        try:
            remaining()
            pages = reader_pages(path, backend, remaining, find_tables, progress)
            if not pages:
                raise RuntimeError("Engine returned no PDF pages")
        except PDFUnavailable:
            if not preferred:
                raise
            break
        except (ImportError, ModuleNotFoundError) as exc:
            diagnostics.append(warning("MISSING_DEPENDENCY", f"{backend}: {exc}"))
            continue
        except subprocess.TimeoutExpired:
            diagnostics.append(warning("TIME_BUDGET", "Native extraction deadline reached"))
            break
        except Exception as exc:
            if re.search(r"password|encrypt", str(exc), re.I) or "Password" in type(exc).__name__:
                if not preferred:
                    raise PDFUnavailable("ENCRYPTED", "PDF requires a password") from exc
                break
            diagnostics.append(warning("ENGINE_ERROR", f"{backend}: {type(exc).__name__}: {exc}"[:400]))
            continue
        if not preferred:
            preferred = pages
        elif len(pages) == len(preferred):
            for idx, page in enumerate(pages):
                prior = preferred[idx]
                if needs_native_fallback(prior) and better_text(page, prior):
                    if not page.label:
                        page.label = prior.label
                    page.flags.append(warning("NATIVE_FALLBACK", f"Replaced {prior.method} text layer"))
                    preferred[idx] = page
        else:
            diagnostics.append(warning("ENGINE_PAGE_COUNT_MISMATCH", f"{backend}: {len(pages)} pages"))
    if not preferred:
        if diagnostics and all(item["code"] == "MISSING_DEPENDENCY" for item in diagnostics):
            code = "MISSING_DEPENDENCY"
        elif any(item["code"] == "TIME_BUDGET" for item in diagnostics):
            code = "TIME_BUDGET"
        else:
            code = "PDF_UNREADABLE"
        raise PDFUnavailable(code, " | ".join(item["detail"] for item in diagnostics))
    return preferred, diagnostics


def needs_native_fallback(page):
    count, ratio = text_metrics(page)
    return (count < 15 or ratio > 0.08 or not page.width
            or any(flag["code"] in ("PAGE_EXTRACT_ERROR", "NO_COORDINATES") for flag in page.flags))


def better_text(candidate, prior):
    count, noise = text_metrics(candidate)
    old_count, old_noise = text_metrics(prior)
    return count > 0 and ((old_count < 15 and count > old_count)
                         or (old_noise > 0.08 and noise < old_noise * 0.5 and count >= old_count / 2)
                         or (not prior.width and candidate.width and count >= old_count / 2))


def render(path, page, folder, remaining):
    prefix = folder / "page"
    render_tool = shutil.which("pdftoppm")
    if render_tool:
        args = [render_tool, "-f", str(page.number), "-l", str(page.number),
                "-scale-to", "2800", "-gray", "-png", "-singlefile", str(path), str(prefix)]
        run_command(args, timeout=remaining(28))
        return prefix.with_suffix(".png")
    try:
        fitz = importlib.import_module("fitz")
    except ImportError as exc:
        raise PDFUnavailable("OCR_UNAVAILABLE", "No PDF renderer (pdftoppm or PyMuPDF)") from exc
    if not hasattr(fitz, "open"):
        raise PDFUnavailable("OCR_UNAVAILABLE", "No usable PDF renderer")
    with fitz.open(str(path)) as document:
        document[page.number - 1].get_pixmap(dpi=230, colorspace=fitz.csGRAY).save(
            str(prefix.with_suffix(".png")))
    return prefix.with_suffix(".png")


def ocr_page(path, page, work_dir, remaining, engine, languages):
    from pathlib import Path

    with tempfile.TemporaryDirectory(prefix="ocr-", dir=work_dir) as directory:
        image_path = render(path, page, Path(directory), remaining)
        preprocessed = False
        try:
            from PIL import Image, ImageOps

            with Image.open(image_path) as image:
                ImageOps.autocontrast(image.convert("L"), cutoff=1).save(image_path)
                pixel_width, pixel_height = image.size
            preprocessed = True
        except ImportError:
            # PNG IHDR contains the raster dimensions even without Pillow.
            with image_path.open("rb") as stream:
                header = stream.read(24)
            pixel_width = int.from_bytes(header[16:20], "big")
            pixel_height = int.from_bytes(header[20:24], "big")
        proc = run_command([engine, str(image_path), "stdout", "-l", languages, "--psm", "3", "tsv"],
                           timeout=remaining(52))
    table = csv.DictReader(io.StringIO(proc.stdout.decode("utf-8", "replace"), newline=""),
                           delimiter="\t", quoting=csv.QUOTE_NONE)
    target = Page(page.number, page.width, page.height, "tesseract_ocr",
                  images=page.images, rules=page.rules, label=page.label, flags=list(page.flags))
    sx = target.width / pixel_width if target.width else None
    sy = target.height / pixel_height if target.height else None
    lines = {}
    for item in table:
        if item["level"] != "5" or not item["text"].strip():
            continue
        left, top, width, height = (int(item[key]) for key in ("left", "top", "width", "height"))
        bounds = (left * sx, top * sy, (left + width) * sx, (top + height) * sy) if sx and sy else None
        key = tuple(item[k] for k in ("block_num", "par_num", "line_num"))
        score = min(1.0, max(0.0, float(item["conf"]) / 100))
        lines.setdefault(key, []).append((item["text"], bounds, score))
    for key, words in lines.items():
        bounds = union(word[1] for word in words)
        target.lines.append(Line(" ".join(word[0] for word in words), bounds, ".".join(key[:2]),
                                 bounds[3] - bounds[1] if bounds else 0,
                                 [(text, box) for text, box, _ in words if box],
                                 confidence=sum(word[2] for word in words) / len(words)))
    target.flags.append(warning("OCR_PAGE", f"Tesseract {languages}, "
                                f"Pillow preprocessing {'used' if preprocessed else 'unavailable'}"))
    if sx and sy:
        target.flags = [flag for flag in target.flags if flag["code"] != "NO_COORDINATES"]
    else:
        target.flags.append(warning("NO_COORDINATES", "Physical page dimensions are unavailable"))
    return target


def recover_pages(path, pages, work_dir, remaining, ocr_lang):
    engine = shutil.which("tesseract")
    installed = None
    for idx, page in enumerate(pages):
        count, ratio = text_metrics(page)
        page.text_layer_ratio = ratio
        if count >= 15 and ratio <= 0.08:
            continue
        if any(flag["code"] == "TIME_BUDGET" for flag in page.flags):
            continue
        code = "NO_TEXT_LAYER" if count == 0 else "LOW_TEXT_LAYER"
        if ratio > 0.08:
            code = "HIGH_GARBLED_RATIO"
        page.flags.append(warning(code, f"Native alphanumeric count={count}, garbled_ratio={ratio}"))
        if not engine:
            page.flags.append(warning("OCR_UNAVAILABLE", "Tesseract unavailable"))
            continue
        try:
            remaining()
            if installed is None:
                installed = installed_languages(engine)
            languages = ocr_lang or ("eng" if "eng" in installed else next(
                (lang for lang in installed if lang != "osd"), "eng"))
            if installed and not set(languages.split("+")).issubset(installed):
                raise PDFUnavailable("OCR_LANGUAGE_UNAVAILABLE", f"Missing OCR language: {languages}")
            recovered = ocr_page(path, page, work_dir, remaining, engine, languages)
            if better_text(recovered, page):
                recovered.text_layer_ratio = ratio
                pages[idx] = recovered
            else:
                page.flags.append(warning("OCR_NO_IMPROVEMENT", "Original native glyphs retained"))
        except PDFUnavailable as exc:
            page.flags.append(warning(exc.code, str(exc)))
        except subprocess.TimeoutExpired:
            page.flags.append(warning("OCR_TIMEOUT", "OCR or rendering exceeded the available time"))
        except (OSError, ValueError, KeyError, subprocess.SubprocessError, RuntimeError) as exc:
            page.flags.append(warning("OCR_FAILED", f"{type(exc).__name__}: {exc}"[:350]))
    return pages
