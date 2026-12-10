"""Probe optional native CLI tools and validate real Office-to-PDF/PNG exports."""

import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
from xml.etree import ElementTree as ET
import zlib

from casework import BANNED_CHARS, PRIVATE_USE, fingerprint, issue
from opc import NS, PT, theme_info


TOOLS = ("soffice", "libreoffice", "pdftoppm", "pdfinfo", "pdftotext", "pdffonts", "pdfimages", "fc-list")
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


def verify_exports(pdf, pages, rows, size, tools):
    details = {"pages": None, "checks": [], "fonts": [], "image_counts": {}}
    errors = []
    if not pdf.is_file() or not pdf.stat().st_size:
        return details, ["Office renderer did not create a PDF"]
    if not pdf_header(pdf):
        return details, ["Export is missing a PDF header"]
    wanted = len(rows)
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
                details["checks"].append("PDF page count")
            dimensions = re.findall(r"^Page\s+(\d+)\s+size:\s*([\d.]+)\s+x\s+([\d.]+)\s+pts", label, re.M)
            rotations = re.findall(r"^Page\s+(\d+)\s+rot:\s*(-?\d+)", label, re.M)
            if (len(dimensions) == wanted and len(rotations) == wanted
                    and all(int(angle) % 360 == 0 for _, angle in rotations)
                    and all(abs(float(w) - size[0] / PT) <= 1 and abs(float(h) - size[1] / PT) <= 1
                            for _, w, h in dimensions)):
                details["checks"].append("PDF page dimensions")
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
                details["checks"].append("PDF page text and title anchors")
        outside = pdf_text_bounds(pdf, wanted, tools["pdftotext"])
        if outside:
            errors.append(outside)
        else:
            details["checks"].append("PDF text page boundaries")
    if tools["pdftoppm"]:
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
            details["checks"].append("PNG count, signature and dimensions")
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
                details["checks"].append("PDF raster object counts (lower-bound check)")
    return details, errors


def render(pptx, output, work, rows, size, pdf_name, font_data):
    tools = probe()
    renderer = tools["soffice"] or tools["libreoffice"]
    missing = [key for key in ("pdfinfo", "pdftoppm", "pdftotext") if not tools[key]]
    report = {"status": "unavailable", "tools": tools, "pdf": None, "previews": [],
              "pdf_pages": None, "checks": [], "font_families": [], "pptx_sha256": fingerprint(pptx)["sha256"],
              "limitations": ["Text clipping within shapes, font identity and vector fidelity still require visual review."]}
    if not renderer:
        report["reason"] = "Cannot render PPTX: soffice/libreoffice was not found on PATH"
        return report, [issue("render_unavailable", report["reason"])]
    problems = []
    output, work = Path(output), Path(work)
    try:
        with tempfile.TemporaryDirectory(prefix="p02-render-", dir=work) as temporary:
            stage = Path(temporary)
            profile = (stage / "profile").resolve().as_uri()
            process = command([renderer, f"-env:UserInstallation={profile}", "--headless", "--convert-to",
                               "pdf:impress_pdf_Export", "--outdir", stage, pptx], 125)
            pdf = stage / (pptx.stem + ".pdf")
            if process.returncode or not pdf.is_file() or not pdf.stat().st_size:
                raise ValueError(f"Office rendering failed (exit {process.returncode}): {diagnostic(process)}")
            pages = []
            if tools["pdftoppm"]:
                proc = command([tools["pdftoppm"], "-r", "108", "-png", pdf, stage / "page"], 105)
                if proc.returncode:
                    problems.append(f"pdftoppm failed: {diagnostic(proc)}")
                pages = sorted(stage.glob("page-*.png"), key=lambda item: int(item.stem.rsplit("-", 1)[1]))
            details, errors = verify_exports(pdf, pages, rows, size, tools)
            if not details["checks"] and errors and "header" in errors[0]:
                raise ValueError(errors[0])
            problems.extend(errors)
            if missing:
                problems.append("Missing export verification tools: " + ", ".join(missing))
            if "PDF page count" not in details["checks"] and tools["pdfinfo"]:
                problems.append("Native PDF page count is unverified")
            if not pages and tools["pdftoppm"]:
                problems.append("No actual PNG previews were created")
            if fingerprint(pptx)["sha256"] != report["pptx_sha256"]:
                raise ValueError("PPTX changed during export; discard the staged previews")
            destination = output / pdf_name
            publish_file(pdf, destination)
            report["pdf"] = {"path": destination.name, **fingerprint(destination)}
            directory = output / f"previews-{report['pptx_sha256'][:12]}"
            if pages:
                directory.mkdir(exist_ok=True)
            for index, page in enumerate(pages, 1):
                dest = directory / f"slide-{index:03}.png"
                publish_file(page, dest)
                report["previews"].append({"path": dest.relative_to(output).as_posix(), **fingerprint(dest)})
            report.update({"status": "partial" if problems else "verified", "pdf_pages": details["pages"],
                           "checks": details["checks"], "font_families": details["fonts"], "image_counts": details["image_counts"]})
    except (ValueError, OSError, UnicodeError, subprocess.TimeoutExpired) as exc:
        report["status"] = "failed"
        report["reason"] = str(exc)
        return report, [issue("render_failed", str(exc))]
    warnings = [issue("render_check_incomplete", problem) for problem in dict.fromkeys(problems)]
    if font_data.get("missing") and report["font_families"]:
        warnings.append(issue("font_substitution_possible", "PDF font names are recorded for comparison with missing target fonts",
                              pdf_fonts=report["font_families"]))
    return report, warnings

