"""Render a deck with an installed office suite and independently inspect its PDF."""

from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import monotonic
import xml.etree.ElementTree as ET


RENDER_TOOLS = ("soffice", "libreoffice", "pdfinfo", "pdftotext", "pdftoppm", "pdffonts")
PNG_HEADER = b"\x89PNG\r\n\x1a\n"


def _probe():
    paths = {name: shutil.which(name) for name in RENDER_TOOLS}
    if not (paths["soffice"] or paths["libreoffice"]):
        # The standard macOS installation does not always add its CLI to PATH.
        paths["soffice"] = shutil.which("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    return paths


def _run(args, deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        return None, "Render time budget expired"
    try:
        process = subprocess.run([str(arg) for arg in args], check=False, capture_output=True,
                                 timeout=remaining)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)
    if process.returncode:
        detail = (process.stderr or process.stdout).decode("utf-8", errors="backslashreplace")
        return None, f"exit {process.returncode}: " + " ".join(detail.split())[:500]
    return process.stdout, None


def _layout_bounds(pdf, executable, deadline, stage):
    output = stage / "bounds.html"
    _, error = _run([executable, "-bbox-layout", pdf, output], deadline)
    if error:
        return None, error
    try:
        root = ET.parse(output).getroot()
        violations = []
        for index, page in enumerate(root.findall(".//{*}page"), 1):
            width, height = (float(page.attrib[key]) for key in ("width", "height"))
            for word in page.findall(".//{*}word"):
                x1, y1, x2, y2 = (float(word.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))
                if min(x1, y1) < -1 or x2 > width + 1 or y2 > height + 1:
                    violations.append({"page": index, "bbox_pt": [x1, y1, x2, y2]})
        return violations, None
    except (ET.ParseError, OSError, KeyError, ValueError) as exc:
        return None, str(exc)


def render(pptx, outputdir, *, slide_count=None, timeout=120):
    """Return only artifacts from this invocation, with probe failures recorded."""
    deck = Path(pptx).resolve()
    output = Path(outputdir).resolve()
    tools = _probe()
    engine = tools["soffice"] or tools["libreoffice"]
    report = {"status": "skipped", "engine": engine, "tools": tools, "pdf": None,
              "pngs": [], "text": None, "page_count": None, "checks": {}, "uncertainty": []}

    def issue(code, message):
        report["uncertainty"].append({"status": "unverified_or_missing", "code": code,
                                      "message": message.replace("\ufffd", "[replacement]")})

    if not engine:
        issue("office_renderer_missing", "LibreOffice and soffice were unavailable for PDF and PNG rendering.")
        return report
    if not deck.is_file():
        report["status"] = "failed"
        issue("deck_missing", f"Deck not found at {deck}")
        return report
    output.mkdir(parents=True, exist_ok=True)
    deadline = monotonic() + timeout
    with tempfile.TemporaryDirectory(prefix=".p03-render-", dir=output) as temporary:
        stage = Path(temporary)
        profile = (stage / "profile").as_uri()
        _, error = _run([engine, f"-env:UserInstallation={profile}", "--headless", "--convert-to",
                         "pdf:impress_pdf_Export", "--outdir", stage, deck], deadline)
        pdf = stage / (deck.stem + ".pdf")
        valid_pdf = False
        if pdf.is_file():
            with pdf.open("rb") as handle:
                valid_pdf = handle.read(5) == b"%PDF-"
        if error or not valid_pdf:
            report["status"] = "failed"
            issue("office_conversion_failed", error or "Office returned without a valid PDF.")
            return report

        for name in ("pdfinfo", "pdftotext", "pdftoppm"):
            if not tools[name]:
                issue("pdf_tool_missing", f"{name} is unavailable.")
        if tools["pdfinfo"]:
            data, error = _run([tools["pdfinfo"], pdf], deadline)
            pages = re.search(rb"^Pages:\s*(\d+)\s*$", data or b"", re.MULTILINE)
            if pages:
                report["page_count"] = int(pages[1])
            if not pages or report["page_count"] <= 0:
                issue("pdfinfo_failed", error or "pdfinfo did not return a positive page count.")
            else:
                report["checks"]["expected_slide_count"] = slide_count
                report["checks"]["pdf_page_count_match"] = slide_count is None or report["page_count"] == slide_count
                if not report["checks"]["pdf_page_count_match"]:
                    issue("pdf_page_count_mismatch", f"Expected {slide_count} pages. Exported {report['page_count']}.")
        if tools["pdftotext"]:
            text = stage / "rendered_text.txt"
            _, error = _run([tools["pdftotext"], "-enc", "UTF-8", "-layout", pdf, text], deadline)
            if error or not text.is_file():
                issue("pdf_text_failed", error or "pdftotext returned without extracting text.")
            else:
                try:
                    extracted = text.read_text(encoding="utf-8")
                    if "\ufffd" in extracted:
                        raise ValueError("Extracted PDF text contains U+FFFD.")
                    report["checks"]["pdf_text_character_count"] = len(extracted)
                    report["checks"]["pdf_text_nonblank"] = bool(extracted.strip())
                    report["text"] = str(text.replace(output / text.name))
                    if not extracted.strip():
                        issue("pdf_text_empty", "No text was extractable from the rendered presentation.")
                except (UnicodeError, ValueError) as exc:
                    issue("pdf_text_encoding", str(exc))
            bounds, error = _layout_bounds(pdf, tools["pdftotext"], deadline, stage)
            if error:
                issue("pdf_text_bounds_unverified", error)
            else:
                report["checks"]["outside_pdf_page_bounds"] = bounds[:30]
                if bounds:
                    issue("pdf_outside_bounds", f"{len(bounds)} extracted words cross a PDF page boundary.")
        if tools["pdftoppm"]:
            _, error = _run([tools["pdftoppm"], "-r", "108", "-png", pdf, stage / "slide"], deadline)
            previews = sorted(stage.glob("slide-*.png"), key=lambda img: int(img.stem.split("-")[-1]))
            expected = report["page_count"] if report["page_count"] is not None else slide_count
            for index, preview in enumerate(previews, 1):
                with preview.open("rb") as handle:
                    valid_png = handle.read(8) == PNG_HEADER
                if not valid_png:
                    issue("invalid_png", f"Rasterized slide {index} has no PNG signature.")
                else:
                    destination = output / f"slide-{index:03d}.png"
                    report["pngs"].append(str(preview.replace(destination)))
            count = len(report["pngs"])
            report["checks"]["png_page_count_match"] = bool(count) and (expected is None or count == expected)
            if error or not report["checks"]["png_page_count_match"]:
                issue("png_render_incomplete", error or f"Rendered {count} PNG previews out of {expected} expected.")
        if tools["pdffonts"]:
            fonts, error = _run([tools["pdffonts"], pdf], deadline)
            if error:
                issue("pdf_fonts_unverified", error)
            else:
                lines = fonts.decode("utf-8", errors="backslashreplace").splitlines()
                report["checks"]["pdf_fonts"] = [line.split()[0] for line in lines[2:] if line.strip()]
        report["pdf"] = str(pdf.replace(output / "presentation.pdf"))
    report["status"] = "partial" if report["uncertainty"] else "complete"
    return report
