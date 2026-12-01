#!/usr/bin/env python3
"""Index experiment evidence without executing source material."""

import argparse
from collections import defaultdict
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

CONFIG = {".yaml", ".yml", ".json", ".toml", ".ini", ".cfg"}
SUPPORTED = CONFIG | {".py", ".sh", ".log", ".txt", ".csv", ".tsv", ".md", ".tex", ".pdf"}
INPUT_KEYS = {"input", "inputs", "input_files", "input_paths", "materials", "material",
              "material_files", "attachments", "files", "sources", "source_files", "resources",
              "artifacts", "datasets", "references", "manifests"}
PATH_KEYS = {"path", "file", "filename", "file_path", "relative_path", "source_path",
             "input_path", "material_path", "local_path", "filepath"}
OUTPUT_KEYS = {"output", "outputs", "output_contract", "expected_output", "deliverables"}
BYTE_LIMIT = 2 * 1024 * 1024
FACT_LIMIT = 300

GROUPS = {
    "learning_rate": "lr learning_rate 学习率", "batch_size": "batch batch_size mini_batch_size 批大小 批量大小",
    "epochs": "epoch epochs num_epochs max_epochs 训练轮数", "seed": "seed random_seed rng_seed 随机种子",
    "repeats": "repeats repetitions repeat_count num_runs trials num_trials 重复次数",
    "threads": "threads num_threads workers num_workers", "hardware": "hardware compute_device",
    "gpu": "gpu gpu_model accelerator", "cpu": "cpu cpu_model processor", "ram": "ram system_memory",
    "software_version": "software_version framework_version", "python": "python python_version",
    "dataset": "dataset dataset_name corpus corpus_name 数据集", "dataset_version": "dataset_version corpus_version 数据集版本",
    "split": "split splits split_ratio train_val_test train_validation_test train/val/test train/validation/test",
    "train_size": "train_size n_train", "validation_size": "val_size validation_size n_val",
    "test_size": "test_size n_test", "sample_size": "sample_size n_samples num_samples",
    "train_ratio": "train_ratio train_split", "validation_ratio": "val_ratio validation_ratio val_split", "test_ratio": "test_ratio test_split",
    "baseline": "baseline baseline_name", "method": "method method_name model", "run_id": "run_id run trial_id",
    "optimizer": "optimizer optimiser", "weight_decay": "weight_decay",
    "dropout": "dropout dropout_rate", "steps": "steps max_steps num_steps", "warmup": "warmup warmup_steps",
    "accuracy": "accuracy acc 准确率", "f1": "f1 f1_score", "precision": "precision 精确率", "recall": "recall 召回率",
    "auc": "auc auroc auc_roc", "rmse": "rmse", "mae": "mae", "mse": "mse", "loss": "loss",
    "wall_time": "wall_time wall_clock wall_clock_time elapsed elapsed_time", "cpu_time": "cpu_time",
    "memory": "memory peak_memory max_rss rss gpu_memory", "latency": "latency", "throughput": "throughput",
    "p_value": "p_value pvalue", "effect_size": "effect_size", "temperature": "temperature",
}
ALIASES = {alias: key for key, group in GROUPS.items() for alias in group.split()}
for key in ("workers", "num_workers", "gpu_memory", "peak_memory", "rss", "max_rss",
            "torch", "pytorch", "tensorflow", "sklearn", "cuda", "cudnn", "numpy", "gcc"):
    ALIASES[key] = {"num_workers": "workers", "pytorch": "torch"}.get(key, key)
METRICS = set("accuracy f1 precision recall auc rmse mae mse loss wall_time cpu_time memory "
              "latency throughput peak_memory rss max_rss gpu_memory p_value effect_size".split())
CONTEXT = {"method", "baseline", "run_id", "dataset", "dataset_version", "split", "seed", "phase",
           "unit", "metric", "budget", "hardware", "variant", "condition", "n", "repeats", "aggregation"}
NON_PARAMETERS = METRICS | (CONTEXT - {"seed", "dataset_version", "split", "repeats", "hardware"}) | {
    "command", "name", "type", "version", "path", "description"}
UNITS = (r"%|％|percentage points?|pp|ns|µs|μs|us|ms|s|sec(?:onds?)?|min(?:utes?)?|"
         r"h|hours?|[KMGT]i?B|bytes?|Hz|[kMG]Hz|FLOPs|GiB/s|GB/s|samples/s|items/s|"
         r"samples?|records?|runs?|trials?|epochs?|样本|条|次|轮|小时|分钟|纳秒|微秒|毫秒|秒|个百分点")
NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?|[+-]?\.\d+(?:[eE][+-]?\d+)?"
QUANTITY = re.compile(r"(?<![A-Za-z0-9_.])(?P<number>" + NUMBER + r")(?![\d]|\.\d)"
                      r"(?:[ \t]*(?P<unit>" + UNITS + r")(?![A-Za-z/]))?")
LABEL = "|".join(re.escape(k).replace("_", r"[-_ ]") for k in sorted(ALIASES, key=len, reverse=True))
SCOPE_PREFIX = r"(?:train(?:ing)?|val(?:idation)?|dev|test(?:ing)?|eval(?:uation)?|infer(?:ence)?)"
TAGGED = re.compile(r'(?<![A-Za-z0-9_./-])(?:--)?["\']?(?P<key>(?:' + SCOPE_PREFIX + r"[-_. /])?(?:"
                    + LABEL + r'))["\']?(?:[ \t]*(?:==|[:=：])[ \t]*|'
                    r'[ \t]+(?:(?:was|is|of)\s+)?(?=[+-]?(?:\d|\.\d))|\s*为\s*)', re.I)
ASSIGN = re.compile(r'^\s*(?:[-{]\s*)?["\']?([A-Za-z_][\w./-]*)["\']?\s*[:=]\s*')
SCALAR = re.compile(r'''"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\[[^\]\r\n]*\]|[^,;|#{}\r\n]+''')
COMMAND = re.compile(r"^\s*(?:\$\s+)?(?:python(?:3(?:\.\d+)?)?|(?:ba|z)?sh|torchrun|"
                     r"mpirun|srun|Rscript|julia|make|uv run|conda run|docker run|\./\S+)(?:\s|$)")
SPLIT_NOTE = re.compile(r"(?i)(train\s*/\s*(?:val(?:idation)?\s*/\s*)?test)\s*(?::|=|为)?\s*"
                        r"((?:\d+(?:\.\d+)?%?\s*[/：:]\s*)+\d+(?:\.\d+)?%?)")

def read_json(path):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"Duplicate JSON key {key!r}")
            obj[key] = value
        return obj
    def invalid(value):
        raise ValueError(f"Invalid JSON constant {value}")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid)
def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            stream.write(text)
            stream.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
def atomic_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
def key_and_phase(label):
    label = re.sub(r"[ -]+", "_", label.lower())
    scoped = re.fullmatch(r"(" + SCOPE_PREFIX + r")[._/](.+)", label)
    if scoped and scoped[2] in ALIASES:
        return ALIASES[scoped[2]], scoped[1]
    return ALIASES.get(label, label), ""
def phase(label):
    prefixes = (("train", "train"), ("val", "validation"), ("dev", "validation"), ("test", "test"),
                ("eval", "evaluation"), ("infer", "evaluation"))
    return next((name for prefix, name in prefixes if label.lower().startswith(prefix)), "")
def quantities(text):
    units = {"％": "%", "μs": "µs", "us": "µs", "sec": "s", "second": "s", "seconds": "s", "秒": "s",
             "毫秒": "ms", "微秒": "µs", "纳秒": "ns", "pp": "percentage points", "百分点": "percentage points",
             "个百分点": "percentage points", "样本": "samples", "sample": "samples"}
    for match in QUANTITY.finditer(text):
        try:
            number = Decimal(match["number"].replace(",", ""))
        except InvalidOperation:
            continue
        if not number or -999 <= number.adjusted() <= 999:
            unit = match["unit"] or ""
            yield match, (number, units.get(unit, unit))
def compare_value(value):
    raw = " ".join(value.strip().strip("\"'").split())
    hit = next(quantities(raw), None)
    return hit[1] if hit and hit[0].span() == (0, len(raw)) else raw

def declared_paths(node, active=False):
    if isinstance(node, dict):
        for key, value in node.items():
            key = key.lower()
            if key not in OUTPUT_KEYS | {"name", "label", "title", "description", "source_id", "url", "type", "version"}:
                yield from declared_paths(value, key in PATH_KEYS or key in INPUT_KEYS or active)
    elif isinstance(node, list):
        for value in node:
            yield from declared_paths(value, active)
    elif active and isinstance(node, str) and 0 < len(node) < 1024 and not {"\n", "\r"} & set(node) and Path(node).suffix:
        yield node.strip()
def material_paths(case, root, extras, excluded, gaps):
    def scan(folder):
        return {p for p in folder.rglob("*") if p.suffix.lower() in SUPPORTED and not p.is_symlink()
                and p.is_file() and p not in excluded and not any(x.startswith(".") for x in p.relative_to(root).parts)}

    seen = scan(root)
    for raw in sorted(set(declared_paths(case)) | set(extras)):
        if "://" in raw or "\0" in raw:
            gaps.append({"path": raw, "reason": "source_not_local_to_input"})
            continue
        try:
            path = (root / raw.removeprefix("/input/")).resolve()
        except (RuntimeError, OSError):
            gaps.append({"path": raw, "reason": "source_unresolvable"})
            continue
        if not path.is_relative_to(root):
            gaps.append({"path": raw, "reason": "source_not_local_to_input"})
        elif path.is_file():
            seen.add(path)
        elif not path.is_dir():
            gaps.append({"path": raw, "reason": "declared_source_missing"})
    return sorted(seen - excluded)

def pdf_text(path):
    empty = None
    for name in ("fitz", "pdfplumber", "pdftotext"):
        try:
            if name == "fitz":
                import fitz
                with fitz.open(path) as doc:
                    text = "\f".join(page.get_text(sort=True) for page in doc)
            elif name == "pdfplumber":
                import pdfplumber
                with pdfplumber.open(path) as doc:
                    text = "\f".join(page.extract_text(layout=True) or "" for page in doc.pages)
            else:
                proc = subprocess.run(["pdftotext", "-enc", "UTF-8", "-layout", str(path), "-"],
                                      capture_output=True, timeout=20, check=True)
                text = proc.stdout.decode("utf-8")
        except Exception:  # Optional PDF backends have different exception types.
            continue
        empty = text.encode(), name
        if text.strip():
            return empty
    if empty is None:
        raise ValueError("No available PDF backend could open this document")
    return empty
def read_source(path, sid, label, control):
    record = {"source_id": sid, "path": label, "kind": "control" if control else "material", "state": "read"}
    try:
        fingerprint = hashlib.sha256()
        with path.open("rb") as stream:
            head = stream.read(BYTE_LIMIT + 1)
            fingerprint.update(head)
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                fingerprint.update(block)
            size = stream.tell()
        record.update(sha256=fingerprint.hexdigest(), bytes=size)
        if not control and path.suffix.lower() not in SUPPORTED:
            return dict(record, state="unsupported_format"), ""
        if path.suffix.lower() == ".pdf":
            head, record["backend"] = pdf_text(path)
            size = len(head)
        if size > BYTE_LIMIT:
            record["state"] = "prefix_only"
        content = head[:BYTE_LIMIT].decode("utf-8-sig", errors="replace" if size > BYTE_LIMIT else "strict")
        if not content.strip() or "\ufffd" in content:
            record["state"] = "replacement_char_review" if content.strip() else "empty_or_image_only"
        return record, content
    except (OSError, ValueError) as exc:
        record.update(state="unreadable", detail=str(exc)[:300])
        return record, ""

def line_matches(line, suffix):
    if line.lstrip().startswith(("#", "//", "%", ";")):
        return
    split = SPLIT_NOTE.search(line)
    if split:
        yield "split", split[2], ""
    if suffix in {".md", ".tex"}:
        cells = re.split(r"(?<!\\)[|&]", line.strip().strip("|"))
        key, scope = key_and_phase(cells[0].strip(" `*$").replace(r"\_", "_"))
        if len(cells) >= 2 and key in ALIASES.values():
            yield key, cells[1].strip(" `*$").replace(r"\%", "%"), scope
    if COMMAND.match(line) or (suffix == ".sh" and re.match(r"^\s*(?:exec|source|export)\s", line)):
        yield "command", line.strip(), ""
    generic = ASSIGN.match(line) if suffix in CONFIG else None
    if generic and generic.end() < len(line):
        key, scope = key_and_phase(generic[1])
        value = SCALAR.match(line, generic.end())
        if value:
            yield key, value[0].strip()[:240], scope
    matches = list(TAGGED.finditer(line))
    ends = [match.start() for match in matches[1:]] + [len(line)]
    for match, end in zip(matches, ends):
        value = SCALAR.match(line, match.end(), end)
        if not value or not (raw := value[0].strip()):
            continue
        number = QUANTITY.match(raw)
        if number and not re.match(r"(?:[/:]\s*\d|\.\w)", raw[number.end():]):
            raw = raw[:number.end()]
        elif raw and raw[0] not in "\"'[":
            raw = raw.rstrip(" )")
        key, scope = key_and_phase(match["key"])
        yield key, raw[:240], scope
def iter_lines(text, suffix):
    pages = text.split("\f") if suffix == ".pdf" else [text]
    for page, body in enumerate(pages, 1):
        yield from ((page, number, line) for number, line in enumerate(body.splitlines(), 1))
def table_candidates(text, suffix):
    if suffix not in {".csv", ".tsv"}:
        return {}
    rows = {}
    reader = csv.reader(text.splitlines(keepends=True), delimiter="\t" if suffix == ".tsv" else ",")
    try:
        headers = [key_and_phase(value.strip()) for value in next(reader, [])]
        start = reader.line_num + 1
        for cells in reader:
            line, start = start, reader.line_num + 1
            if len(headers) != len(cells) or not any(cells):
                continue
            values = [(key, value.strip()[:240], scope) for (key, scope), value in zip(headers, cells)
                      if key and value.strip()]
            context = {key: value for key, value, _ in values if key in CONTEXT}
            rows[line] = (values, context)
    except csv.Error:
        pass
    return rows

def index_text(source, text, suffix):
    facts, numbers, scopes = [], set(), []
    table = table_candidates(text, suffix)
    for page, number, line in iter_lines(text, suffix):
        for _, (digit, unit) in quantities(line):
            if len(numbers) < 12000:
                canon = str(digit.normalize()) if digit else "0"
                numbers.add((canon, unit))
        if len(facts) == FACT_LIMIT:
            continue
        indent = len(line) - len(line.lstrip())
        if suffix in {".yaml", ".yml"} and line.strip() and not line.lstrip().startswith("#"):
            while scopes and scopes[-1][0] >= indent:
                scopes.pop()
            section = re.fullmatch(r"\s*(" + SCOPE_PREFIX + r")\s*:\s*(?:#.*)?", line, re.I)
            if section:
                scopes.append((indent, section[1]))
        elif suffix in {".toml", ".ini", ".cfg"} and line.lstrip().startswith("["):
            section = re.match(r"\s*\[(" + SCOPE_PREFIX + r")(?:[.\]]|$)", line, re.I)
            scopes = [(indent, section[1])] if section else []
        aid = f"{source['path']}:{number}"
        if suffix == ".pdf":
            aid = f"{source['path']}:p{page}:line{number}"
        inherited = scopes[-1][1] if scopes else ""
        found, context = table.get(number, ([], {}))
        if suffix not in {".csv", ".tsv"}:
            found = list(line_matches(line, suffix))
            context = {key: val for key, val, _ in found if key in {"method", "run_id", "dataset", "dataset_version"}}
        seen = set()
        for key, value, scope in reversed(found):
            scope = phase(scope or inherited or context.get("phase", ""))
            signature = (key, scope)
            if not value or signature in seen or len(facts) >= FACT_LIMIT:
                continue
            seen.add(signature)
            tokens = list(quantities(value))
            unit = tokens[0][1][1] if len(tokens) == 1 else ""
            facts.append(dict(key=key, value=value, unit=unit, scope=scope, source_id=source["source_id"],
                              anchor=aid, context=context, table_row=number in table, excerpt=line.strip()[:260]))
    return facts, sorted(numbers)

def conflicts(facts):
    by_key = defaultdict(list)
    for row in facts:
        if (not row["table_row"] and row["key"] not in NON_PARAMETERS
                and not re.search(r"\bTBD\b|待确认|^null$", row["value"], re.I)):
            by_key[row["key"]].append(row)
    alerts = []
    for key, rows in sorted(by_key.items()):
        unique = {}
        for row in rows:
            sig = (row["source_id"], row["scope"], compare_value(row["value"]), tuple(sorted(row["context"].items())))
            unique.setdefault(sig, row)
        pairs = []
        for (source, stage, value, context), left in unique.items():
            known = dict(context)
            right = next((row for (sid, scope, other, tags), row in unique.items()
                          if sid > source and value != other and (not stage or not scope or stage == scope)
                          and all(known.get(k, v) == v for k, v in tags)), None)
            if right:
                pairs.append([left, right])
            if len(pairs) == 8:
                break
        if pairs:
            alerts.append({"key": key, "pairs": pairs, "status": "possible_conflict"})
    return alerts

def workbench(index):
    def md(value):
        return str(value).replace("\\", "&#92;").replace("|", "&#124;").replace("\n", " ").replace("<", "&lt;")
    def tex(value):
        escaped = dict(zip(r"\{}_&#%$~^", (r"\textbackslash{}", r"\{", r"\}", r"\_", r"\&",
                                           r"\#", r"\%", r"\$", r"\textasciitilde{}", r"\textasciicircum{}")))
        return "".join(escaped.get(char, char) for char in str(value).replace("\n", " "))
    def tables(rows):
        def md_row(row):
            return "| " + " | ".join(map(md, row)) + " |"
        def tex_row(row):
            return " & ".join(map(tex, row)) + r" \\"

        if not rows:
            return ["No candidates were indexed for this table.", ""]
        headers = ("Key", "Source value", "Unit token", "Phase", "Recorded context", "Anchor")
        return [md_row(headers), md_row(["---"] * len(headers)), *map(md_row, rows), "", "\x60\x60\x60latex",
                r"\begin{tabular}{llllll}", tex_row(headers), r"\hline", *map(tex_row, rows),
                r"\end{tabular}", "\x60\x60\x60", ""]

    parameters, comparisons, commands = [], [], []
    for fact in index["facts"]:
        key, value, anchor = (fact[k] for k in ("key", "value", "anchor"))
        context = ", ".join(f"{k}={v}" for k, v in sorted(fact["context"].items())) or "TBD"
        row = (key, value, fact["unit"] or "—", fact["scope"] or "TBD", context, anchor)
        if key == "command":
            commands.append(f"- {md(anchor)} — {md(value)}")
        elif key in METRICS or fact["table_row"] and key not in CONTEXT:
            comparisons.append(row)
        else:
            parameters.append(row)
    lines = ["# Experiment evidence workbench", "",
             "Candidate values are transcribed. Verify identity, units, denominators and equivalence before use.", "",
             "## Parameter candidates", "", *tables(parameters), "## Experiment comparison candidates", "",
             *tables(comparisons), "## Commands and candidate conflicts", "", *commands]
    for conflict in index["conflicts"]:
        for left, right in conflict["pairs"]:
            lines.append(f"- {md(conflict['key'])}: {md(left['value'])} @ {md(left['anchor'])} / "
                         f"{md(right['value'])} @ {md(right['anchor'])}")
    return "\n".join(lines) + "\n"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option, default in (("case-json", "/input/case.json"), ("task-md", "/input/task.md"),
                            ("input-dir", "/input"), ("work-dir", "/app/work")):
        parser.add_argument("--" + option, type=Path, default=Path(default))
    parser.add_argument("--material", action="append", default=[], help="Also index an exact path within input-dir")
    args = parser.parse_args()
    work = args.work_dir.resolve()
    blocked = (Path("/input"), Path("/app/output"))
    if any(p.is_relative_to(root) for p in (work, Path(os.path.abspath(args.work_dir)))
           for root in blocked + tuple(p.resolve() for p in blocked)):
        parser.exit(1, "work-dir must be outside /input and /app/output.\n")
    try:
        case = read_json(args.case_json)
        if not isinstance(case, dict):
            raise ValueError("case.json must contain an object")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Cannot read case.json: {exc}\n")
    root = args.input_dir.resolve()
    controls = [args.case_json.resolve(), args.task_md.resolve()]
    gaps, sources, facts, pool = [], [], [], set()
    outputs = {work / "exp_outline.json", work / "exp_workbench.md"}
    paths = material_paths(case, root, args.material, set(controls) | outputs, gaps)
    for index, path in enumerate(controls + paths, 1):
        control = path in controls
        label = str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
        source, content = read_source(path, f"S{index:03}", label, control)
        sources.append(source)
        if source["state"] != "read":
            gaps.append({"path": label, "reason": source["state"]})
        if control or not content:
            continue
        rows, tokens = index_text(source, content, path.suffix.lower())
        facts.extend(rows)
        pool.update(tokens)
        if len(rows) >= FACT_LIMIT:
            gaps.append({"path": label, "reason": "fact_cap_reached"})
    expected = {"seed", "repeats", "dataset_version", "hardware", "command"}
    index = dict(case_id=case.get("case_id"), sources=sources, facts=facts, conflicts=conflicts(facts),
                 source_gaps=gaps, not_indexed=sorted(expected - {row["key"] for row in facts}), observed_quantities=sorted(pool))
    atomic_json(work / "exp_outline.json", index)
    atomic_text(work / "exp_workbench.md", workbench(index))
    print(f"Sources {len(sources)} ({len(paths)} materials) | facts {len(facts)} | "
          f"possible conflicts {len(index['conflicts'])} | source gaps {len(gaps)}")

if __name__ == "__main__":
    main()
