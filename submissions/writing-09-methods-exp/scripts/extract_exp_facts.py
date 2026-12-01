#!/usr/bin/env python3
"""Index experiment evidence without executing source material."""

import argparse
from collections import defaultdict
import csv
from decimal import Decimal, InvalidOperation
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import re
import shutil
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
    "framework": "framework torch pytorch tensorflow sklearn cuda cudnn numpy gcc",
    "dataset": "dataset dataset_name corpus corpus_name 数据集", "dataset_version": "dataset_version corpus_version 数据集版本",
    "split": "split splits split_ratio train_val_test train_validation_test train/val/test train/validation/test",
    "train_size": "train_size train_ratio train_split n_train", "validation_size": "val_size validation_size val_ratio validation_ratio val_split n_val",
    "test_size": "test_size test_ratio test_split n_test", "sample_size": "sample_size n_samples num_samples",
    "baseline": "baseline baseline_name", "optimizer": "optimizer optimiser", "weight_decay": "weight_decay",
    "dropout": "dropout dropout_rate", "steps": "steps max_steps num_steps", "warmup": "warmup warmup_steps",
    "accuracy": "accuracy acc 准确率", "f1": "f1 f1_score", "precision": "precision 精确率", "recall": "recall 召回率",
    "auc": "auc auroc auc_roc", "rmse": "rmse", "mae": "mae", "mse": "mse", "loss": "loss",
    "wall_time": "wall_time wall_clock wall_clock_time elapsed elapsed_time", "cpu_time": "cpu_time",
    "memory": "memory peak_memory max_rss rss gpu_memory", "latency": "latency", "throughput": "throughput",
}
ALIASES = {alias: key for key, group in GROUPS.items() for alias in group.split()}
# Distinct metrics, implementations, and worker budgets keep their own identities.
for key in ("workers", "num_workers", "gpu_memory", "peak_memory", "rss", "max_rss",
            "torch", "pytorch", "tensorflow", "sklearn", "cuda", "cudnn", "numpy", "gcc"):
    ALIASES[key] = {"num_workers": "workers", "pytorch": "torch"}.get(key, key)
METRICS = set("accuracy f1 precision recall auc rmse mae mse loss wall_time cpu_time memory "
              "latency throughput peak_memory rss max_rss gpu_memory".split())
NON_PARAMETERS = METRICS | {"command", "name", "type", "version", "path", "description"}
UNITS = (r"%|％|percentage points?|pp|ns|µs|μs|us|ms|s|sec(?:onds?)?|min(?:utes?)?|"
         r"h|hours?|[KMGT]i?B|bytes?|Hz|[kMG]Hz|FLOPs|GiB/s|GB/s|samples/s|items/s|"
         r"samples?|records?|runs?|trials?|epochs?|样本|条|次|轮|小时|分钟|纳秒|微秒|毫秒|秒|个百分点")
NUMBER = r"[+-]?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?|[+-]?\.\d+(?:[eE][+-]?\d+)?"
QUANTITY = re.compile(r"(?<![A-Za-z0-9_.])(?P<number>" + NUMBER + r")(?![\d]|\.\d)"
                      r"(?:[ \t]*(?P<unit>" + UNITS + r")(?![A-Za-z/]))?")
LABEL = "|".join(re.escape(k).replace("_", r"[-_ ]") for k in sorted(ALIASES, key=len, reverse=True))
SCOPE_PREFIX = r"(?:train(?:ing)?|val(?:idation)?|dev|test(?:ing)?|eval(?:uation)?|infer(?:ence)?)"
KEY = r"[A-Za-z_][\w./-]*"
TAGGED = re.compile(r'(?<![A-Za-z0-9_./-])(?:--)?["\']?(?P<key>(?:' + SCOPE_PREFIX + r"[-_. /])?(?:"
                    + LABEL + r'))["\']?(?:[ \t]*(?:==|[:=：])[ \t]*|'
                    r'[ \t]+(?:(?:was|is|of)\s+)?(?=[+-]?(?:\d|\.\d))|\s*为\s*)', re.I)
ASSIGN = re.compile(r'^\s*(?:[-{]\s*)?["\']?(' + KEY + r')["\']?\s*[:=]\s*')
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


def atomic_json(path, value, *, replace=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.close()
            if replace:
                staged.replace(path)
            else:
                os.link(staged, path)
        finally:
            staged.unlink(missing_ok=True)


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
    for match in QUANTITY.finditer(text):
        try:
            number = Decimal(match["number"].replace(",", ""))
            if number and not -999 <= number.adjusted() <= 999:
                continue
        except InvalidOperation:
            continue
        unit = (match["unit"] or "").replace("％", "%").replace("μ", "µ").strip()
        unit = {"sec": "s", "second": "s", "seconds": "s", "秒": "s", "毫秒": "ms",
                "微秒": "µs", "us": "µs", "千兆字节": "GB", "pp": "percentage points",
                "percentage point": "percentage points", "个百分点": "percentage points",
                "样本": "samples", "sample": "samples", "纳秒": "ns"}.get(unit, unit)
        yield match, (number, unit)

def compare_value(value):
    stripped = re.sub(r"\s+", " ", value.strip().strip('"\''))
    tokens = list(quantities(stripped))
    if len(tokens) == 1 and tokens[0][0].span() == (0, len(stripped)):
        return tokens[0][1]
    return stripped if stripped.startswith(("/", "./")) else stripped.casefold()


def declared_paths(node, active=False):
    if isinstance(node, dict):
        primary = any(isinstance(node.get(key), str) and node[key].strip() for key in PATH_KEYS - {"file", "filename"})
        for key, value in node.items():
            key = key.lower()
            if key in OUTPUT_KEYS or primary and key in {"file", "filename"}:
                continue
            if key in PATH_KEYS and isinstance(value, str) and value:
                yield value.strip()
            elif isinstance(value, (dict, list)) or key in INPUT_KEYS or active:
                if key not in {"name", "label", "title", "description", "source_id", "url", "type", "version"}:
                    yield from declared_paths(value, active or key in INPUT_KEYS)
    elif isinstance(node, list):
        for value in node:
            yield from declared_paths(value, active)
    elif active and isinstance(node, str) and re.fullmatch(r"[^\r\n\0]{1,1024}", node):
        if Path(node).suffix.lower() in SUPPORTED or re.fullmatch(r"[^\s]+\.[a-zA-Z][a-zA-Z\d]{0,9}", node):
            yield node.strip()


def material_paths(case, root, extras, excluded, gaps):
    seen = set()
    declarations = sorted(set(declared_paths(case)) | set(extras))
    for raw in declarations:
        if "://" in raw or "\0" in raw:
            gaps.append({"path": raw, "reason": "source_not_local"})
            continue
        path = root / raw[7:] if raw.startswith("/input/") else root / raw
        try:
            path = path.resolve()
            path.relative_to(root)
        except (OSError, RuntimeError, ValueError):
            gaps.append({"path": raw, "reason": "source_outside_input"})
            continue
        if path.is_file() and path not in excluded:
            seen.add(path)
        elif path.is_dir():
            seen.update(scan(path, excluded))
        elif path not in excluded:
            gaps.append({"path": raw, "reason": "declared_source_missing"})
    return sorted(seen if declarations else scan(root, excluded))

def scan(root, excluded):
    return {p for p in root.rglob("*") if p.suffix.lower() in SUPPORTED and not p.is_symlink()
            and p.is_file() and p not in excluded and not any(part.startswith(".")
                                                             for part in p.relative_to(root).parts)}


def read_source(path, sid, label, control):
    record = {"source_id": sid, "path": label, "kind": "control" if control else "material", "state": "read"}
    try:
        with path.open("rb") as stream:
            fingerprint = hashlib.sha256()
            head = stream.read(BYTE_LIMIT + 1)
            size = len(head)
            fingerprint.update(head)
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(block)
                fingerprint.update(block)
        record.update(sha256=fingerprint.hexdigest(), bytes=size)
        if not control and path.suffix.lower() not in SUPPORTED:
            record["state"] = "unsupported_format"
            return record, ""
        if path.suffix.lower() == ".pdf":
            tool = shutil.which("pdftotext")
            if not tool:
                record["state"] = "pdftotext_unavailable"
                return record, ""
            pdf = subprocess.run([tool, "-enc", "UTF-8", "-layout", str(path), "-"],
                                 capture_output=True, timeout=20, check=True)
            head, size = pdf.stdout, len(pdf.stdout)
        if size > BYTE_LIMIT:
            record["state"] = "prefix_only"
        content = head[:BYTE_LIMIT].decode("utf-8-sig", errors="replace" if size > BYTE_LIMIT else "strict")
        if not content.strip():
            record["state"] = "empty_or_image_only"
        elif "\ufffd" in content:
            record["state"] = "replacement_char_review"
        return record, content
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        record.update(state="unreadable", detail=str(exc)[:300])
        return record, ""

def line_matches(line, suffix):
    if line.lstrip().startswith(("#", "//", "%", ";")):
        return
    split = SPLIT_NOTE.search(line)
    if split:
        yield "split", split[2], ""
    if COMMAND.match(line) or (suffix == ".sh" and re.match(r"^\s*(?:exec|source|export)\s", line)):
        yield "command", line.strip(), ""
    generic = ASSIGN.match(line) if suffix in CONFIG else None
    if generic and generic.end() < len(line):
        key, scope = key_and_phase(generic[1])
        value = SCALAR.match(line, generic.end())
        if value:
            yield key, value[0].strip()[:240], scope
    matches = list(TAGGED.finditer(line))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(line)
        value = SCALAR.match(line, match.end(), end)
        if not value:
            continue
        raw = value[0].strip()
        number = QUANTITY.match(raw)
        if number and not raw[number.end():].startswith((".", "/", ":")):
            raw = raw[:number.end()]
        elif raw and raw[0] not in "\"'[":
            raw = re.split(r"\s+(?=--|[A-Za-z_][\w.-]*\s*=)|[ )]+$", raw, maxsplit=1)[0]
        if raw:
            key, scope = key_and_phase(match["key"])
            yield key, raw[:240], scope

def iter_lines(text, suffix):
    pages = text.split("\f") if suffix == ".pdf" else [text]
    for page, body in enumerate(pages, 1):
        yield from ((page, number, line) for number, line in enumerate(body.splitlines(), 1))


def table_candidates(text, suffix):
    if suffix not in {".csv", ".tsv"}:
        return {}
    reader = csv.reader(text.splitlines(keepends=True), delimiter="\t" if suffix == ".tsv" else ",")
    rows, recognized = {}, set(ALIASES.values())
    try:
        headers = [key_and_phase(value.strip()) for value in next(reader, [])]
        while headers:
            start = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                break
            rows[start] = [(key, value.strip(), scope)
                           for (key, scope), value in zip(headers, cells)
                           if value.strip() and key in recognized]
    except csv.Error:
        pass
    return rows


def index_text(source, text, suffix):
    facts, numbers, scopes = [], set(), []
    table = table_candidates(text, suffix)
    for page, number, line in iter_lines(text, suffix):
        for _, (digit, unit) in quantities(line):
            # Keep a lexical pool even when a prose observation has no recognized key.
            if len(numbers) < 12000:
                canon = str(digit.normalize()) if digit else "0"
                numbers.add((canon, unit))
        if len(facts) >= FACT_LIMIT:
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
        found = list(line_matches(line, suffix)) + table.get(number, [])
        seen = set()
        for key, value, scope in reversed(found):
            scope = phase(scope or inherited)
            signature = (key, scope)
            if not value or signature in seen or len(facts) >= FACT_LIMIT:
                continue
            seen.add(signature)
            tokens = list(quantities(value))
            unit = tokens[0][1][1] if len(tokens) == 1 else ""
            facts.append(dict(key=key, value=value, unit=unit, scope=scope, source_id=source["source_id"],
                              anchor=aid, excerpt=line.strip()[:260]))
    return facts, sorted(numbers)


def conflicts(facts):
    by_key = defaultdict(dict)
    for row in facts:
        if row["key"] not in NON_PARAMETERS and not re.search(r"\bTBD\b|待确认|^null$", row["value"], re.I):
            slot = (row["source_id"], row["scope"], compare_value(row["value"]))
            by_key[row["key"]].setdefault(slot, row)
    alerts = []
    for key, entries in sorted(by_key.items()):
        distinct = defaultdict(list)
        for (_, _, value), row in entries.items():
            distinct[value].append(row)
        pairs = []
        for left, right in combinations(distinct.values(), 2):
            pair = next(([a, b] for a in left for b in right if a["source_id"] != b["source_id"]
                         and (not a["scope"] or not b["scope"] or a["scope"] == b["scope"])), None)
            if pair:
                pairs.append(pair)
                if len(pairs) == 8:
                    break
        if pairs:
            alerts.append({"key": key, "pairs": pairs, "status": "possible_conflict"})
    return alerts

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option, default in (("case-json", "/input/case.json"), ("task-md", "/input/task.md"),
                            ("input-dir", "/input"), ("work-dir", "/app/work"), ("output-dir", "/app/output")):
        parser.add_argument("--" + option, type=Path, default=Path(default))
    parser.add_argument("--material", action="append", default=[], help="Also index an exact path within input-dir")
    parser.add_argument("--init-checkpoint", action="store_true")
    args = parser.parse_args()
    try:
        case = read_json(args.case_json)
        if not isinstance(case, dict):
            raise ValueError("case.json must contain an object")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Cannot read case.json: {exc}\n")
    if args.init_checkpoint:
        checkpoint = dict(case_id=case.get("case_id"), status="partial", sources=[],
                          uncertainty=["Evidence and editable manuscript are pending review."], change_records=[])
        try:
            atomic_json(args.output_dir / "result.json", checkpoint, replace=False)
        except FileExistsError:
            pass
    root = args.input_dir.resolve()
    controls = [args.case_json.resolve(), args.task_md.resolve()]
    gaps, sources, facts, pool = [], [], [], set()
    paths = material_paths(case, root, args.material, set(controls), gaps)
    for index, path in enumerate(controls + paths, 1):
        control = index <= len(controls)
        label = str(path.relative_to(root)) if path.is_relative_to(root) else str(path)
        source, content = read_source(path, f"S{index:03}", label, control)
        sources.append(source)
        if source["state"] != "read":
            gaps.append({"path": label, "reason": source["state"]})
        if not control and content:
            rows, tokens = index_text(source, content, path.suffix.lower())
            facts.extend(rows)
            pool.update(tokens)
            if len(rows) == FACT_LIMIT:
                gaps.append({"path": label, "reason": "fact_cap_reached"})
    alerts = conflicts(facts)
    keys = {row["key"] for row in facts}
    for field, related in (("hardware", {"gpu", "cpu"}), ("split", {"train_size", "validation_size", "test_size"})):
        if keys & related:
            keys.add(field)
    expected = {"seed", "repeats", "dataset_version", "split", "hardware", "command"}
    index = dict(case_id=case.get("case_id"), sources=sources, facts=facts, conflicts=alerts,
                 source_gaps=gaps, not_indexed=sorted(expected - keys), observed_quantities=sorted(pool))
    atomic_json(args.work_dir / "extracted_facts.json", index)
    print(f"Sources {len(sources)} ({len(paths)} materials) | facts {len(facts)} | "
          f"possible conflicts {len(alerts)} | source gaps {len(gaps)}")
    for row in alerts[:15]:
        left, right = row["pairs"][0]
        print(f"  {row['key']}: {left['value']} @ {left['anchor']} / {right['value']} @ {right['anchor']}")


if __name__ == "__main__":
    main()
