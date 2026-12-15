"""Produce and verify PDF and per-slide PNG previews using available renderers."""

import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
from xml.etree import ElementTree as ET
from zipfile import BadZipFile
import zlib

from casework import BANNED_CHARS, PRIVATE_USE, fingerprint, issue
from opc import NS, PT, theme_info
from preview_pdf import draw, inspect_pdf


TOOLS = ("soffice", "libreoffice", "pdftoppm", "pdfinfo", "pdftotext", "pdffonts", "pdfimages", "fc-list")
BACKENDS = {"libreoffice+poppler", "libreoffice+stdlib_png", "stdlib_pptx_pdf+poppler", "stdlib_pptx_pdf+stdlib_png"}
REQUIRED_CHECKS = {"PDF page count", "PDF page dimensions", "PDF page text and title anchors",
                   "PDF text page boundaries", "PNG count, signature and dimensions"}


def probe():
    return {tool: shutil.which(tool) for tool in TOOLS}


def command(argv, timeout, env=None):
    env = {**(os.environ if env is None else env), "LC_ALL": "C"}
    return subprocess.run([str(item) for item in argv], capture_output=True, check=False,
                          stdin=subprocess.DEVNULL, timeout=timeout, env=env)


def decode(data):
    return data.decode("utf-8", "strict")


def diagnostic(result):
    payload = (result.stderr or result.stdout).decode("utf-8", "backslashreplace")
    return BANNED_CHARS.sub("[invalid character]", " ".join(payload.split()))[:600]


def publish_file(source, destination):
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".p02-export-", delete=False) as handle:
        temp = Path(handle.name)
    try:
        shutil.copyfile(source, temp)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def font_report(template, slide_records, lang, work, tools=None):
    tools = tools or probe()
    latin, east, other = set(), set(), set()
    cjk = ("Hant" if lang.startswith(("zh-TW", "zh-HK", "zh-Hant")) else
           "Jpan" if lang.startswith("ja") else "Hang" if lang.startswith("ko") else "Hans")
    written = any(re.search(r"[\u2e80-\u9fff\uf900-\ufaff]", slide.get("title", "") + " ".join(slide.get("text", [])))
                  for slide in slide_records)
    east_needed = lang.startswith(("zh", "ja", "ko")) or written
    for theme in {slide["theme"] for slide in slide_records}:
        data = theme_info(template.package.root(theme))
        for kind, fonts in data["fonts"].items():
            if fonts.get("latin"):
                latin.add(fonts["latin"])
            if east_needed and (fonts.get("ea") or fonts.get(cjk)):
                east.add(fonts.get("ea") or fonts.get(cjk))
    for layout_id in {slide["layout_id"] for slide in slide_records}:
        layout = template.layouts[layout_id]
        for part in (layout["xml"], layout["master_xml"]):
            for field, group in (("latin", latin), ("ea", east), ("cs", other)):
                if field == "ea" and not east_needed:
                    continue
                for node in part.findall(f".//a:{field}", NS):
                    value = node.get("typeface", "")
                    if value and not value.startswith("+"):
                        group.add(value)
    embedded = {font.get("typeface", "").casefold() for font in template.root.findall(
        "p:embeddedFontLst/p:embeddedFont/p:font", NS)}
    expected = latin | east | other
    discovered = set()
    state = "unavailable"
    font_issues = []
    if tools["fc-list"]:
        env = os.environ.copy()
        env["XDG_CACHE_HOME"] = str(work)
        try:
            result = command([tools["fc-list"], "-f", "%{family}\n"], 20, env)
            if result.returncode == 0:
                discovered = {name.strip().casefold() for row in decode(result.stdout).splitlines()
                              for name in row.split(",") if name.strip()}
                if discovered:
                    state = "checked"
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            pass
    missing = sorted(name for name in expected if name.casefold() not in discovered | embedded) if state == "checked" else []
    if missing:
        font_issues.append(issue("font_missing", "The renderer may substitute these target fonts", families=missing))
    if state != "checked" and expected:
        font_issues.append(issue("font_probe_unavailable", "Installed font families could not be verified"))
    if east_needed and not east:
        font_issues.append(issue("east_asian_font_unresolved", "The selected target theme has no usable East Asian family declaration",
                                 script=cjk))
    return {"status": state, "probe": tools["fc-list"], "expected_latin": sorted(latin), "expected_east_asian": sorted(east),
            "expected_complex_script": sorted(other), "embedded": sorted(embedded), "missing": missing,
            "lookup": "exact fontconfig family or embedded declaration", "script": cjk if east_needed else None}, font_issues


def preview_size(path):
    """Read a complete PNG container and reject incomplete or invalid chunks."""
    with path.open("rb") as stream:
        if stream.read(8) != b"\x89PNG\r\n\x1a\n":
            raise ValueError(f"Invalid PNG signature: {path.name}")
        size, data_seen = None, False
        while header := stream.read(8):
            if len(header) != 8:
                break
            length, kind = struct.unpack(">I4s", header)
            if length > 64 * 1024 * 1024:
                break
            payload, checksum = stream.read(length), stream.read(4)
            if len(payload) != length or len(checksum) != 4 or zlib.crc32(kind + payload) != int.from_bytes(checksum, "big"):
                break
            if size is None:
                if kind != b"IHDR" or length != 13:
                    break
                size = struct.unpack(">II", payload[:8])
            elif kind == b"IDAT" and length:
                data_seen = True
            elif kind == b"IEND" and not length and data_seen and not stream.read(1):
                return size
        raise ValueError(f"Incomplete or corrupt PNG: {path.name}")


def pdf_header(path):
    with path.open("rb") as stream:
        return stream.read(5) == b"%PDF-"


def pdf_text_bounds(pdf, wanted, tool):
    extractor = command([tool, "-enc", "UTF-8", "-bbox", pdf, "-"], 40)
    if extractor.returncode:
        return f"pdftotext bounding-box extraction failed: {diagnostic(extractor)}"
    try:
        root = ET.fromstring(extractor.stdout)
        pages = root.findall(".//{*}page")
        if len(pages) != wanted:
            return "PDF bounding-box extraction has the wrong page count"
        off_page = []
        for number, page in enumerate(pages, 1):
            w, h = float(page.attrib["width"]), float(page.attrib["height"])
            if any(not (-1 <= float(word.attrib["xMin"]) <= float(word.attrib["xMax"]) <= w + 1
                        and -1 <= float(word.attrib["yMin"]) <= float(word.attrib["yMax"]) <= h + 1)
                   for word in page.findall("{*}word")):
                off_page.append(number)
        if off_page:
            return f"PDF word bounds extend beyond the slide canvas on pages {off_page}"
    except (ET.ParseError, ValueError, KeyError) as exc:
        return f"PDF word bounds could not be checked: {exc}"
    return None


def verify_exports(pdf, pages, rows, size, tools, scene=None):
    details = {"pages": None, "checks": [], "check_origins": {}, "fonts": [], "image_counts": {}}

    def pass_check(name, origin):
        if name not in details["checks"]:
            details["checks"].append(name)
        origins = details["check_origins"].setdefault(name, [])
        if origin not in origins:
            origins.append(origin)
    errors = []
    if not pdf.is_file() or not pdf.stat().st_size:
        return details, ["Renderer did not create a PDF"]
    if not pdf_header(pdf):
        return details, ["Export is missing a PDF header"]
    wanted = len(rows)
    if scene is not None:
        sizes = inspect_pdf(pdf)
        details["pages"] = len(sizes)
        details["fonts"] = scene["fonts"]
        if len(sizes) == wanted == scene["pages"]:
            pass_check("PDF page count", "stdlib PDF page tree")
        else:
            errors.append(f"Standard-library PDF has {len(sizes)} pages, expected {wanted}")
        if all(abs(w - size[0]/PT) <= .01 and abs(h - size[1]/PT) <= .01 for w, h in sizes):
            pass_check("PDF page dimensions", "stdlib PDF media boxes")
        else:
            errors.append("Standard-library PDF page dimensions differ from the template")
        if scene["valid_text"] and not scene["missing_titles"]:
            pass_check("PDF page text and title anchors", "stdlib Unicode drawing runs")
        else:
            errors.append(f"PDF drawing runs include invalid characters or missing title anchors on {scene['missing_titles']}")
        if not scene["outside"]:
            pass_check("PDF text page boundaries", "stdlib transformed text bounds")
        else:
            errors.append(f"PDF text crosses the page canvas on {scene['outside']}")
    if tools["pdfinfo"]:
        info = command([tools["pdfinfo"], "-f", 1, "-l", wanted, pdf], 25)
        if info.returncode:
            errors.append(f"pdfinfo failed: {diagnostic(info)}")
        else:
            label = decode(info.stdout)
            match = re.search(r"^Pages:\s*(\d+)", label, re.M)
            details["pages"] = int(match[1]) if match else None
            if details["pages"] != wanted:
                errors.append(f"PDF has {details['pages']} pages, expected {wanted}")
            else:
                pass_check("PDF page count", "pdfinfo")
            dimensions = re.findall(r"^Page\s+(\d+)\s+size:\s*([\d.]+)\s+x\s+([\d.]+)\s+pts", label, re.M)
            rotations = re.findall(r"^Page\s+(\d+)\s+rot:\s*(-?\d+)", label, re.M)
            if (len(dimensions) == wanted and len(rotations) == wanted
                    and all(int(angle) % 360 == 0 for _, angle in rotations)
                    and all(abs(float(w) - size[0] / PT) <= 1 and abs(float(h) - size[1] / PT) <= 1
                            for _, w, h in dimensions)):
                pass_check("PDF page dimensions", "pdfinfo")
            else:
                errors.append("PDF page dimensions or rotation are absent or differ from the template")
    if tools["pdftotext"]:
        extractor = command([tools["pdftotext"], "-enc", "UTF-8", "-layout", pdf, "-"], 40)
        if extractor.returncode:
            errors.append(f"pdftotext failed: {diagnostic(extractor)}")
        else:
            raw = decode(extractor.stdout)
            if BANNED_CHARS.search(raw.replace("\f", "")) or PRIVATE_USE.search(raw):
                errors.append("Replacement character or unresolved glyph in exported PDF text")
            text_pages = raw.removesuffix("\f").split("\f")
            normalize = lambda text: "".join(c.casefold() for c in text if c.isalnum())
            bad_pages = []
            for number, (page, row) in enumerate(zip(text_pages, rows), 1):
                anchor = normalize(row.get("title", ""))[:28]
                if anchor and anchor not in normalize(page):
                    bad_pages.append(number)
            if len(text_pages) != wanted or bad_pages:
                errors.append(f"PDF text layer misses title anchors or pages: {bad_pages}")
            else:
                pass_check("PDF page text and title anchors", "pdftotext")
        outside = pdf_text_bounds(pdf, wanted, tools["pdftotext"])
        if outside:
            errors.append(outside)
        else:
            pass_check("PDF text page boundaries", "pdftotext")
    if pages is not None:
        if len(pages) != wanted:
            errors.append(f"PNG preview count {len(pages)} differs from slide count {wanted}")
        for expected, entry in enumerate(pages, 1):
            if int(entry.stem.rsplit("-", 1)[1]) != expected:
                errors.append(f"PNG page numbering is not contiguous: {entry.name}")
            try:
                w, h = preview_size(entry)
                if min(w, h) < 160 or abs(w * size[1] / (h * size[0]) - 1) > 0.02:
                    errors.append(f"PNG has wrong aspect ratio or low resolution: {entry.name}")
            except (ValueError, OSError) as exc:
                errors.append(str(exc))
        if len(pages) == wanted and not any("PNG" in e for e in errors):
            pass_check("PNG count, signature and dimensions", "stdlib PNG container")
    if tools.get("pdffonts"):
        fonts = command([tools["pdffonts"], pdf], 20)
        if fonts.returncode == 0:
            details["fonts"] = [line.split()[0] for line in decode(fonts.stdout).splitlines()[2:] if line.split()]
    if tools.get("pdfimages"):
        proc = command([tools["pdfimages"], "-list", pdf], 20)
        if proc.returncode == 0:
            for line in decode(proc.stdout).splitlines()[2:]:
                fields = line.split()
                if len(fields) > 3 and fields[0].isdigit() and fields[2] == "image":
                    details["image_counts"][fields[0]] = details["image_counts"].get(fields[0], 0) + 1
            for index, row in enumerate(rows, 1):
                raster = sum(item.get("asset_type") == "raster" for item in row.get("elements", []))
                if details["image_counts"].get(str(index), 0) < raster:
                    errors.append(f"PDF page {index} has fewer raster objects than its source slide")
            if not any("raster objects" in error for error in errors):
                pass_check("PDF raster object counts (lower-bound check)", "pdfimages")
    return details, errors


def office_pdf(renderer, deck, stage):
    home = stage / "home"
    home.mkdir()
    profile = (stage / "profile").resolve().as_uri()
    settings = 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
    environment = {**os.environ, "HOME": str(home), "XDG_CACHE_HOME": str(home / ".cache"),
                   "XDG_CONFIG_HOME": str(home / ".config")}
    result = command([renderer, f"-env:UserInstallation={profile}", "--headless", "--convert-to",
                      settings, "--outdir", stage, deck], 105, environment)
    pdf = stage / (deck.stem + ".pdf")
    if result.returncode or not pdf.is_file() or not pdf_header(pdf):
        raise ValueError(f"Office rendering failed (exit {result.returncode}): {diagnostic(result)}")
    return pdf


def rasterize(pdf, stage, wanted, tool):
    result = command([tool, "-png", "-r", 144, pdf, stage / "page"], 100)
    if result.returncode:
        raise ValueError(f"pdftoppm failed: {diagnostic(result)}")
    paths = sorted(stage.glob("page-*.png"), key=lambda item: int(item.stem.rsplit("-", 1)[1]))
    if len(paths) != wanted:
        raise ValueError(f"pdftoppm returned {len(paths)} of {wanted} pages")
    for path in paths:
        preview_size(path)
    return paths


def render(pptx, output, work, rows, size, pdf_name, font_data):
    tools = probe()
    renderer = tools["soffice"] or tools["libreoffice"]
    report = {"status": "failed", "backend": None, "tools": tools, "pdf": None, "previews": [],
              "pdf_pages": None, "checks": [], "check_origins": {}, "font_families": [],
              "pptx_sha256": fingerprint(pptx)["sha256"], "attempts": [], "limitations": []}
    output, work, pptx = Path(output), Path(work), Path(pptx).resolve()
    titles = [row.get("title", "") for row in rows]
    exceptions = (ValueError, OSError, UnicodeError, KeyError, BadZipFile, struct.error, ET.ParseError, zlib.error,
                  subprocess.TimeoutExpired)

    def attempt(backend, status, message=None):
        record = {"backend": backend, "status": status}
        if message:
            record["detail"] = BANNED_CHARS.sub("[invalid character]", str(message))
        report["attempts"].append(record)

    try:
        with tempfile.TemporaryDirectory(prefix="p02-render-", dir=work) as temporary:
            stage = Path(temporary)
            scene = None
            pdf_renderer = "stdlib_pptx_pdf"
            if renderer:
                native = stage / "native"
                native.mkdir()
                try:
                    pdf = office_pdf(renderer, pptx, native)
                    details, errors = verify_exports(pdf, None, rows, size, tools)
                    if errors or not (REQUIRED_CHECKS - {"PNG count, signature and dimensions"}).issubset(details["checks"]):
                        raise ValueError("; ".join(errors) or "Native export validation tools are unavailable")
                    pdf_renderer = "libreoffice"
                    attempt(pdf_renderer, "completed")
                except exceptions as exc:
                    attempt("libreoffice", "failed", exc)
            else:
                attempt("libreoffice", "unavailable", "soffice/libreoffice not on PATH")
            if pdf_renderer == "stdlib_pptx_pdf":
                pdf = stage / "export.pdf"
                scene = draw(pptx, pdf, expected_titles=titles)
                attempt(pdf_renderer, "completed")
                report["limitations"].append("The standard-library renderer approximates Office text metrics, supported effects and assigned font families.")
                report["limitations"].extend(scene["limitations"])

            pages = []
            png_renderer = "stdlib_png"
            if tools["pdftoppm"]:
                poppler = stage / "poppler"
                poppler.mkdir()
                try:
                    pages = rasterize(pdf, poppler, len(rows), tools["pdftoppm"])
                    png_renderer = "poppler"
                    attempt("poppler", "completed")
                except exceptions as exc:
                    attempt("poppler", "failed", exc)
            else:
                attempt("poppler", "unavailable", "pdftoppm not on PATH")
            if not pages:
                stock = stage / "stdlib"
                stock.mkdir()
                try:
                    png_scene = draw(pptx, None, stock, expected_titles=titles)
                    pages = png_scene["previews"]
                    report["limitations"].extend(png_scene["limitations"])
                    if pdf_renderer == "libreoffice":
                        report["limitations"].append("PNG pages draw the same PPTX independently of the Office PDF.")
                    attempt("stdlib_png", "completed")
                except exceptions as exc:
                    attempt("stdlib_png", "failed", exc)
            details, errors = verify_exports(pdf, pages, rows, size, tools, scene)
            errors.extend(problem for problem in report["limitations"] if problem.startswith((
                "Preview could not fully render ", "PNG preview could not draw ", "Preview omits a ")))
            if fingerprint(pptx)["sha256"] != report["pptx_sha256"]:
                raise ValueError("PPTX changed during export; discard the staged previews")
            if not pdf_header(pdf):
                raise ValueError("No valid PDF could be generated")
            report["backend"] = f"{pdf_renderer}+{png_renderer}"
            report.update({"pdf_pages": details["pages"], "checks": details["checks"],
                           "check_origins": details["check_origins"], "font_families": details["fonts"],
                           "image_counts": details["image_counts"], "limitations": list(dict.fromkeys(report["limitations"]))})
            destination = output / pdf_name
            publish_file(pdf, destination)
            report["pdf"] = {"path": destination.name, **fingerprint(destination)}
            if pages:
                directory = output / f"previews-{report['pptx_sha256'][:12]}"
                directory.mkdir(exist_ok=True)
                for index, page in enumerate(pages, 1):
                    dest = directory / f"slide-{index:03}.png"
                    publish_file(page, dest)
                    report["previews"].append({"path": dest.relative_to(output).as_posix(), **fingerprint(dest)})
            report["status"] = "partial" if errors else "verified"
            if font_data.get("missing"):
                report["limitations"].append("Expected but unavailable template fonts: " + ", ".join(font_data["missing"]))
    except exceptions as exc:
        report["status"] = "partial" if report["pdf"] else "failed"
        report["reason"] = BANNED_CHARS.sub("[invalid character]", str(exc))
        return report, [issue("render_failed", report["reason"])]
    return report, [issue("render_check_incomplete", problem) for problem in dict.fromkeys(errors)]
