#!/usr/bin/env python3
"""Compile an editable project in a fresh work tree and record build and PDF evidence."""
import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from xml.etree import ElementTree

sys.dont_write_bytecode = True
from verify_latex_delivery import INCLUDE, PUA, declared, fingerprint, input_path, read_json, strip_tex, write_json

ENGINES = ("pdflatex", "xelatex", "lualatex", "tectonic")
TOOLS = ENGINES + ("latexmk", "bibtex", "biber", "kpsewhich", "fc-list", "fc-match",
                   "pdfinfo", "pdftotext", "pdftohtml", "pdftoppm", "pdffonts")
DIAGNOSTICS = (
    ("missing_cls", r"File [`'\"].*?\.cls['`\"] not found|could not open .*\.cls"),
    ("missing_package", r"File [`'\"].*?\.(sty|def|fd|clo)['`\"] not found|could not open .*\.sty"),
    ("missing_font", r"font .*?(not found|cannot be found|not loadable)|fontspec error|metric \(TFM\) file not found"),
    ("missing_input", r"File .+ not found|I can't find file"),
    ("option_clash", r"Option clash for package"),
    ("environment_mismatch", r"\\begin\{[^}]+\}.*?ended by|\\begin.*?on input line.*?ended|Environment .+ undefined"),
    ("undefined_control_sequence", r"Undefined control sequence"),
    ("bibtex_error", r"I couldn't open (database|style|auxiliary) file|I found no \\(?:bibdata|bibstyle|citation)|"
                    r"Illegal, another \\bib|\bERROR\s+-|Duplicate entry|Repeated entry"),
    ("tex_error", r"^!|LaTeX Error:|^Emergency stop|TeX capacity exceeded|^error:"),
    ("undefined_citation", r"Citation .+ undefined|There were undefined citations"),
    ("undefined_reference", r"Reference .+ undefined|There were undefined references"),
    ("rerun_needed", r"Rerun to get (?:cross-references right|citations correct)|(?:Please )?[Rr]erun (?:LaTeX|Biber)|"
                     r"Label\(s\) may have changed|Please \(?re\)?run (?:Biber|BibTeX|LaTeX)|still seems to need another pass"),
    ("overfull_hbox", r"Overfull \\hbox"),
    ("overfull_vbox", r"Overfull \\vbox"),
)
RERUN = {"undefined_citation", "undefined_reference", "rerun_needed"}
LOC = re.compile(r"^(?:error:\s*|warning:\s*)?(.+?\.(?:tex|sty|cls|bib|bbl|def|fd)):(\d+):\s*", re.I)
GENERATED = {".aux", ".log", ".blg", ".bcf", ".fls", ".fdb_latexmk", ".toc", ".lot", ".lof",
             ".nav", ".snm", ".vrb", ".synctex", ".run.xml", ".out", ".xdv", ".dvi"}
AUXILIARY = {".aux", ".toc", ".out", ".lof", ".lot", ".bcf", ".nav", ".snm"}

def run(command, cwd, seconds):
    env = dict(os.environ, LC_ALL="C", openout_any="p")
    start = time.monotonic()
    try:
        process = subprocess.run(command, cwd=cwd, env=env, timeout=max(0.1, seconds),
                                 capture_output=True, encoding="utf-8", errors="replace")
        return process.returncode, process.stdout, process.stderr, round(time.monotonic() - start, 3)
    except subprocess.TimeoutExpired as exc:
        return 124, (exc.stdout or b"").decode("utf-8", "replace"), "Command timed out.", round(time.monotonic() - start, 3)
    except OSError as exc:
        return 127, "", str(exc), round(time.monotonic() - start, 3)


def probe(cwd):
    result = {}
    for name in TOOLS:
        path = shutil.which(name)
        version = None
        if path:
            flag = "-v" if name.startswith("pdf") else "--version"
            _, stdout, stderr, _ = run([path, flag], cwd, 2)
            version = next(iter((stdout + stderr).strip().splitlines()), None)
        result[name] = {"path": path, "version": version}
    return result

def choose_main(root, requested):
    if requested:
        target = (root / requested).resolve()
        if target.is_relative_to(root) and target.is_file() and target.suffix.lower() == ".tex":
            return target
        raise ValueError("The requested main .tex is missing or outside the project.")
    tex = sorted(root.rglob("*.tex"))
    mains = [p for p in tex if re.search(r"\\documentclass\b", strip_tex(p.read_text(encoding="utf-8")))]
    candidates = mains or tex
    if len(candidates) != 1:
        raise ValueError(f"Supply --main-tex. Candidates: {[str(p.relative_to(root)) for p in candidates]}")
    return candidates[0]

def inspect_project(project, main, tools):
    queue = [main]
    texts, edges, resolved = {}, [], {}
    packages = re.compile(r"\\(documentclass|LoadClass|usepackage|RequirePackage|bibliographystyle|"
                          r"bibliography|addbibresource)\*?\s*(?:\[([^\]]*)\]\s*)?\{([^{}]+)\}")
    extensions = {"documentclass": ".cls", "LoadClass": ".cls", "usepackage": ".sty", "RequirePackage": ".sty",
                  "bibliographystyle": ".bst", "bibliography": ".bib", "addbibresource": ".bib"}
    while queue:
        path = queue.pop(0)
        if path in texts:
            continue
        text = texts[path] = strip_tex(path.read_text(encoding="utf-8"))
        for match in sorted([*INCLUDE.finditer(text), *packages.finditer(text)], key=lambda m: m.start()):
            is_input = match.re is INCLUDE
            names = (match[1] or match[2]) if is_input else match[3]
            for name in map(str.strip, names.split(",")):
                ref = name if is_input or name.endswith(extensions[match[1]]) else name + extensions[match[1]]
                local = input_path(project, path.parent, ref)
                if local and local.suffix in {".tex", ".cls", ".sty"}:
                    queue.append(local)
                if ref not in resolved and not is_input and not local and tools["kpsewhich"]["path"]:
                    code, found, _, _ = run(["kpsewhich", ref], project, 2)
                    dep = Path(found.splitlines()[0]) if code == 0 and found.strip() else None
                    resolved[ref] = {"path": str(dep.resolve()), **fingerprint(dep)} if dep and dep.is_file() else None
                edges.append({"from": str(path.relative_to(project)), "line": text.count(chr(10), 0, match.start()) + 1,
                              "kind": "input" if is_input else match[1], "target": ref,
                              "local": str(local.relative_to(project)) if local else None})
    combined = "\n".join(texts.values())
    fonts = set(re.findall(r"\\(?:set(?:main|sans|mono|math|CJKmain|CJKsans|CJKmono)font|"
                           r"newfontfamily\s*\\\w+)\s*(?:\[[^\]]*\]\s*)?\{([^{}]+)\}", combined))
    fonts_found = {}
    for font in sorted(fonts):
        fonts_found[font] = (run(["fc-match", "-f", "%{family} | %{file}\n", "--", font], project, 2)[1].strip()
                             if tools["fc-match"]["path"] else None)
    return combined, {"edges": edges, "kpsewhich": resolved, "font_matches": fonts_found}

def diagnose(text, fallback, log):
    issues, pending = [], None
    opened = re.compile(r"\(([^()\n]+?\.(?:tex|sty|cls|bbl))(?=[\s)])", re.I)
    for index, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if line.startswith("\\") and "..." in line:
            continue
        loc = LOC.match(line)
        if loc:
            message, file, number = line[loc.end():], loc[1], int(loc[2])
        else:
            message, file, number = line, fallback, None
        context = re.search(r"\bline (\d+) of file (.+\.(?:bib|bst|aux|bcf))", line)
        if pending is not None and pending["line"] is None:
            tex_line = re.match(r"l\.(\d+)\b", line)
            if tex_line or context:
                pending["line"] = int((tex_line or context)[1])
                if context:
                    pending["file"] = context[2]
                pending = None
        category = next((key for key, pattern in DIAGNOSTICS if re.search(pattern, message, re.I)), None)
        if category:
            embedded = re.search(r"(?:on input line|at lines?|line)\s+(\d+)", message, re.I)
            # Explicit file:line is authoritative. A single opening in the same line is also useful.
            opened_here = opened.search(raw)
            source = context[2] if context else file if loc or not opened_here else opened_here[1]
            matched = {"category": category, "file": source, "file_hint": not (loc or context or opened_here),
                       "line": number or (int(embedded[1]) if embedded else None),
                       "message": message[:500], "log": log, "log_line": index}
            issues.append(matched)
            pending = matched
    return issues

def aggregate(issues):
    unique = {}
    for item in issues:
        message = re.sub(r"^(?:!\s*)+|[.\s]+$", "", item["message"])
        key = (item["category"], item["file"].removeprefix("./") if item["file"] else None, item["line"], message)
        if key not in unique or unique[key]["file_hint"] and not item["file_hint"]:
            unique[key] = item
    priority = {category: i for i, (category, _) in enumerate(DIAGNOSTICS)}
    return sorted(unique.values(), key=lambda item: priority[item["category"]])

def xml_boxes(path):
    pages, outside = [], []
    for i, page in enumerate(ElementTree.parse(path).getroot().findall("page"), 1):
        width, height = float(page.attrib["width"]), float(page.attrib["height"])
        number = int(page.get("number", i))
        pages.append({"page": number, "width_pt": width, "height_pt": height})
        for node in page.findall("text"):
            top, left, w, h = (float(node.attrib[k]) for k in ("top", "left", "width", "height"))
            if min(top, left) < -1 or left + w > width + 1 or top + h > height + 1:
                outside.append({"page": number, "top": top, "left": left, "width": w, "height": h,
                                "text": "".join(node.itertext())[:120]})
    if not pages:
        raise ValueError("XML contains no page elements.")
    return pages, outside

def pdf_qa(pdf, preview, tools, output, timeout, limit):
    qa = {"checks": {}, "preview_paths": [], "outside_page_bounds": []}
    def check(name, args):
        if not tools[name]["path"]:
            qa["checks"][name] = {"status": "tool_unavailable"}
            return None
        code, stdout, stderr, _ = run([name, *args], pdf.parent, timeout)
        qa["checks"][name] = {"status": "ok" if code == 0 else "failed", "exit_code": code}
        if stderr.strip():
            qa["checks"][name]["message"] = stderr.strip()[:500]
        return stdout if code == 0 else None

    info = check("pdfinfo", [str(pdf)])
    if info is not None:
        count = re.search(r"^Pages:\s+(\d+)", info, re.M)
        size = re.search(r"^Page size:\s+([\d.]+) x ([\d.]+) pts", info, re.M)
        if count and size:
            qa.update(page_count=int(count[1]), first_page_size_pt=[float(size[1]), float(size[2])])
        else:
            qa["checks"]["pdfinfo"]["status"] = "parse_failed"
    text = check("pdftotext", ["-layout", "-enc", "UTF-8", str(pdf), "-"])
    if text is not None:
        pages = text.split("\f")
        if pages[-1] == "" and len(pages) > 1:
            pages.pop()
        qa["replacement_character_count"] = text.count("\ufffd")
        qa["private_use_character_count"] = len(PUA.findall(text))
        qa["empty_text_pages"] = [i for i, page in enumerate(pages, 1) if not page.strip()]
    xml = pdf.parent / "qa-layout.xml"
    if check("pdftohtml", ["-xml", "-i", "-nomerge", "-noroundcoord", "-zoom", "1", str(pdf), str(xml)]) is not None:
        try:
            qa["page_dimensions_pt"], qa["outside_page_bounds"] = xml_boxes(xml)
            qa["outside_page_bounds_count"] = len(qa["outside_page_bounds"])
            qa["outside_page_bounds"] = qa["outside_page_bounds"][:100]
        except (OSError, ValueError, KeyError, ElementTree.ParseError) as exc:
            qa["checks"]["pdftohtml"].update(status="parse_failed", message=str(exc))
    fonts = check("pdffonts", [str(pdf)])
    if fonts is not None:
        qa["pdf_fonts"] = fonts.splitlines()[2:]
    if limit and check("pdftoppm", ["-f", "1", "-l", str(limit), "-png", "-r", "150",
                                    str(pdf), str(preview / "page")]) is not None:
        qa["preview_paths"] = [os.path.relpath(p, output) for p in sorted(preview.glob("page-*.png"))]
    if not limit:
        qa["checks"]["pdftoppm"] = {"status": "disabled"}
    elif not qa["preview_paths"] and qa["checks"]["pdftoppm"]["status"] == "ok":
        qa["checks"]["pdftoppm"]["status"] = "no_images"
    return qa

def checkpoint(case_path, task_path, output):
    case = read_json(case_path)
    if not isinstance(case, dict) or case.get("case_id") is None:
        raise ValueError("Actual case.json must declare case_id.")
    inputs = [case_path, *([task_path] if task_path.is_file() else [])]
    sources = [{"source_id": path.name, "path": str(path.resolve()), **fingerprint(path)} for path in inputs]
    if not (output / "result.json").exists():
        result = dict.fromkeys(sorted(declared(case.get("output_contract", {}))))
        result.update(case_id=case["case_id"], status="partial", sources=sources, change_records=[],
                      uncertainty=["Initial checkpoint. Read the case materials and complete the requested deliverables."])
        write_json(output / "result.json", result)
    return sources

def select_engine(args, tools, raw, combined):
    magic = re.search(r"^\s*%\s*!TEX\s+(?:TS-)?program\s*=\s*(\w+)", raw, re.M | re.I)
    pinned = args.engine or (magic[1].lower() if magic and magic[1].lower() in ENGINES else None)
    if pinned:
        return pinned, "explicit engine or TeX magic comment"
    if re.search(r"\b(?:luatexja|luacode)\b|\\directlua\b", combined):
        return "lualatex", "LuaTeX-specific source"
    if re.search(r"\b(?:fontspec|unicode-math|xeCJK|ctex(?:art|rep|book)?)\b|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", combined):
        candidates = ("xelatex", "tectonic") if re.search(r"\bxeCJK\b", combined) else ("xelatex", "tectonic", "lualatex")
        return next((e for e in candidates if tools[e]["path"]), "xelatex"), "Unicode source"
    return next((e for e in ENGINES if tools[e]["path"]), "pdflatex"), "standard LaTeX source"


def run_build(project, main, engine, backend, root, args, manifest):
    tools = manifest["tool_versions"]
    if not tools[engine]["path"]:
        return "tool_unavailable", None
    if backend == "biber" and (engine == "tectonic" or not tools["biber"]["path"]):
        manifest["backend_reason"] = "Tectonic CLI has no Biber driver." if engine == "tectonic" else "Biber was not found."
        return "backend_unavailable", None
    rel = str(main.relative_to(project))
    if engine == "tectonic":
        command = [engine, "--only-cached", "--untrusted", "--print", "--keep-logs", "--keep-intermediates",
                   "--outdir", "."]
        if args.tectonic_bundle:
            command += ["--bundle", str(args.tectonic_bundle.resolve(strict=True))]
    else:
        command = [engine, "-interaction=nonstopmode", "-file-line-error", "-no-shell-escape", "-recorder"]
    command.append("./" + rel)
    transcript = root / "logs"
    transcript.mkdir()
    stem = main.stem
    issues, final, seen_bib = [], [], None
    deadline = time.monotonic() + args.timeout
    def execute(argv):
        number = len(manifest["compile_commands"]) + 1
        code, stdout, stderr, elapsed = run(argv, project, deadline - time.monotonic())
        log_path = transcript / f"{number:02d}-{argv[0]}.log"
        log_path.write_text(stdout + "\n" + stderr, encoding="utf-8")
        manifest["compile_commands"].append({"argv": argv, "cwd": str(project), "exit_code": code,
                                             "seconds": elapsed, "log": log_path.name})
        suffixes = (".log", ".blg") if engine == "tectonic" else (".blg",) if argv[0] == backend else (".log",)
        for suffix in suffixes:
            native = project / (stem + suffix)
            if native.is_file():
                saved = transcript / f"{number:02d}-native{suffix}"
                shutil.copyfile(native, saved)
                yield from diagnose(saved.read_text(encoding="utf-8", errors="replace"), rel, saved.name)
        for item in diagnose(stdout + "\n" + stderr, rel, log_path.name):
            if (engine != "tectonic" or not (project / (stem + ".log")).is_file() or item["category"] not in RERUN
                    or "still seems to need another pass" in item["message"]):
                yield item
        if engine == "tectonic":
            manifest["tectonic_steps"] = [line for line in (stdout + "\n" + stderr).splitlines()
                                          if re.search(r"(?:Running|Rerunning) (?:TeX|BibTeX|xdvipdfmx)", line)]
        if code:
            manifest["status"] = {124: "timeout", 127: "tool_unavailable"}.get(code, "build_failed")

    stable, previous, since_bib = False, None, 0
    for _ in range(1 if engine == "tectonic" else args.max_passes):
        final = list(execute(command))
        issues.extend(item for item in final if item["category"] not in RERUN)
        if manifest.get("status"):
            break
        if engine == "tectonic":
            stable = True
            break
        auxiliaries = sorted(p for p in project.rglob("*") if p.suffix in AUXILIARY and p.is_file())
        signature = {str(p.relative_to(project)): fingerprint(p)["sha256"] for p in auxiliaries}
        control = project / (stem + (".bcf" if backend == "biber" else ".aux"))
        if backend not in {"none", "auto"} and control.is_file():
            content = control.read_bytes()
            bib_signature = content if backend == "biber" else [
                match for p in auxiliaries if p.suffix == ".aux"
                for match in re.findall(rb"^\\(?:citation|bibdata|bibstyle|@input)\{.*", p.read_bytes(), re.M)]
            if (backend == "biber" or b"\\bibdata{" in content) and bib_signature != seen_bib:
                if not tools[backend]["path"]:
                    manifest["status"] = "backend_unavailable"
                    break
                issues.extend(execute([backend, stem]))
                if manifest.get("status"):
                    break
                seen_bib, since_bib, previous = bib_signature, 0, None
                continue
        since_bib += 1
        if since_bib >= 2 and previous == signature and not any(item["category"] == "rerun_needed" for item in final):
            stable = True
            break
        previous = signature
    manifest["diagnostics"] = aggregate(issues + final)
    fls = project / (stem + ".fls")
    if fls.is_file():
        loaded = set(fls.read_text(encoding="utf-8", errors="replace").splitlines())
        manifest["loaded_tex_files"] = [{"path": line[6:], **fingerprint(project / line[6:])}
                                        for line in sorted(loaded) if line.startswith("INPUT ")
                                        and (project / line[6:]).suffix in {".cls", ".sty", ".bst", ".def", ".fd"}
                                        and (project / line[6:]).is_file()]
    pdf = project / (stem + ".pdf")
    if manifest.get("status"):
        return manifest["status"], None
    if not pdf.is_file():
        return "no_pdf", None
    with pdf.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            return "no_pdf", None
    if any(item["category"] in {"undefined_citation", "undefined_reference"} for item in final):
        return "unresolved", pdf
    return ("compiled" if stable and not any(item["category"] in RERUN for item in final) else "not_converged"), pdf

def ignore(directory, names):
    return [name for name in names if name.startswith(".") or name == "__pycache__"
            or any(name.endswith(ext) for ext in GENERATED | {".synctex.gz", ".pyc", ".pyo"})
            or (Path(directory) / name).is_symlink()]

def install_tree(source, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage, old = Path(tmp) / "next", Path(tmp) / "old"
        shutil.copytree(source, stage)
        if dest.exists():
            dest.rename(old)
        try:
            stage.rename(dest)
        except OSError:
            if old.exists():
                old.rename(dest)
            raise

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in (("project-dir", None), ("work-dir", "/app/work"), ("output-dir", "/app/output"),
                         ("preview-dir", None), ("case-json", "/input/case.json"), ("task-md", "/input/task.md"),
                         ("tectonic-bundle", None)):
        parser.add_argument("--" + key, type=Path, default=default)
    parser.add_argument("--main-tex")
    parser.add_argument("--engine", choices=ENGINES)
    parser.add_argument("--backend", choices=("auto", "bibtex", "biber", "none"), default="auto")
    parser.add_argument("--max-passes", type=int, choices=range(2, 11), default=6)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--max-preview-pages", type=int, default=10)
    for flag in ("init-checkpoint", "baseline", "require-compile"):
        parser.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    if args.timeout < 1 or args.max_preview_pages < 0:
        parser.error("Expected a positive timeout and nonnegative preview limit.")
    out, work = args.output_dir.resolve(), args.work_dir.resolve()
    preview = (args.preview_dir or out / "previews").resolve()
    source = (args.project_dir or work / "project").resolve()
    destination = work if args.baseline else out
    manifest_path = destination / ("baseline_manifest.json" if args.baseline else "build_manifest.json")
    manifest = {"status": None, "engine_status": "not_selected", "compile_commands": [], "diagnostics": [],
                "qa_summary": {}, "reproduce_notes": {"cwd": "Project root in a fresh workspace",
                "SOURCE_DATE_EPOCH": os.environ.get("SOURCE_DATE_EPOCH"), "shell_escape": False}}
    try:
        if args.init_checkpoint:
            manifest["input_sources"] = checkpoint(args.case_json, args.task_md, out)
        if source.is_relative_to(out) or (work / "build").is_relative_to(source) or out.is_relative_to(source):
            raise ValueError("Stage the source in a separate directory outside output and work/build.")
        if not preview.is_relative_to(out) or preview == out or preview.relative_to(out).parts[0] in {
                "project", "build_logs", "compiled.pdf", "result.json", "build_manifest.json"}:
            raise ValueError("Use a dedicated preview directory under output, separate from other deliverables.")
        (work / "build").mkdir(parents=True, exist_ok=True)
        manifest["tool_versions"] = probe(work)
        root = Path(mkdtemp(prefix="run-", dir=work / "build"))
        snapshot, project = root / "source", root / "project"
        shutil.copytree(source, snapshot, ignore=ignore)
        rel_main = choose_main(snapshot, args.main_tex).relative_to(snapshot)
        (snapshot / (rel_main.stem + ".pdf")).unlink(missing_ok=True)
        manifest["project_files"] = [
            {"path": str(p.relative_to(snapshot)), **fingerprint(p)} for p in sorted(snapshot.rglob("*")) if p.is_file()]
        shutil.copytree(snapshot, project)
        main_tex = project / rel_main
        combined, manifest["dependencies"] = inspect_project(project, main_tex, manifest["tool_versions"])
        engine, why = select_engine(args, manifest["tool_versions"], main_tex.read_text(encoding="utf-8"), combined)
        biblatex = re.search(r"\\(?:usepackage|RequirePackage)\s*(?:\[([^\]]*)\]\s*)?\{[^{}]*\bbiblatex\b", combined)
        backend = args.backend
        if backend == "auto":
            backend = ("bibtex" if re.search(r"\bbackend\s*=\s*bibtex\b", biblatex[1] or "") else "biber"
                       ) if biblatex else "bibtex" if re.search(r"\\bibliography\b", combined) else "none"
        manifest.update(engine=engine, engine_reason=why, backend=backend,
                        engine_status="available" if manifest["tool_versions"][engine]["path"] else "tool_unavailable",
                        main_tex=str(main_tex.relative_to(project)), work_build_dir=str(root))
        status, pdf = run_build(project, main_tex, engine, backend, root, args, manifest)
        manifest["status"] = status
        qa_preview = root / "previews"
        qa_preview.mkdir()
        if pdf:
            manifest["qa_summary"] = pdf_qa(pdf, qa_preview, manifest["tool_versions"], root,
                                            min(60, args.timeout), args.max_preview_pages)
            if not args.baseline:
                manifest["qa_summary"]["preview_paths"] = [str((preview / Path(p).name).relative_to(out))
                                                          for p in manifest["qa_summary"]["preview_paths"]]
                manifest["pdf"] = {"path": "compiled.pdf", **fingerprint(pdf)}
        if not args.baseline:
            install_tree(snapshot, out / "project")
            (root / "logs").mkdir(exist_ok=True)
            install_tree(root / "logs", out / "build_logs")
            install_tree(qa_preview, preview)
            target_pdf = out / "compiled.pdf"
            if pdf:
                with TemporaryDirectory(dir=out) as tmp:
                    shutil.copyfile(pdf, Path(tmp) / "compiled.pdf")
                    (Path(tmp) / "compiled.pdf").replace(target_pdf)
            else:
                target_pdf.unlink(missing_ok=True)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        manifest["status"] = "input_or_io_error"
        manifest["error"] = str(exc)
    write_json(manifest_path, manifest)
    print(f"{manifest['status']} {manifest_path}")
    return int(manifest["status"] == "input_or_io_error" or args.require_compile and manifest["status"] != "compiled")

if __name__ == "__main__":
    sys.exit(main())
