#!/usr/bin/env python3
"""Index the actual paper and optionally save a no-clobber partial result."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

CASE, TASK = Path("/input/case.json"), Path("/input/task.md")
WORK, OUT = Path("/app/work"), Path("/app/output")
SUFFIXES = {".pdf", ".md", ".txt", ".json", ".xml"}
MATERIALS = {
    "material", "materials", "paper", "papers", "pdf", "pdfs", "document", "documents",
    "files", "attachments", "source", "sources", "assets", "input_files", "input_artifacts", "artifacts",
}
LOCATORS = ("path", "local_path", "mount_path", "file_path", "filepath", "absolute_path",
            "relative_path", "pdf_path", "pdf_paths", "material_path", "input_path", "input_file", "file", "uri", "url")
SKIP = {"output_contract", "rubric", "examples", "example", "expected_output"}
BASIC_HEADINGS = re.compile(
    r"abstract|highlights|introduction|background|related work|materials and methods|"
    r"methodology|methods?|materials|experimental (?:setup|dataset)|study design|experiments?|evaluation|"
    r"results?(?: and discussion)?|discussion|limitations|conclusions?|references|"
    r"acknowledg(?:e)?ments?|supplementary materials?|appendix(?: [A-Z])?|"
    r"摘要|引言|背景|相关工作|材料与方法|方法|实验|结果(?:与讨论)?|讨论|局限(?:性)?|结论|参考文献|致谢|附录",
    re.I,
)
NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2}){0,5}|[IVX]{1,5}\.|[A-Z]\.)(?:[.)、])?(\s+)(.+)$")
CAPTION = re.compile(r"^(?:(fig(?:ure)?\.?|table|eq(?:uation)?\.?|图|表|公式)\s*"
                     r"([A-Z]?\d+(?:[.\-]\d+)*[a-z]?))(?:[.：:)\s]|$)", re.I)
NUMBERS = re.compile(r"(?<![\w.])[+−-]?\d+(?:[.,]\d+)*(?:\s*(?:%|‰|°C|ms|μm|mg|kg|Hz))?")
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/\w]+", re.I)
ARXIV = re.compile(r"\barXiv:\s*([\w./-]+)", re.I)


def read_json(path):
    def unique(pairs):
        seen = {}
        for key, value in pairs:
            if key in seen:
                raise ValueError(f"duplicate JSON key {key!r}")
            seen[key] = value
        return seen

    def finite(raw):
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {raw}")
        return value

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=finite, parse_float=finite)
    json.dumps(data, ensure_ascii=False).encode("utf-8")
    return data


def write_json(path, value, keep_existing=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, encoding="utf-8", mode="w", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.close()
            if keep_existing:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    return
            else:
                temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def issue(code, detail, **where):
    return {"code": code, "detail": detail, **where}


def paper_paths(case, root, excluded, inputs):
    def locations(value, active=False, explicit=False, source_id=None):
        if isinstance(value, dict):
            if active:
                source_id = value.get("source_id") or value.get("id") or source_id
                for key in LOCATORS:
                    if isinstance(value.get(key), (str, list)):
                        yield from locations(value[key], True, True, source_id)
                        return
                for key in ("filename", "file_name", "name"):
                    name = value.get(key)
                    if isinstance(name, str) and Path(name).suffix.lower() in SUFFIXES:
                        yield name, source_id
                        return
            for key, item in value.items():
                if key not in SKIP:
                    yield from locations(item, active or key in MATERIALS or key in LOCATORS,
                                         key in LOCATORS, source_id)
        elif isinstance(value, list):
            for item in value:
                yield from locations(item, active, explicit, source_id)
        elif active and isinstance(value, str) and (explicit or "/" in value or Path(value).suffix.lower() in SUFFIXES):
            yield value, source_id
    declared = [(value, None) for value in inputs] if inputs else list(locations(case))
    if not declared:
        declared = [(str(file), None) for file in sorted(root.rglob("*")) if file.is_file()
                    and file.suffix.lower() in SUFFIXES and not file.name.startswith(".")
                    and not any(p == file.resolve() or p in file.resolve().parents for p in excluded)]
    found, problems = {}, []
    for raw, source_id in declared:
        try:
            uri = urlsplit(raw) if raw.startswith("file:") or "://" in raw else None
            if uri and (uri.scheme != "file" or uri.netloc not in ("", "localhost")
                        or uri.query or uri.fragment):
                raise ValueError("locator is not a local file URI")
            path = (root / Path(unquote(uri.path) if uri else raw)).resolve()
            if not path.is_file() or path in excluded:
                raise ValueError("file is missing at the exact path")
            if path.suffix.lower() not in SUFFIXES:
                raise ValueError("unsupported material format")
            found.setdefault(path, source_id)
        except (OSError, RuntimeError, ValueError) as exc:
            problems.append(issue("MATERIAL_UNAVAILABLE", str(exc), locator=raw))
    if not found and not problems:
        problems.append(issue("MATERIAL_NOT_FOUND", "No supported material in the case input directory"))
    return found, problems


class Paper:
    def __init__(self, source, problems):
        self.source, self.problems = source, problems
        self.sections, self.paragraphs, self.clues = [], [], []
        self.parents = []

    def warn(self, code, detail, **where):
        self.problems.append(issue(code, detail, source_id=self.source["source_id"], **where))

    def heading(self, title, level, anchor):
        while self.parents and self.parents[-1]["level"] >= level:
            self.parents.pop()
        section = {"id": f"s{len(self.sections) + 1:03d}", "title": title, "level": level,
                   "parent_id": self.parents[-1]["id"] if self.parents else None, "anchor": anchor}
        self.sections.append(section)
        self.parents.append(section)

    def paragraph(self, text, anchor, caption=False):
        text = " ".join(text.split())
        if not text:
            return
        section = self.parents[-1] if self.parents else {}
        self.paragraphs.append({"text": text, "section_id": section.get("id"), "anchor": anchor})
        caption = caption or CAPTION.match(text)
        numbers = [m.group() for m in NUMBERS.finditer(text)][:12]
        if caption or numbers:
            self.clues.append({"section_id": section.get("id"), "anchor": anchor,
                               "caption": text if caption else None, "number_tokens": numbers})

    def text_sections(self, text, page=None, markdown=False):
        pending = []
        first_line, paragraph = 0, 0
        fence = None

        def flush(end):
            nonlocal paragraph
            if pending:
                paragraph += 1
                anchor = {"page": page, "paragraph": paragraph} if page is not None else {
                    "line_start": first_line, "line_end": end}
                self.paragraph(" ".join(pending), anchor)
                pending.clear()

        for num, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            marker = re.match(r"^(`{3,}|~{3,})(.*)$", line) if markdown else None
            if marker:
                run, tail = marker.groups()
                if fence is None:
                    fence = run
                elif run.startswith(fence) and not tail.strip():
                    fence = None
                flush(num - 1)
                continue
            header = re.match(r"^(#{1,6})\s+(.+?)(?:\s+#+)?$", line) if markdown else None
            numbered = NUMBERED.fullmatch(line)
            anchor = {"page": page, "line_on_page": num} if page is not None else {"line": num}
            title, level = "", 1
            if not fence and header:
                title, level = header[2], len(header[1])
            elif not fence and not markdown and BASIC_HEADINGS.fullmatch(line):
                title = line
            elif not fence and not markdown and numbered and len(line) <= 100:
                number, gap, name = numbered.groups()
                references = self.parents and self.parents[-1]["title"].casefold() in {"references", "参考文献"}
                boundary = not pending or len(gap) >= 2 or BASIC_HEADINGS.fullmatch(name)
                if boundary and (not references or number[0].isalpha()) and name[0].isalpha() and (
                        not name[0].islower() and not name.endswith((".", "。", ";", ":")) and not CAPTION.match(line)):
                    title, level = line, number.rstrip(".").count(".") + 1
            if title:
                flush(num - 1)
                self.heading(title, level, anchor)
            elif not line:
                flush(num - 1)
            else:
                if CAPTION.match(line):
                    flush(num - 1)
                if not pending:
                    first_line = num
                pending.append(line)
        flush(len(text.splitlines()))

    def json_sections(self, data, pointer="", level=0, section=False):
        if isinstance(data, list):
            for index, item in enumerate(data):
                self.json_sections(item, f"{pointer}/{index}", level, section)
        elif isinstance(data, dict):
            previous = self.parents[:]
            title_key = next((k for k in ("heading", "title", "section_title")
                              if isinstance(data.get(k), str) and data[k].strip()), None)
            if title_key and section:
                self.heading(data[title_key], level, {"pointer": f"{pointer}/{title_key}"})
            for key, value in data.items():
                path = pointer + "/" + key.replace("~", "~0").replace("/", "~1")
                if key in {"sections", "subsections", "children"}:
                    self.json_sections(value, path, level + 1, section=True)
                elif key == "abstract" and isinstance(value, str) and value.strip():
                    saved = self.parents[:]
                    self.heading("Abstract", max(1, level + 1), {"pointer": path})
                    self.paragraph(value, {"pointer": path})
                    self.parents = saved
                elif key not in {"id", "paragraph_id", "source_id"} and (key != title_key or not section):
                    if key in {"text", "content", "body", "paragraph", "caption"} and isinstance(value, str):
                        anchor = {"pointer": path}
                        if data.get("paragraph_id") or data.get("id"):
                            anchor["native_id"] = data.get("paragraph_id") or data["id"]
                        self.paragraph(value, anchor, caption=key == "caption")
                    else:
                        self.json_sections(value, path, level)
            self.parents = previous
        elif isinstance(data, (str, int, float)) and not isinstance(data, bool):
            self.paragraph(str(data), {"pointer": pointer})

    def xml_sections(self, root):
        def visit(node, path, level):
            name = node.tag.rsplit("}", 1)[-1]
            native_id = node.get("id") or node.get("{http://www.w3.org/XML/1998/namespace}id")
            anchor = {"xml_path": path, **({"native_id": native_id} if native_id else {})}
            saved = self.parents[:]
            if name in {"sec", "section", "abstract", "app"}:
                title = next((child for child in node if child.tag.rsplit("}", 1)[-1] == "title"), None)
                if title is not None:
                    title_anchor = {"xml_path": path + "/title[1]"}
                    if native_id:
                        title_anchor["native_id"] = native_id
                    self.heading("".join(title.itertext()).strip(), level, title_anchor)
                elif name == "abstract":
                    self.heading("Abstract", level, anchor)
                level += 1
            if name in {"p", "paragraph", "caption", "table-wrap", "disp-formula"} or not len(node):
                if name != "title":
                    self.paragraph(" ".join(node.itertext()), anchor,
                                   caption=name in {"caption", "table-wrap", "disp-formula"})
                self.parents = saved
                return
            counts = {}
            for child in node:
                tag = child.tag.rsplit("}", 1)[-1]
                counts[tag] = counts.get(tag, 0) + 1
                visit(child, f"{path}/{tag}[{counts[tag]}]", level)
            self.parents = saved

        visit(root, f"/{root.tag.rsplit('}', 1)[-1]}[1]", 1)

    def run(self, path):
        suffix = path.suffix.lower()
        try:
            if suffix == ".pdf":
                extracted = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                                           capture_output=True, check=True, timeout=90)
                pages = extracted.stdout.decode("utf-8").split("\f")
                if pages and not pages[-1]:
                    pages.pop()
                self.source["page_count"] = len(pages)
                for page, text in enumerate(pages, 1):
                    if not text.strip():
                        self.warn("PDF_PAGE_NO_TEXT", "Inspect the page image or use available OCR", page=page)
                    self.text_sections(text, page=page)
            elif suffix == ".json":
                self.json_sections(read_json(path))
            elif suffix == ".xml":
                self.xml_sections(ET.parse(path).getroot())
            else:
                self.text_sections(path.read_text(encoding="utf-8-sig"), markdown=suffix == ".md")
        except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
            detail = getattr(exc, "stderr", None) or str(exc)
            if isinstance(detail, bytes):
                detail = detail.decode("utf-8", errors="replace").strip()
            self.warn("PDF_TOOL_UNAVAILABLE" if isinstance(exc, FileNotFoundError) and suffix == ".pdf"
                      else "MATERIAL_PARSE_FAILED", detail)
        front = " ".join(item["text"] for item in self.paragraphs[:12])[:5000]
        self.source["identity_hints"] = {
            "doi": list(dict.fromkeys(m.group().rstrip(".);,") for m in DOI.finditer(front))),
            "arxiv": list(dict.fromkeys(m[1].rstrip(".;,") for m in ARXIV.finditer(front)))}
        if not self.sections:
            self.warn("NO_SECTIONS_INDEXED", "Recover actual headings from the source or use its native layout")
        if not self.paragraphs:
            self.warn("NO_TEXT_INDEXED", "Review access, encoding and page images")
        if suffix == ".pdf" and self.paragraphs:
            self.warn("PDF_LAYOUT_REVIEW", "Verify headings, reading order, captions and numbers on rendered pages")
        return {"source_id": self.source["source_id"], "sections": self.sections,
                "paragraphs": self.paragraphs, "clues": self.clues}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--input", action="append", default=[], help="Exact local paper path, repeatable")
    parser.add_argument("--case-id", help="Standalone case ID, defaults to local-input")
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--out-dir", type=Path, default=OUT)
    parser.add_argument("--init-checkpoint", action="store_true")
    args = parser.parse_args()
    try:
        case_path = args.case_json or (None if args.input else CASE)
        task_path = args.task_md or (case_path.with_name(TASK.name) if case_path else None)
        case = read_json(case_path) if case_path else {}
        case_id = case.get("case_id") if case_path and isinstance(case, dict) else args.case_id or "local-input"
        if case_path and (not isinstance(case, dict) or "case_id" not in case or case_id in (None, "")):
            raise ValueError("case.json requires a nonempty case_id")
        if task_path:
            task_path.read_text(encoding="utf-8-sig")
        root = case_path.resolve().parent if case_path and not args.input else Path.cwd()
        excluded = {p.resolve() for p in (case_path, task_path) if p}
        excluded.update(p.resolve() for p in (args.work_dir, args.out_dir) if p.resolve() != root)
        paths, problems = paper_paths(case, root, excluded, args.input)
        sources, papers = [], []
        used = set()
        for index, (path, declared_id) in enumerate(paths.items(), 1):
            source_id = declared_id if isinstance(declared_id, str) and re.fullmatch(r"[\w.-]+", declared_id) else ""
            if not source_id or source_id in used:
                source_id = f"S{index}"
                while source_id in used:
                    source_id += "_"
            try:
                digest, size = hashlib.sha256(), 0
                with path.open("rb") as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(block)
                        size += len(block)
            except OSError as exc:
                problems.append(issue("MATERIAL_UNAVAILABLE", str(exc), locator=str(path)))
                continue
            used.add(source_id)
            sources.append({"source_id": source_id, "path": str(path), "bytes": size, "sha256": digest.hexdigest()})
        if args.init_checkpoint:
            write_json(args.out_dir / "result.json", {
                "case_id": case_id, "status": "partial", "sources": sources,
                "uncertainty": ["Evidence and editable notes are pending review.", *problems],
                "change_records": ["Initialized a source-inventory checkpoint."],
            }, keep_existing=True)
        for source in sources:
            papers.append(Paper(source, problems).run(Path(source["path"])))
        write_json(args.work_dir / "paper_skeleton.json", {
            "case_id": case_id, "case_path": str(case_path.resolve()) if case_path else None,
            "sources": sources, "papers": papers, "issues": problems,
        })
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Indexing failed: {exc}", file=sys.stderr)
        return 1
    print(f"Indexed {len(papers)} source(s), {sum(len(p['sections']) for p in papers)} section(s), "
          f"{sum(len(p['paragraphs']) for p in papers)} paragraph(s), {len(problems)} diagnostic(s).")
    return 0

if __name__ == "__main__":
    sys.exit(main())
