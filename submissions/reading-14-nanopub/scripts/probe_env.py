#!/usr/bin/env python3
"""Report optional PDF tool availability without writing files."""
import importlib
import importlib.metadata
import json
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True

MODULES = {
    "fitz": "PyMuPDF", "pdfplumber": "pdfplumber", "pypdf": "pypdf",
    "PIL": "Pillow", "lxml": "lxml", "yaml": "PyYAML",
}
COMMANDS = {
    "pdftotext": "-v", "pdftoppm": "-v", "pdfinfo": "-v",
    "pdfimages": "-v", "tesseract": "--version",
}


def run_command(args, timeout=10, check=True):
    return subprocess.run(args, capture_output=True, timeout=timeout, check=check)


def installed_languages(tesseract):
    try:
        lines = run_command([tesseract, "--list-langs"]).stdout.decode(
            "utf-8", errors="replace"
        ).splitlines()
        return [line.strip() for line in lines if line.strip() and not line.startswith("List of")]
    except (OSError, subprocess.SubprocessError):
        return []


def probe():
    modules = {}
    for name, distribution in MODULES.items():
        try:
            module = importlib.import_module(name)
            if name == "fitz" and not hasattr(module, "open"):
                raise ImportError("fitz module does not expose the PyMuPDF API")
            try:
                version = importlib.metadata.version(distribution)
            except importlib.metadata.PackageNotFoundError:
                version = getattr(module, "__version__", None)
            modules[name] = {"available": True, "version": version}
        except Exception as exc:
            modules[name] = {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    commands = {}
    for name, version_flag in COMMANDS.items():
        path = shutil.which(name)
        entry = {"available": bool(path), "path": path}
        if path:
            try:
                proc = run_command([path, version_flag], check=False)
                lines = (proc.stdout + proc.stderr).decode("utf-8", errors="replace").splitlines()
                entry["version"] = lines[0] if lines else None
                if proc.returncode:
                    entry["version_exit_code"] = proc.returncode
            except (OSError, subprocess.SubprocessError) as exc:
                entry["error"] = str(exc)
            if name == "tesseract":
                entry["languages"] = installed_languages(path)
        commands[name] = entry
    return {"python": sys.version.split()[0], "modules": modules, "commands": commands}


if __name__ == "__main__":
    print(json.dumps(probe(), indent=2, ensure_ascii=False))
