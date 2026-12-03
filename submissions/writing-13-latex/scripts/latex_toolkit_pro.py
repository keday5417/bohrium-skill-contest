#!/usr/bin/env python3
"""Build in a disposable workspace. Save two reports and optionally stream the verified PDF."""
import argparse
import fcntl
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

sys.dont_write_bytecode = True
from verify_latex_pro import (
    INCLUDE, SUSPECT_GLYPH, TEX_SOURCE, fingerprint, local_input, location,
    read_json, reference_scan, source_structure, strip_tex, under, write_json, write_text,
)

INPUT_ROOT, OUTPUT_ROOT, WORK_ROOT = map(Path, ("/input", "/app/output", "/app/work"))
REPORTS = ("build_manifest.json", "compile_diagnostics.md")
ENGINES = ("pdflatex", "xelatex", "lualatex", "tectonic")
POPPLER = ("pdfinfo", "pdftotext", "pdftohtml")
AUX = {".aux", ".toc", ".out", ".lof", ".lot", ".bcf", ".nav", ".snm"}
GENERATED = AUX | {".log", ".blg", ".fls", ".xdv", ".dvi", ".run.xml", ".synctex.gz", ".fdb_latexmk"}
DEPS = {"documentclass": ".cls", "LoadClass": ".cls", "usepackage": ".sty", "RequirePackage": ".sty",
        "bibliography": ".bib", "addbibresource": ".bib", "bibliographystyle": ".bst", "includegraphics": ""}
DECL = re.compile(r"\\(" + "|".join(DEPS) + r")\*?\s*(?:\[([^\]]*)\]\s*)?\{([^{}#\\]+)\}")
TEX_IO = re.compile(
    r'\\(?:(openout|openin)\s*(?:\\[\w@]+|\d+)\s*=?|'
    r'(begin\s*\{filecontents\*?\}|(?:input|include(?:graphics)?|verbatiminput|lstinputlisting)\b)'
    r'\*?(?:\s*\[[^\]]*\])?)\s*(?:"([^"\r\n]+)"|\{([^{}\r\n]+)\}|([^\s{}%]+))'
)
ROOTS = {
    "missing_cls": r"\.cls.*not found|could(?:n't| not) (?:find|open).*\.cls",
    "missing_package": r"\.(?:sty|def|fd|clo).*not found|couldn't find.*\.sty",
    "missing_font": r"font.+(?:not found|cannot be found|not loadable)|could not locate a virtual/physical font",
    "package_conflict": r"option clash for package|command .+ already defined",
    "missing_input": r"file .+ not found|can't find file|couldn't find (?:the )?(?:input|file)",
    "environment_mismatch": r"\\begin\{[^}]+\}.*ended by|environment .+ undefined|(?:extra|misplaced) alignment tab",
    "brace_mismatch": r"runaway argument|file ended while scanning|(?:missing|extra|too many) \}",
    "undefined_control_sequence": r"undefined control sequence",
    "tex_error": r"^!|latex error:|^emergency stop|^error:|\bERROR\s+-",
    "overfull_hbox": r"overfull \\hbox",
    "overfull_vbox": r"overfull \\vbox",
    "font_warning": r"font warning:|missing character:",
    "undefined_citation": r"citation .+ undefined|undefined citations|didn't find a database entry",
    "undefined_reference": r"reference .+ undefined|undefined references",
    "rerun_needed": r"rerun to get|label\(s\) may have changed|(?:re\)?run|rerun) (?:latex|biber)|need another pass",
}
PRIORITY = {category: rank for rank, category in enumerate(ROOTS)}
TRANSIENT = {"undefined_citation", "undefined_reference", "rerun_needed"}
LOC = re.compile(r"^(?:(?:error|warning):\s*)?([^:]+):(\d+):\s*", re.I)
OPEN = re.compile(r'\((?:"([^"]+\.(?:tex|sty|cls|bbl|def))"|([^()\s]+\.(?:tex|sty|cls|bbl|def)))(?=[\s)]|$)')


def protected_input(path):
    if under(path, OUTPUT_ROOT):
        return True
    try:
        # samefile compares metadata without opening the delivery result.
        return path.is_file() and path.stat().st_nlink > 1 and path.samefile(OUTPUT_ROOT / "result.json")
    except FileNotFoundError:
        return False


def check_tex_io(texts, project, original, scratch):
    for path, text in texts.items():
        if path.suffix.lower() not in TEX_SOURCE | {".bbl"}:
            continue
        bases = project, original, original / path.parent.relative_to(project)
        for match in TEX_IO.finditer(text):
            literal = next(group for group in match.group(3, 4, 5) if group is not None).strip()
            if "\\" in literal or "#" in literal:
                continue
            name = Path(literal)
            writes = match[1] == "openout" or bool(match[2] and match[2].startswith("begin"))
            if (any(protected_input(base / name) for base in bases)
                    or writes and (name.is_absolute() or not (project / name).resolve().is_relative_to(scratch))):
                raise ValueError(f"PROTECTED_TEX_IO {location(path, project, text, match.start())}: {literal}")
        if str(OUTPUT_ROOT) + "/" in text:
            raise ValueError(f"PROTECTED_TEX_IO {path.relative_to(project)}: protected output path")


def project_files(root, work):
    for directory, dirs, files in os.walk(root):
        folder = Path(directory)
        dirs[:] = [d for d in dirs if not d.startswith(".") and folder / d != work and not under(folder / d, OUTPUT_ROOT)]
        for name in files:
            path = folder / name
            if (not name.startswith(".") and name not in (*REPORTS, "result.json") and not any(name.endswith(ext) for ext in GENERATED)
                    and not path.is_symlink() and not protected_input(path) and path.is_file()):
                yield path


def entry_point(args, work):
    source = (args.source or args.case_json.parent).resolve(strict=True)
    if protected_input(source):
        raise ValueError("Protected project source.")
    root = source if source.is_dir() else source.parent
    files = set(project_files(root, work))
    if args.main_tex or source.is_file():
        main = (root / args.main_tex).resolve() if args.main_tex else source
        if main in files and main.suffix.lower() == ".tex":
            return root, main, files
        raise ValueError("Select a .tex inside the project source.")
    tex = {p: strip_tex(p.read_text(encoding="utf-8-sig")) for p in sorted(files) if p.suffix.lower() == ".tex"}
    entries = [p for p, text in tex.items() if re.search(r"\\documentclass\b", text)]
    entries = entries or list(tex)
    if len(entries) == 1:
        return root, entries[0], files
    raise ValueError(f"Select --source and --main-tex. Entries: {', '.join(p.name for p in entries) or 'none'}")


def snapshot(root, main, files, project, manifest):
    stale_pdf = {main.with_suffix(".pdf"), root / (main.stem + ".pdf")}
    texts = {}
    for path in sorted(files - stale_pdf):
        relative = path.relative_to(root)
        copy = project / relative
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, copy)
        manifest["source_files"].append({"path": str(relative), **fingerprint(copy)})
        if copy.suffix.lower() in TEX_SOURCE | {".bib", ".bbl"}:
            raw = copy.read_text(encoding="utf-8-sig")
            texts[copy] = raw if copy.suffix.lower() == ".bib" else strip_tex(raw)
    return texts


def dependencies(texts, root):
    for path, text in texts.items():
        if path.suffix.lower() not in TEX_SOURCE:
            continue
        for match in (*INCLUDE.finditer(text), *DECL.finditer(text)):
            kind = "input" if match.re is INCLUDE else match[1]
            names = (next(g for g in match.groups() if g),) if kind == "input" else match[3].split(",")
            for name in map(str.strip, names):
                ext = DEPS.get(kind, "")
                target = name if name.endswith(ext) else name + ext
                found = local_input(root, path.parent, target)
                if not found and kind == "includegraphics":
                    found = next((p for ext in (".pdf", ".png", ".jpg", ".eps")
                                  if (p := local_input(root, path.parent, target + ext))), None)
                yield {"kind": kind, "at": location(path, root, text, match.start()), "target": target,
                       "local": str(found.relative_to(root)) if found else None}


def fragment_host(args, entry, project, texts):
    text = texts[entry]
    if re.search(r"\\documentclass\b", text):
        return entry, None
    name = entry.relative_to(project).as_posix()
    if re.search(r"[{}%#\\\\~^\r\n]", name):
        raise ValueError("Use a simple fragment filename.")
    mode = args.fragment_mode
    if mode == "auto":
        mode = "body"
        if "\\begin" not in text and re.search(r"(?m)^[^$\n]*&\s*[=<>]", text):
            mode = "align"
        elif re.match(r"\s*(?:\\begin\s*\{(?:aligned|split|cases)|\\frac\b|\w\s*[=<>])", text):
            mode = "math"
    head = "\\documentclass{article}\n\\usepackage{amsmath}"
    if args.host_preamble:
        supplied = args.host_preamble.read_text(encoding="utf-8-sig")
        head = supplied if "\\documentclass" in strip_tex(supplied) else head + "\n" + supplied
    elif "\\toprule" in text:
        head += "\n\\usepackage{booktabs}"
    start, stop = {"math": ("\\[", "\\]"), "align": ("\\begin{align*}", "\\end{align*}"), "body": ("", "")}[mode]
    host = project / "w13-fragment-host.tex"
    while host.exists():
        host = host.with_stem(host.stem + "-host")
    raw = f"{head}\n\\begin{{document}}\n{start}\n\\input{{{name}}}\n{stop}\n\\end{{document}}\n"
    host.write_text(raw, encoding="utf-8")
    texts[host] = strip_tex(raw)
    return host, mode


def choose_engine(args, case, entry, text, tools):
    if args.engine:
        return args.engine
    for section in (case, case.get("constraints"), case.get("compilation")):
        if not isinstance(section, dict):
            continue
        for key in ("required_engine", "target_engine", "tex_engine", "latex_engine", "engine"):
            value = str(section.get(key, "")).lower()
            if value in ENGINES:
                return value
    if magic := re.search(r"(?im)^\s*%\s*!TEX\s+program\s*=\s*(" + "|".join(ENGINES) + r")\b",
                          entry.read_text(encoding="utf-8-sig")):
        return magic[1].lower()
    order = ENGINES
    if re.search(r"\bxeCJK\b|\\setCJKmainfont\b", text):
        order = ("xelatex", "tectonic")
    elif re.search(r"fontspec|ctex|unicode-math|\\setmainfont|[\u3400-\u9fff]", text):
        order = ("xelatex", "lualatex", "tectonic")
    return next((engine for engine in order if tools[engine]), order[0])


def command(argv, cwd, timeout, env, merge=True):
    try:
        result = subprocess.run(argv, cwd=cwd, env=env, timeout=max(0.01, timeout), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT if merge else subprocess.PIPE)
        return result.returncode, result.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired as exc:
        return 124, (exc.stdout or b"").decode("utf-8", "replace")


def diagnose(text, entry, evidence):
    opened, pending = [], None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if re.match(r"^\\[\w@]+(?:\s|$).*", line):
            continue
        loc = LOC.match(line)
        message = line[loc.end():] if loc else line
        if pending and not pending["line"] and (follow := re.match(r"l\.(\d+)\b", line)):
            pending["line"] = int(follow[1])
        for _ in range(len(line) - len(line.lstrip(")"))):
            if opened:
                opened.pop()
        opened.extend(match[1] or match[2] for match in OPEN.finditer(line) if ")" not in line[match.end():])
        category = next((key for key, pattern in ROOTS.items() if re.search(pattern, message, re.I)), None)
        if not category:
            continue
        at = re.search(r"\b(?:on input line|at lines?|on line)\s+(\d+)", message)
        file = loc[1] if loc else opened[-1] if opened else entry
        pending = {"category": category, "file": file.removeprefix("./"),
                   "line": int(loc[2] if loc else at[1]) if loc or at else None,
                   "location": "reported" if loc else "log_context" if opened else "entry_hint",
                   "message": message[:360], "evidence": f"{evidence}:{number}"}
        if amount := re.search(r"\(([\d.]+)pt too (?:wide|high)\)", message):
            pending["overflow_pt"] = float(amount[1])
        if category in TRANSIENT and (key := re.search(r"""(?:citation|reference|entry for)\s+[\x60'"]([^'"]+)""", message, re.I)):
            pending["key"] = key[1]
        yield pending


def summarize(events):
    grouped = {}
    known = {}
    for event in sorted(events, key=lambda row: (row.get("location") != "reported", row["line"] is None)):
        msg = re.sub(r"^(?:!\s*|(?:LaTeX )?(?:Warning|Error):\s*)+|[.\s]+$", "", event["message"], flags=re.I)
        signature = event["category"], Path(event["file"]).name, msg
        line = event["line"] or known.get(signature)
        if line is not None:
            known.setdefault(signature, line)
        key = signature, line
        grouped.setdefault(key, dict(event, occurrences=0))["occurrences"] += 1
    return sorted(grouped.values(), key=lambda row: PRIORITY[row["category"]])


def auxiliary(cwd, stem, backend):
    files = {p: p.read_bytes() for p in sorted(cwd.rglob("*")) if p.suffix in AUX and p.is_file()}
    if backend == "biber":
        return files, files.get(cwd / (stem + ".bcf"))
    if backend == "bibtex":
        control = re.findall(rb"(?m)^\\(?:citation|bibdata|bibstyle|@input)\{[^\r\n]*",
                             b"\n".join(raw for p, raw in files.items() if p.suffix == ".aux"))
        if any(row.startswith(b"\\bibdata{") for row in control):
            return files, control
    return files, None


def engine_env(project, entry, scratch, engine):
    env = dict(os.environ, LC_ALL="C", openout_any="p", openin_any="p", TMPDIR=str(scratch),
               TEXMFVAR=str(scratch), TEXMFCACHE=str(scratch), XDG_CACHE_HOME=str(scratch))
    search = os.pathsep.join((str(project), str(entry.parent), ""))
    env.update(TEXINPUTS=search, BIBINPUTS=search, BSTINPUTS=search)
    if engine == "tectonic":
        cache = scratch / "tectonic-cache"
        default = Path.home() / "Library/Caches/TectonicProject.Tectonic" if sys.platform == "darwin" else (
            Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "Tectonic")
        original = Path(os.environ.get("TECTONIC_CACHE_DIR") or default)
        if not protected_input(original) and original.is_dir():
            shutil.copytree(original, cache, ignore=lambda d, names: {
                n for n in names if (Path(d) / n).is_symlink() or protected_input(Path(d) / n)
            })
        env.update(TECTONIC_CACHE_DIR=str(cache), TECTONIC_UNTRUSTED_MODE="1")
    return env


def build(args, project, entry, scratch, tools, m):
    engine, backend = m["engine"], m["backend"]
    m.update(tex_passes=0, backend_runs=0)
    if not tools[engine]:
        m["diagnostics"] = [{"code": "TOOL_UNAVAILABLE", "message": f"{engine} is not on PATH."}]
        return "tool_unavailable", None
    if engine == "tectonic" and backend == "biber":
        m["diagnostics"] = [{"code": "BACKEND_UNAVAILABLE", "message": "Biber needs a compatible TeX engine."}]
        return "backend_unavailable", None
    env = engine_env(project, entry, scratch, engine)
    main, stem = "./" + entry.relative_to(project).as_posix(), entry.stem
    argv = [engine, "-interaction=nonstopmode", "-file-line-error", "-no-shell-escape"]
    if engine == "lualatex":
        argv += ["--safer", "--nosocket"]
    if engine == "tectonic":
        argv = [engine, "--untrusted", "--only-cached", "--keep-logs", "--keep-intermediates", "--print",
                "--outdir", ".", "--hide", str(OUTPUT_ROOT / "result.json")]
        if args.tectonic_bundle:
            argv += ["--bundle", str(args.tectonic_bundle.resolve())]
    argv.append(main)
    deadline = time.monotonic() + args.timeout
    _, version = command([engine, "--version"], project, 2, env)
    m["engine_version"] = next(iter(version.splitlines()), None)

    def execute(cmd, stage, *suffixes):
        code, output = command(cmd, project, deadline - time.monotonic(), env)
        m["commands"].append({"stage": stage, "argv": cmd, "exit_code": code})
        events = []
        for suffix in suffixes:
            path = project / (stem + suffix)
            if path.is_file() and not path.is_symlink() and not protected_input(path):
                raw = path.read_text(encoding="utf-8", errors="replace")
                events.extend(diagnose(raw, main, suffix[1:]))
        if code or "need another pass" in output or not (project / (stem + ".log")).is_file():
            console = list(diagnose(output, main, "console"))
            events.extend(row for row in console if code or row["category"] not in TRANSIENT
                          or "need another pass" in row["message"])
        if code and not events and output.strip():
            events = [{"category": "tex_error", "file": main[2:], "line": None, "message": output.strip().splitlines()[-1][:300]}]
        return code, output, events

    issues, final = [], []
    stable, since_backend, previous, used = False, 0, None, None
    for _ in range(1 if engine == "tectonic" else args.max_passes):
        logs = (".log", ".blg") if engine == "tectonic" else (".log",)
        code, stdout, final = execute(argv, "tex", *logs)
        issues.extend(row for row in final if row["category"] not in TRANSIENT)
        m["tex_passes"] += 1
        if engine == "tectonic":
            m["tex_passes"] = len(re.findall(r"(?im)^(?:note: )?(?:running|rerunning) tex\b", stdout)) or None
            m["backend_runs"] = len(re.findall(r"(?im)^(?:note: )?running bibtex\b", stdout))
            stable = not code
            break
        if code:
            break
        signature, control = auxiliary(project, stem, backend)
        if control is not None and control != used:
            if not tools[backend]:
                issues.append({"category": "tex_error", "code": "TOOL_UNAVAILABLE", "file": main[2:], "line": None,
                               "message": f"The control file requires {backend}, absent from PATH."})
                code = 127
                break
            code, _, events = execute([backend, stem], backend, ".blg")
            m["backend_runs"] += 1
            issues.extend(events)
            if code:
                break
            previous, used, since_backend = None, control, 0
            continue
        since_backend += 1
        if previous == signature and since_backend >= 2 and not any(r["category"] == "rerun_needed" for r in final):
            stable = True
            break
        previous = signature
    m["diagnostics"] = summarize(issues + [r for r in final if r["category"] in TRANSIENT])
    pdf = project / (stem + ".pdf")
    if not pdf.is_file() or pdf.is_symlink() or protected_input(pdf):
        pdf = None
    if code:
        return {124: "timeout", 127: "backend_unavailable"}.get(code, "build_failed"), pdf
    categories = {row["category"] for row in m["diagnostics"]}
    if any(PRIORITY[k] <= PRIORITY["tex_error"] for k in categories):
        return "build_failed", pdf
    if not pdf:
        return "no_pdf", None
    if categories & (TRANSIENT - {"rerun_needed"}):
        return "unresolved", pdf
    return ("compiled" if stable and "rerun_needed" not in categories else "not_converged"), pdf


def pdf_qa(pdf, tools, scratch):
    checks = {}

    def read(tool, flags, *tail):
        checks[tool] = "tool_unavailable"
        if not tools[tool]:
            return None
        code, raw = command([tool, *flags, str(pdf), *tail], scratch, 15, dict(os.environ, LC_ALL="C"), merge=False)
        checks[tool] = "failed" if code else "ok"
        return None if code else raw

    info = read("pdfinfo", [])
    page_count = re.search(r"(?m)^Pages:\s+(\d+)", info or "")
    pages = int(page_count[1]) if page_count else None
    text = read("pdftotext", ["-layout", "-enc", "UTF-8"], "-")
    garbled = text.count("\ufffd") + len(SUSPECT_GLYPH.findall(text)) if text is not None else None
    xml = read("pdftohtml", ["-xml", "-stdout", "-i", "-nomerge", "-zoom", "1", "-noroundcoord"])
    outside = []
    if xml is not None:
        try:
            layout = ElementTree.fromstring(xml).findall("page")
            if not layout or pages not in (None, len(layout)):
                raise ValueError("Incomplete layout")
            for page in layout:
                width, height = (float(page.get(k)) for k in ("width", "height"))
                for node in page.findall("text"):
                    x, y, w, h = (float(node.get(k)) for k in ("left", "top", "width", "height"))
                    if min(x, y) < -1 or x+w > width+1 or y+h > height+1:
                        outside.append({"page": int(page.get("number")), "box_pt": [x, y, w, h]})
        except (TypeError, ValueError, ElementTree.ParseError):
            checks["pdftohtml"] = "parse_failed"
            outside.clear()
    complete = pages and set(checks.values()) == {"ok"}
    return {"status": "findings" if garbled or outside else "passed" if complete else "incomplete",
            "page_count": pages, "checks": checks, "garbled_text_count": garbled, "outside_page_bounds": outside[:10],
            "outside_page_bounds_count": len(outside) if checks["pdftohtml"] == "ok" else None}


def save_reports(work, m):
    m["unresolved_citations"] = sorted({r["key"] for r in m["diagnostics"]
                                       if r.get("category") == "undefined_citation" and "key" in r})
    rows = ["# LaTeX diagnostics", "", f"**{m['status']}** · {m.get('engine')} · TeX passes {m.get('tex_passes')}", ""]
    if m.get("error"):
        rows.append(m["error"])
    for item in m["diagnostics"][:16]:
        loc = item.get("file", "")
        if item.get("line"):
            loc += f":{item['line']}"
        rows.append(f"- **{item.get('code') or item['category']}** {loc} · {item['message']}")
    for item in m["static_diagnostics"][:8]:
        rows.append(f"- **Static {item['code']}** {item['location']} · {item['message']}")
    qa = m["pdf_qa"]
    rows += ["", f"Poppler **{qa['status']}** · pages {qa.get('page_count')} · glyphs {qa.get('garbled_text_count')}"
             f" · outside boxes {qa.get('outside_page_bounds_count')}. See build_manifest.json for full evidence."]
    fd = os.open(work, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        write_json(work / REPORTS[0], m)
        write_text(work / REPORTS[1], "\n".join(rows) + "\n")
    finally:
        os.close(fd)


def prepare(args, work, scratch, m):
    m["inputs"] = {str(path): fingerprint(path) for path in (args.case_json, args.task_md, args.host_preamble)
                   if path and path.is_file()}
    case = read_json(args.case_json) if args.case_json.is_file() else {}
    m["case_id"] = case.get("case_id")
    root, main, files = entry_point(args, work)
    project = scratch / "project"
    texts = snapshot(root, main, files, project, m)
    main = project / main.relative_to(root)
    entry, mode = fragment_host(args, main, project, texts)
    m.update(main_tex=str(main.relative_to(project)), fragment_mode=mode)
    check_tex_io(texts, project, root, scratch)
    m["dependencies"] = list(dependencies(texts, project))

    def note(code, loc, message, hard=False):
        m["static_diagnostics"].append({"code": code, "location": loc, "message": message})

    source_structure({p: s for p, s in texts.items() if p.suffix.lower() == ".tex"}, project, note)
    reference_scan(texts, project, note)
    tools = m["tools"] = {name: bool(shutil.which(name)) for name in (*ENGINES, "bibtex", "biber", *POPPLER)}
    combined = "\n".join(text for p, text in texts.items() if p.suffix.lower() in TEX_SOURCE)
    m["engine"] = choose_engine(args, case, main, combined, tools)
    bib = re.search(r"\\(?:usepackage|RequirePackage)\s*(?:\[([^\]]*)\]\s*)?\{[^{}]*\bbiblatex\b", combined)
    backend = "bibtex" if re.search(r"\\bibliography\b", combined) else "none"
    if bib:
        backend = "bibtex" if re.search(r"backend\s*=\s*bibtex", bib[1] or "") else "biber"
    m["backend"] = args.backend or backend
    return project, entry, tools


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    paths = {"source": None, "main-tex": None, "work-dir": WORK_ROOT, "case-json": INPUT_ROOT / "case.json",
             "task-md": INPUT_ROOT / "task.md", "host-preamble": None, "tectonic-bundle": None}
    for name, default in paths.items():
        parser.add_argument("--" + name, type=Path, default=default)
    parser.add_argument("--engine", choices=ENGINES)
    parser.add_argument("--backend", choices=("bibtex", "biber", "none"))
    parser.add_argument("--fragment-mode", choices=("auto", "body", "math", "align"), default="auto")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--max-passes", type=int, choices=range(3, 11), default=6)
    parser.add_argument("--pdf-stdout", action="store_true", help="Stream a converged build PDF.")
    args = parser.parse_args()
    if args.timeout < 1 or any(under(args.work_dir, root) for root in (INPUT_ROOT, OUTPUT_ROOT)):
        parser.error("Use a positive timeout and a workspace outside the protected trees.")
    work = args.work_dir.resolve()
    if any((work / name).is_symlink() or protected_input(work / name) for name in REPORTS):
        parser.error("Invalid report target.")
    paths = (args.source, args.case_json, args.task_md, args.host_preamble, args.tectonic_bundle)
    if any(path and protected_input(path) for path in paths):
        parser.error("Build input aliases the protected delivery.")
    work.mkdir(parents=True, exist_ok=True)
    m = {"status": "input_or_io_error", "source_files": [], "diagnostics": [], "static_diagnostics": [],
         "commands": [], "pdf_qa": {"status": "not_run"}}
    with TemporaryDirectory(prefix=".latex-", dir=work) as tmp:
        scratch = Path(tmp)
        pdf = None
        try:
            project, entry, tools = prepare(args, work, scratch, m)
            m["status"], pdf = build(args, project, entry, scratch, tools, m)
            if pdf:
                m.update(pdf=fingerprint(pdf), pdf_qa=pdf_qa(pdf, tools, scratch))
        except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
            m["error"] = str(exc)
            if str(exc).startswith("PROTECTED_TEX_IO"):
                m["status"] = "protected_tex_io"
        save_reports(work, m)
        if pdf and args.pdf_stdout and m["status"] == "compiled":
            with pdf.open("rb") as stream:
                shutil.copyfileobj(stream, sys.stdout.buffer)
    print(m["status"], file=sys.stderr if args.pdf_stdout else sys.stdout)
    return int(m["status"] != "compiled")


if __name__ == "__main__":
    raise SystemExit(main())
