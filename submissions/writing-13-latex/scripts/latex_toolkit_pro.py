#!/usr/bin/env python3
"""Build LaTeX in a fresh workspace and record diagnostics and Poppler evidence."""
import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile, mkdtemp
from xml.etree import ElementTree

sys.dont_write_bytecode = True
from verify_latex_pro import GARBLED, INCLUDE, fingerprint, input_path, read_json, strip_tex, write_json, write_text

ENGINES = ("pdflatex", "xelatex", "lualatex", "tectonic")
TOOLS = ENGINES + ("latexmk", "bibtex", "biber", "kpsewhich", "fc-list", "pdfinfo", "pdftotext", "pdftohtml", "pdftoppm")
DEPS = {"documentclass": ".cls", "LoadClass": ".cls", "usepackage": ".sty", "RequirePackage": ".sty",
        "bibliography": ".bib", "addbibresource": ".bib", "bibliographystyle": ".bst", "includegraphics": ""}
DECL = re.compile(r"\\(" + "|".join(DEPS) + r")\*?\s*(?:\[([^\]]*)\]\s*)?\{([^{}#\\]+)\}")
AUX = {".aux", ".toc", ".out", ".lof", ".lot", ".bcf", ".nav", ".snm"}
GENERATED = AUX | {".log", ".blg", ".fls", ".fdb_latexmk", ".run.xml", ".synctex.gz", ".xdv", ".dvi", ".pyc"}
TEX_SOURCE = {".tex", ".cls", ".sty", ".cfg", ".def", ".ltx"}
RULES = (
    ("missing_cls", r"(?:file.+not found|could not open|couldn't find|cannot find|can't find).*\.cls|\.cls.*not found"),
    ("missing_package", r"(?:file.+not found|could not open|couldn't find|cannot find|can't find).*\.(?:sty|def|fd|clo)|\.(?:sty|def|fd|clo).*not found"),
    ("missing_font", r"font.+(?:not found|cannot be found|not loadable|couldn't be created)|fontspec Error: The font|Could not locate a virtual/physical font|metric \(TFM\) file not found"),
    ("package_conflict", r"option clash for package|command .+ already defined|package .+ incompatible"),
    ("environment_mismatch", r"\\begin\{[^}]+\}.*ended by|Environment .+ undefined|Extra alignment tab|Misplaced alignment tab"),
    ("undefined_control_sequence", r"Undefined control sequence"),
    ("bibliography_error", r"I couldn't open (?:database|style|auxiliary) file|I found no \\bib(?:data|style)|Repeated entry|Duplicate entry|\bERROR\s+-"),
    ("missing_input", r"File .+ not found|I can't find file|couldn't find (?:the )?(?:input|file)"),
    ("undefined_citation", r"Citation .+ undefined|There were undefined citations|I didn't find a database entry"),
    ("undefined_reference", r"Reference .+ undefined|There were undefined references"),
    ("overfull_hbox", r"Overfull \\hbox"),
    ("overfull_vbox", r"Overfull \\vbox"),
    ("rerun_needed", r"Rerun to get|Label\(s\) may have changed|(?:re\)?run|rerun) (?:LaTeX|Biber|BibTeX)|still seems to need another pass"),
    ("tex_error", r"^!|LaTeX Error:|^Emergency stop|^error:|TeX capacity exceeded"),
)
FIXES = {
    "missing_cls": "Recover the exact class and confirm its filename, version and search root.",
    "missing_package": "Check the first loader and restore the matching package or template dependency.",
    "missing_font": "Confirm the real font family or file, engine and permitted fallback.",
    "package_conflict": "Find the first loader and pass compatible options before it.",
    "environment_mismatch": "Check the opening environment and alignment before the reported token.",
    "undefined_control_sequence": "Find the failing token and its definition before editing downstream lines.",
    "undefined_citation": "Match the key to the supplied bibliography and rerun the required backend.",
    "undefined_reference": "Check the label, counter and exact reference, then rerun TeX.",
    "overfull_hbox": "Reflow in the current linewidth and inspect the affected PDF page.",
    "rerun_needed": "Compare auxiliary state across passes and identify the changing declaration.",
}
LOC = re.compile(r"^(?:error:\s*|warning:\s*)?(.+?\.(?:tex|sty|cls|bib|bbl|bst|def|fd|aux)):(\d+):\s*", re.I)
SHORT_LOC = re.compile(r"^(?:error|warning):\s+([^:]+):(\d+):\s*", re.I)
OPEN = re.compile(r"\((?:\"([^\"]+\.(?:tex|sty|cls|bbl|def|fd))\"|([^()\s]+\.(?:tex|sty|cls|bbl|def|fd)))(?=[\s)]|$)", re.I)
UNSTABLE = {"undefined_citation", "undefined_reference", "rerun_needed"}

def run(command, cwd, seconds, env=None):
    with subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as process:
        try:
            raw, _ = process.communicate(timeout=max(0.01, seconds))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raw, _ = process.communicate()
            return 124, raw.decode("utf-8", "replace") + "\nCommand timed out."
        return process.returncode, raw.decode("utf-8", "replace")
def diagnose(text, main, log):
    pending, opened, depth = None, [], 0
    for index, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if re.match(r"^\\\w+.*\.\.\.", line):
            continue
        loc = LOC.match(line) or SHORT_LOC.match(line)
        message = line[loc.end():] if loc else line
        if pending and pending["line"] is None:
            context = re.search(r"line (\d+) of file (.+\.(?:bib|bst|aux))", line) or re.match(r"l\.(\d+)\b", line)
            if context:
                pending["line"] = int(context[1])
                if context.lastindex == 2:
                    pending.update(file=context[2], location="explicit")
        # Only lines containing a file opening or closing marker affect the inferred file stack.
        files = {m.start(): m[1] or m[2] for m in OPEN.finditer(line)}
        if files or line.startswith(")"):
            for token in re.finditer(r"[()]", line):
                if token[0] == "(":
                    depth += 1
                    if token.start() in files:
                        opened.append((depth, files[token.start()]))
                else:
                    if opened and opened[-1][0] == depth:
                        opened.pop()
                    depth = max(0, depth - 1)
        category = next((k for k, pattern in RULES if re.search(pattern, message, re.I)), None)
        if category:
            number = re.search(r"\b(?:on input line|at lines?|on line|line)\s+(\d+)", message)
            file = loc[1] if loc else opened[-1][1] if opened else main
            pending = {"category": category, "file": file.removeprefix("./"), "line": int(loc[2] if loc else number[1]) if loc or number else None,
                       "location": "explicit" if loc else "log_context" if opened else "main_hint", "message": message[:640],
                       "log": log, "log_line": index}
            yield pending
def aggregate(events):
    grouped = {}
    priority = {category: i for i, (category, _) in enumerate(RULES)}
    for item in events:
        category = item["category"]
        message = re.sub(r"^(?:!\s*|error:\s*|warning:\s*|\w+(?: \w+)? Warning:\s*)+|[.\s]+$", "", item["message"], flags=re.I)
        key = category, item["file"], item["line"], message
        evidence = {"log": item["log"], "line": item["log_line"]}
        if key not in grouped:
            grouped[key] = {**item, "suggestion": FIXES.get(category, "Inspect the native log around this evidence and check the corresponding source."), "occurrences": 0, "evidence": []}
        row = grouped[key]
        row["occurrences"] += 1
        if len(row["evidence"]) < 8:
            row["evidence"].append(evidence)
    ordered = sorted(grouped.values(), key=lambda item: priority[item["category"]])
    for row in ordered:
        if row["category"] in {"tex_error", "undefined_control_sequence"} and row["line"] is not None:
            related = next((r for r in ordered if priority[r["category"]] < priority["undefined_control_sequence"]
                            and r["log"] == row["log"] and r["file"] == row["file"] and r["line"] is not None
                            and 0 <= row["line"] - r["line"] <= 4 and 0 < row["log_line"] - r["log_line"] <= 18), None)
            if related:
                row["possible_cascade_from"] = {"category": related["category"], "line": related["line"]}
    return ordered

def inspect(root, main, host=None):
    texts, edges, seen = {}, [], set()
    queue = [p for p in (host, main) if p]
    while queue:
        path = queue.pop()
        if path in seen:
            continue
        seen.add(path)
        if path != host and path.suffix.lower() not in TEX_SOURCE:
            continue
        text = texts[path] = strip_tex(path.read_text(encoding="utf-8-sig"))
        graphics = re.search(r"\\graphicspath\s*\{((?:\{[^{}]+\}\s*)+)\}", text)
        for match in sorted([*INCLUDE.finditer(text), *DECL.finditer(text)], key=lambda m: m.start()):
            directive, targets = ("input", match[1] or match[2]) if match.re is INCLUDE else (match[1], match[3])
            for name in map(str.strip, targets.split(",") if directive != "input" else [targets]):
                ext = DEPS.get(directive, "")
                literal = name if name.endswith(ext) else name + ext
                choices = [literal]
                if directive == "includegraphics":
                    prefixes = [""] + (re.findall(r"\{([^{}]+)\}", graphics[1]) if graphics else [])
                    choices = [str(Path(base) / (literal + suf)) for base in prefixes
                               for suf in ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps")]
                found = next((p for c in choices if (p := input_path(root, path.parent, c))), None)
                edges.append({"kind": directive, "from": str(path.relative_to(root)) if path.is_relative_to(root) else path.name,
                              "line": text.count(chr(10), 0, match.start()) + 1, "target": literal,
                              "local": str(found.relative_to(root)) if found else None})
                if found:
                    queue.append(found)
    return texts, edges, seen

def source_files(root, build_root):
    for directory, dirs, files in os.walk(root):
        folder = Path(directory)
        dirs[:] = [name for name in dirs if not name.startswith(".") and folder / name != build_root]
        yield from (folder / name for name in files if not name.startswith(".") and not (folder / name).is_symlink())
def select(args, build_root):
    source = (args.source or args.case_json.parent).resolve()
    if not source.exists():
        raise ValueError("The source does not exist.")
    root = source if source.is_dir() else source.parent
    if args.main_tex or source.is_file():
        main = (root / args.main_tex).resolve() if args.main_tex else source
        if not main.is_relative_to(root) or not main.is_file() or main.suffix.lower() != ".tex":
            raise ValueError("Select an existing .tex entry within the source root.")
        return root, main, source.is_dir()
    candidates = sorted(p for p in source_files(root, build_root) if p.suffix.lower() == ".tex")
    texts = {p: strip_tex(p.read_text(encoding="utf-8-sig")) for p in candidates}
    mains = [p for p, text in texts.items() if re.search(r"\\documentclass\b", text)]
    children = {input_path(root, p.parent, m[1] or m[2]) for p, text in texts.items() for m in INCLUDE.finditer(text)}
    entries = mains or [p for p in candidates if p not in children]
    if len(entries) != 1:
        raise ValueError("Select --main-tex explicitly. Candidate entries: " + ", ".join(str(p.relative_to(root)) for p in entries or candidates))
    return root, entries[0], True
def wrap(args, project, main, text, name, standalone):
    if standalone:
        return main, None
    if re.search(r"[{}%#\\~^\n]", name):
        raise ValueError("The fragment filename contains TeX-special characters. Stage it with a simple name.")
    mode = args.fragment_mode
    if mode == "auto":
        bare = re.sub(r"\\begin\{.*?\}.*?\\end\{.*?\}", "", text, flags=re.S)
        mode = "body"
        if re.search(r"(?m)^\s*[^&\n]{0,80}&\s*[=<>]", bare) and "$" not in bare:
            mode = "align"
        elif re.match(r"\s*(?:\\begin\s*\{(?:aligned|split|cases)|\\(?:frac|sqrt|sum|int|dfrac)\b|\w\s*[=<>])", text):
            mode = "math"
    preamble = args.host_preamble.read_text(encoding="utf-8-sig") if args.host_preamble else ""
    packages = {"amsmath": r"\\(?:dfrac|tfrac|text|eqref|operatorname)\b|\\begin\s*\{(?:align|gather|split|multline|cases|equation\*)",
                "booktabs": r"\\(?:toprule|midrule|bottomrule|cmidrule)\b", "tabularx": r"\\begin\{tabularx\}",
                "longtable": r"\\begin\{longtable\}", "threeparttable": r"\\begin\{threeparttable\}",
                "siunitx": r"\\(?:qty|num|SI|si|unit|sisetup)\b|S\[table-format", "graphicx": r"\\(?:includegraphics|resizebox)\b"}
    loaded = {name.strip() for match in DECL.finditer(strip_tex(preamble)) if match[1] == "usepackage"
              for name in match[3].split(",")}
    for package, pattern in packages.items():
        if package not in loaded and (re.search(pattern, text) or package == "amsmath" and mode == "align"):
            preamble += "\n\\usepackage{" + package + "}"
    if not re.search(r"\\documentclass\b", strip_tex(preamble)):
        preamble = "\\documentclass{article}\n" + preamble
    fragment = "\\input{" + name + "}"
    if mode != "body":
        begin, end = ("\\begin{align*}", "\\end{align*}") if mode == "align" else ("\\[", "\\]")
        fragment = "\n".join((begin, fragment, end))
    with NamedTemporaryFile(mode="w", encoding="utf-8", prefix="w13-host-", suffix=".tex", dir=project, delete=False) as stream:
        stream.write(preamble + "\n\\begin{document}\n" + fragment + "\n\\end{document}\n")
        return Path(stream.name), mode
def build(args, cwd, entry, text, manifest, run_dir, tools):
    engine = args.engine
    if not engine:
        magic = re.search(r"(?im)^\s*%\s*!TEX\s+program\s*=\s*(pdflatex|xelatex|lualatex|tectonic)\b", entry.read_text(encoding="utf-8-sig"))
        unicode = bool(re.search(r"\b(?:fontspec|xeCJK|ctex\w*|unicode-math)\b|\\setmainfont\b|[\u3400-\u9fff]", text))
        order = ("xelatex", "tectonic", "lualatex") if unicode else ENGINES
        engine = magic[1].lower() if magic else next((e for e in order if tools[e]), order[0])
    biblatex = re.search(r"\\(?:usepackage|RequirePackage)\s*(?:\[([^\]]*)\]\s*)?\{[^{}]*\bbiblatex\b", text)
    backend = args.backend or ("bibtex" if re.search(r"\\bibliography\b", text) else "none")
    if args.backend is None and biblatex:
        backend = "bibtex" if re.search(r"\bbackend\s*=\s*bibtex\b", biblatex[1] or "") else "biber"
    manifest.update(engine=engine, backend=backend)
    if not tools[engine]:
        return "tool_unavailable", None
    if backend == "biber" and engine == "tectonic":
        return "backend_unavailable", None
    env = dict(os.environ, LC_ALL="C", openout_any="p", TECTONIC_UNTRUSTED_MODE="1", TMPDIR=str(run_dir))
    for key in ("TEXINPUTS", "BIBINPUTS", "BSTINPUTS"):
        env[key] = os.pathsep.join((str(cwd), str(entry.parent), str(run_dir / "project"), ""))
    argv = [engine, "--untrusted", "--only-cached", "--print", "--keep-logs", "--keep-intermediates", "--outdir", "."] if engine == "tectonic" else [
        engine, "-interaction=nonstopmode", "-file-line-error", "-no-shell-escape", "-recorder"]
    if engine == "tectonic" and args.tectonic_bundle:
        argv += ["--bundle", str(args.tectonic_bundle.resolve(strict=True))]
    argv.append("./" + os.path.relpath(entry, cwd))
    commands, issues, final = manifest["commands"], [], []
    deadline = time.monotonic() + args.timeout
    def execute(cmd, suffixes):
        start = time.monotonic()
        code, output = run(cmd, cwd, deadline - start, env)
        commands.append({"argv": cmd, "cwd": str(cwd.relative_to(run_dir)), "exit_code": code,
                         "seconds": round(time.monotonic() - start, 3)})
        events = []
        native = [(suffix, cwd / (entry.stem + suffix)) for suffix in suffixes]
        for label, data in [("console.log", output)] + [(s[1:], p.read_text(encoding="utf-8", errors="replace")) for s, p in native if p.is_file()]:
            log = f"{len(commands):02d}-{label}"
            (run_dir / log).write_text(data, encoding="utf-8")
            events.extend(diagnose(data, manifest["compile_entry"], log))
        return code, events
    previous = signature = seen_bib = None
    stable, code, since_backend = False, 0, 0
    for _ in range(1 if engine == "tectonic" else args.max_passes):
        code, final = execute(argv, (".log", ".blg") if engine == "tectonic" else (".log",))
        issues.extend(i for i in final if i["category"] not in UNSTABLE)
        if code or engine == "tectonic":
            stable = engine == "tectonic" and code == 0
            break
        aux = sorted(p for p in cwd.rglob("*") if p.suffix in AUX and p.is_file())
        signature = {str(p.relative_to(cwd)): fingerprint(p)["sha256"] for p in aux}
        bcf = cwd / (entry.stem + ".bcf")
        bib = tuple(re.findall(rb"(?m)^\\(?:citation|bibdata|bibstyle|@input)\{[^\r\n]*",
                               b"\n".join(p.read_bytes() for p in aux if p.suffix == ".aux")))
        control = bcf.read_bytes() if backend == "biber" and bcf.is_file() else bib if backend == "bibtex" and any(
            row.startswith(b"\\bibdata{") for row in bib) else None
        if control is not None and control != seen_bib:
            if not tools.get(backend):
                code = 127
                break
            code, events = execute([backend, entry.stem], (".blg",))
            issues.extend(events)
            if code:
                break
            previous, seen_bib, since_backend = None, control, 0
            continue
        since_backend += 1
        if previous == signature and since_backend >= 2 and not any(i["category"] == "rerun_needed" for i in final):
            stable = True
            break
        previous = signature
    if engine == "tectonic" and not code and (cwd / (entry.stem + ".log")).is_file():
        final = [i for i in final if i["category"] not in UNSTABLE or i["log"].endswith("-log")
                 or "still seems to need another pass" in i["message"]]
    manifest["diagnostics"] = aggregate(issues + [i for i in final if i["category"] in UNSTABLE])
    manifest["auxiliary_sha256"] = signature
    pdf = cwd / (entry.stem + ".pdf")
    pdf = pdf if pdf.is_file() else None
    if code or any(i["category"] == "tex_error" or i["category"] in dict(RULES[:8]) for i in final):
        return {124: "timeout", 127: "backend_unavailable"}.get(code, "build_failed"), pdf
    if not pdf:
        return "no_pdf", None
    if any(i["category"] in {"undefined_citation", "undefined_reference"} for i in final):
        return "unresolved", pdf
    return ("compiled" if stable and not any(i["category"] == "rerun_needed" for i in final) else "not_converged"), pdf
def pdf_qa(pdf, run_dir, args, tools):
    qa = {"checks": {}, "previews": [], "outside_page_bounds": [], "garbled_text_count": None}
    def check(name, flags):
        if not tools[name]:
            qa["checks"][name] = "tool_unavailable"
            return None
        code, output = run([name, *flags], run_dir, min(args.timeout, 30))
        qa["checks"][name] = "ok" if code == 0 else "failed"
        (run_dir / (name + ".log")).write_text(output, encoding="utf-8")
        return output if code == 0 else None
    info = check("pdfinfo", [str(pdf)])
    count = re.search(r"(?m)^Pages:\s+(\d+)", info or "")
    qa["page_count"] = int(count[1]) if count else None
    if info is not None and not count:
        qa["checks"]["pdfinfo"] = "parse_failed"
    text_file, xml = run_dir / "pdf-text.txt", run_dir / "layout.xml"
    if check("pdftotext", ["-layout", "-enc", "UTF-8", str(pdf), str(text_file)]) is not None:
        text = text_file.read_text(encoding="utf-8", errors="replace")
        qa["garbled_text_count"] = len(GARBLED.findall(text))
        qa["empty_text_pages"] = [n for n, page in enumerate(text.removesuffix("\f").split("\f"), 1) if not page.strip()]
    if check("pdftohtml", ["-xml", "-i", "-nomerge", "-noroundcoord", "-zoom", "1", str(pdf), str(xml)]) is not None:
        try:
            pages = ElementTree.parse(xml).getroot().findall("page")
            if not pages or count and len(pages) != int(count[1]):
                raise ValueError("Incomplete XML page coverage.")
            for page in pages:
                width, height = map(float, (page.attrib["width"], page.attrib["height"]))
                for node in page.findall("text"):
                    top, left, w, h = (float(node.attrib[k]) for k in ("top", "left", "width", "height"))
                    if min(top, left) < -1 or left + w > width + 1 or top + h > height + 1:
                        qa["outside_page_bounds"].append({"page": int(page.attrib["number"]), "box_pt": [left, top, w, h],
                                                          "page_pt": [width, height], "text": "".join(node.itertext())[:120]})
        except (OSError, ValueError, KeyError, ElementTree.ParseError):
            qa["checks"]["pdftohtml"] = "parse_failed"
    if args.render_pages:
        preview = run_dir
        if args.preview_dir:
            args.preview_dir.mkdir(parents=True, exist_ok=True)
            preview = Path(mkdtemp(prefix="latex-", dir=args.preview_dir))
        check("pdftoppm", ["-l", str(args.render_pages), "-r", "144", "-png", str(pdf), str(preview / "page")])
        qa["previews"] = [str(p.relative_to(args.work_dir) if p.is_relative_to(args.work_dir) else p) for p in sorted(preview.glob("page-*.png"))]
        if not qa["previews"] and qa["checks"]["pdftoppm"] == "ok":
            qa["checks"]["pdftoppm"] = "no_images"
    qa["status"] = ("findings" if qa["garbled_text_count"] or qa["outside_page_bounds"] else
                    "incomplete" if any(v != "ok" for v in qa["checks"].values()) else "passed")
    return qa
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in (("source", None), ("main-tex", None), ("work-dir", "/app/work"), ("case-json", "/input/case.json"),
                         ("task-md", "/input/task.md"), ("host-preamble", None), ("tectonic-bundle", None), ("preview-dir", None)):
        parser.add_argument("--" + key, type=Path, default=default)
    parser.add_argument("--engine", choices=ENGINES)
    parser.add_argument("--backend", choices=("bibtex", "biber", "none"))
    parser.add_argument("--fragment-mode", choices=("auto", "body", "math", "align"), default="auto")
    parser.add_argument("--timeout", type=int, default=150)
    parser.add_argument("--max-passes", type=int, choices=range(3, 11), default=6)
    parser.add_argument("--render-pages", type=int, nargs="?", const=5, default=0)
    args = parser.parse_args()
    work = args.work_dir = args.work_dir.resolve()
    if args.preview_dir:
        args.preview_dir = args.preview_dir.resolve()
    build_root = (work / "build_tmp").resolve()
    write_roots = [p for p in (work, build_root, args.preview_dir) if p]
    protected = Path("/app/output/result.json").resolve()
    unsafe_root = any(p.is_relative_to(protected) or "result.json" in p.parts for p in write_roots)
    if build_root != work / "build_tmp" or unsafe_root or args.timeout < 1 or args.render_pages < 0:
        parser.error("Invalid limits or workspace/preview directory.")
    m = {"status": "input_or_io_error", "diagnostics": [], "commands": []}
    try:
        m["inputs"] = {p.name: fingerprint(p) for p in (args.case_json, args.task_md, args.host_preamble) if p and p.is_file()}
        if args.case_json.is_file():
            m["case_id"] = read_json(args.case_json).get("case_id")
        tools = m["tools"] = {name: bool(shutil.which(name)) for name in TOOLS}
        root, main_tex, whole_tree = select(args, build_root)
        rel = main_tex.relative_to(root)
        standalone = bool(re.search(r"\\documentclass\b", strip_tex(main_tex.read_text(encoding="utf-8-sig"))))
        host_dep = None
        if not standalone:
            host_dep = args.host_preamble.resolve() if args.host_preamble else input_path(root, main_tex.parent, "article.cls")
        texts, m["dependencies"], seen = inspect(root, main_tex, host_dep)
        build_root.mkdir(parents=True, exist_ok=True)
        run_dir = Path(mkdtemp(prefix="run-", dir=build_root))
        project = run_dir / "project"
        copyable = source_files(root, build_root) if whole_tree else (p for p in seen if p.is_relative_to(root))
        m["source_files"] = []
        excluded = {rel.with_suffix(".pdf"), Path(main_tex.stem + ".pdf")}
        for path in sorted(copyable):
            relative = path.relative_to(root)
            if (path.name == "result.json" or relative in excluded or any(path.name.endswith(ext) for ext in GENERATED)
                    or not path.is_file() or path.is_symlink()):
                continue
            destination = project / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
            m["source_files"].append({"path": str(relative), **fingerprint(destination)})
        text = "\n".join(texts.values())
        entry, mode = wrap(args, project, project / rel, text, str(rel), standalone)
        m.update(main_tex=str(rel), compile_entry=str(entry.relative_to(project)), fragment_mode=mode,
                 input_kind="fragment" if mode else "project" if len(seen) > 1 or len(m["source_files"]) > 1 else "document",
                 build_dir=os.path.relpath(run_dir, work))
        m["tool_versions"] = {name: run([name, "-v" if name.startswith("pdf") else "--version"], run_dir, 2)[1].splitlines()[:1]
                              for name in TOOLS if tools[name] and name not in {"latexmk", "kpsewhich", "fc-list"}}
        if mode:
            text += "\n" + entry.read_text(encoding="utf-8")
        m["status"], pdf = build(args, project, entry, text, m, run_dir, tools)
        if pdf:
            m["pdf"] = {"path": os.path.relpath(pdf, work), **fingerprint(pdf)}
            m["pdf_qa"] = pdf_qa(pdf, run_dir, args, tools)
    except (OSError, ValueError, AttributeError, RecursionError) as exc:
        m.update(status="input_or_io_error", error=str(exc))
    write_json(work / "build_manifest.json", m)
    rows = ["# LaTeX diagnostics", "", f"Build status **{m['status']}**"]
    rows.extend([f"Error {m['error']}"] if "error" in m else [])
    for item in m["diagnostics"]:
        loc = item["file"] + (":" + str(item["line"]) if item["line"] else "")
        rows += [f"- **{item['category']}** {loc} ({item['location']}) — {item['message']}",
                 f"  {item['suggestion']} Evidence in {item['log']}:{item['log_line']}."]
    if "pdf_qa" in m:
        rows.append(f"\nPoppler QA **{m['pdf_qa']['status']}**. See the manifest for page and text evidence.")
    write_text(work / "latex_diagnostics.md", "\n".join(rows) + "\n")
    print(m["status"])
    return int(m["status"] != "compiled")
if __name__ == "__main__":
    raise SystemExit(main())
