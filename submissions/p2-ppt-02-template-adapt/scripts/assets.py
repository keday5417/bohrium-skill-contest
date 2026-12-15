"""Asset validation and native image dimensions without imaging libraries."""

import io
import math
from pathlib import Path
import re
import struct

from opc import local, parse


MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
        "bmp": "image/bmp", "tif": "image/tiff", "tiff": "image/tiff", "svg": "image/svg+xml",
        "emf": "image/x-emf", "wmf": "image/x-wmf"}
VECTORS = {"svg", "emf", "wmf"}


def resolve_input(root, name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError("A case file path must be a nonempty POSIX path")
    root = Path(root).resolve()
    ref = Path(name)
    if ".." in ref.parts:
        raise ValueError(f"Case path traverses its input root: {name}")
    path = (root / ref).resolve()
    if root not in path.parents:
        raise ValueError(f"Case file lies outside its input root: {name}")
    if not path.is_file():
        raise FileNotFoundError(f"Case file unavailable: {name}")
    return path


def jpeg_dimensions(data):
    if data[:2] != b"\xff\xd8":
        raise ValueError("Invalid JPEG signature")
    stream = io.BytesIO(data)
    stream.seek(2)
    while stream.read(1) == b"\xff":
        tag = stream.read(1)
        while tag == b"\xff":
            tag = stream.read(1)
        if not tag or tag[0] in {0, 0xDA, 0xD9}:
            break
        if tag[0] in {1, *range(0xD0, 0xD8)}:
            continue
        length = int.from_bytes(stream.read(2), "big")
        if length < 2:
            break
        if tag[0] in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            height, width = struct.unpack(">HH", stream.read(5)[1:])
            return width, height
        stream.seek(length - 2, io.SEEK_CUR)
    raise ValueError("JPEG dimensions unavailable")


def tiff_dimensions(data):
    endian = "<" if data[:2] == b"II" else ">" if data[:2] == b"MM" else None
    if not endian or struct.unpack_from(endian + "H", data, 2)[0] != 42:
        raise ValueError("Unsupported TIFF header")
    offset = struct.unpack_from(endian + "I", data, 4)[0]
    count = struct.unpack_from(endian + "H", data, offset)[0]
    result = {}
    for index in range(count):
        start = offset + 2 + 12 * index
        tag, kind, matches = struct.unpack_from(endian + "HHI", data, start)
        if tag in {256, 257} and matches == 1 and kind in {3, 4}:
            result[tag] = struct.unpack_from(endian + ("H" if kind == 3 else "I"), data, start + 8)[0]
    return result.get(256, 0), result.get(257, 0)


def svg_dimensions(data):
    root = parse(data)
    if root.tag != "{http://www.w3.org/2000/svg}svg":
        raise ValueError("Invalid SVG root")
    for item in root.iter():
        tag = local(item.tag).casefold()
        if tag in {"script", "foreignobject", "iframe", "object", "embed"}:
            raise ValueError("Unsupported active SVG element")
        for key, value in item.attrib.items():
            name = local(key).casefold()
            if name.startswith("on") or (name == "href" and not value.startswith(
                ("#", "data:image/png;base64,", "data:image/jpeg;base64,")
            )):
                raise ValueError("SVG links outside the figure")
        for value in [*item.attrib.values(), item.text if tag == "style" else ""]:
            if value and ("@import" in value.casefold() or any(
                not match.strip(" '\t\r\n\"").startswith("#")
                for match in re.findall(r"url\s*\(([^)]*)\)", value, re.I)
            )):
                raise ValueError("SVG CSS links outside the figure")
    scale = {"": 1, "px": 1, "in": 96, "pt": 96 / 72, "pc": 16, "cm": 96 / 2.54, "mm": 96 / 25.4}
    result = []
    for key in ("width", "height"):
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?|\.\d+)\s*(px|in|pt|pc|cm|mm)?\s*", root.get(key, ""), re.I)
        result.append(float(match[1]) * scale[(match[2] or "").casefold()] if match else 0)
    if all(result):
        return tuple(result)
    values = re.split(r"[,\s]+", root.get("viewBox", "").strip())
    if len(values) == 4:
        return float(values[2]), float(values[3])
    return 0, 0


def image_size(data, ext):
    try:
        if ext == "png":
            if data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" or not data.endswith(bytes.fromhex("49454e44ae426082")):
                raise ValueError("Invalid PNG header or IEND")
            result = struct.unpack_from(">II", data, 16)
        elif ext in {"jpg", "jpeg"}:
            result = jpeg_dimensions(data)
        elif ext == "svg":
            result = svg_dimensions(data)
        elif ext == "gif" and data[:6] in {b"GIF87a", b"GIF89a"}:
            result = struct.unpack_from("<HH", data, 6)
        elif ext == "bmp" and data[:2] == b"BM":
            if struct.unpack_from("<I", data, 14)[0] == 12:
                result = struct.unpack_from("<HH", data, 18)
            else:
                w, h = struct.unpack_from("<ii", data, 18)
                result = w, abs(h)
        elif ext in {"tif", "tiff"}:
            result = tiff_dimensions(data)
        elif ext == "emf" and data[40:44] == b" EMF":
            x, y, right, bottom = struct.unpack_from("<iiii", data, 24)
            if right <= x or bottom <= y:
                x, y, right, bottom = struct.unpack_from("<iiii", data, 8)
            result = right - x, bottom - y
        elif ext == "wmf" and data[:4] == b"\xd7\xcd\xc6\x9a":
            x, y, right, bottom = struct.unpack_from("<hhhh", data, 6)
            result = right - x, bottom - y
        else:
            raise ValueError(f"Unsupported or malformed image format: {ext}")
    except (OverflowError, struct.error) as exc:
        raise ValueError(f"Truncated {ext} image") from exc
    if any(not math.isfinite(value) or not 0 < value < 10**8 for value in result):
        raise ValueError(f"Invalid {ext} image dimensions")
    return tuple(result)


def from_blob(data, ext, fallback=None):
    ext = ext.casefold()
    dimensions = image_size(data, ext)
    if fallback:
        if fallback["extension"] in VECTORS:
            raise ValueError("A vector fallback must be a raster image")
        fw, fh = fallback["size"]
        if abs(dimensions[0] * fh / (dimensions[1] * fw) - 1) > 0.02:
            raise ValueError("Raster fallback has a different aspect ratio")
    return {"data": data, "extension": ext, "size": dimensions,
            "asset_type": "vector" if ext in VECTORS else "raster", "fallback": fallback}


def from_file(root, item):
    def read(name):
        path = resolve_input(root, name)
        if path.stat().st_size > 72 * 1024**2:
            raise ValueError(f"Image exceeds read limit: {path.name}")
        return path.read_bytes(), path.suffix[1:].casefold()
    fallback = from_blob(*read(item["fallback_path"])) if item.get("fallback_path") else None
    return from_blob(*read(item.get("path")), fallback=fallback)

