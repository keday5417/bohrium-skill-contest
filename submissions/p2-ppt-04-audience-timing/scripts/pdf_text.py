"""Limited text recovery for ordinary PDF page streams, including P04 CID fonts."""
import re
import zlib


def stream(obj):
    match = re.search(rb'\bstream\r?\n(.*?)\r?\n?endstream', obj, re.S)
    if not match:
        return b''
    data = match[1]
    if b'/FlateDecode' in obj[:match.start()]:
        try:
            decoder = zlib.decompressobj()
            data = decoder.decompress(data, 16*1024**2)
            if not decoder.eof:
                return b''
        except zlib.error:
            return b''
    return data


STRING = rb'\((?:\\.|[^\\()]|\([^()]*\))*\)|<[0-9a-fA-F\s]+>'
TOKEN = re.compile(rb'/([\w.+-]+)\s+[\d.-]+\s+Tf|(' + STRING + rb')\s*Tj|\[((?:' +
                   STRING + rb'|[\d\s.+-])*)\]\s*TJ|(?:T\*|\bT[dDm])', re.S)


def literal(token, cmap):
    if token.startswith(b'<'):
        raw = bytes.fromhex(token[1:-1].decode())
    else:
        def escape(m):
            v = m[1]
            if v.isdigit():
                return bytes([int(v, 8) % 256])
            return {b'n': b'\n', b't': b'\t', b'r': b'\r', b'\n': b'', b'\r\n': b''}.get(v, v)
        raw = re.sub(rb'\\([0-7]{1,3}|\r\n|.)', escape, token[1:-1], flags=re.S)
    if cmap:
        step = len(next(iter(cmap)))
        return ''.join(cmap.get(raw[i:i+step], '�') for i in range(0, len(raw), step))
    if raw.startswith(b'\xfe\xff') or b'\0' in raw:
        return raw.decode('utf-16-be', 'replace').lstrip('\ufeff')
    try:
        return raw.decode()
    except UnicodeError:
        return raw.decode('cp1252', 'replace')


def extract_pdf(path):
    data = path.read_bytes()
    objects = {k: v for k,v in re.findall(rb'(\d+)\s+\d+\s+obj\b(.*?)endobj', data, re.S)}
    def refs(block):
        return [objects.get(k,b'') for k in re.findall(rb'(\d+)\s+\d+\s+R\b',block)]
    def ordered(obj, depth=0):
        if depth > 32:
            return
        if re.search(rb'/Type\s*/Page\b', obj):
            yield obj
        elif (kids := re.search(rb'/Kids\s*\[(.*?)\]',obj,re.S)):
            for child in refs(kids[1]):
                yield from ordered(child, depth+1)
    catalog = next((v for v in objects.values() if re.search(rb'/Type\s*/Catalog\b',v)), b'')
    root = re.search(rb'/Pages\s+(\d+)\s+\d+\s+R',catalog)
    pages = list(ordered(objects.get(root[1],b''))) if root else []
    pages = pages or [v for v in objects.values() if re.search(rb'/Type\s*/Page\b',v)]
    output = []
    for page in pages or [b'']:
        contents = re.search(rb'/Contents\s*(\[.*?\]|\d+\s+\d+\s+R)',page,re.S)
        blocks = refs(contents[1]) if contents else [page] if page else objects.values()
        resources = page
        for name in (b'Resources', b'Font'):
            ref = re.search(rb'/'+name+rb'\s+(\d+)\s+\d+\s+R',resources)
            if ref:
                resources += objects.get(ref[1], b'')
        fonts = {}
        for name,k in re.findall(rb'/([\w.+-]+)\s+(\d+)\s+\d+\s+R',resources):
            mapping = re.search(rb'/ToUnicode\s+(\d+)\s+\d+\s+R',objects.get(k,b''))
            if mapping:
                cmap = stream(objects.get(mapping[1],b''))
                fonts[name] = {bytes.fromhex(a.decode()): bytes.fromhex(b.decode()).decode('utf-16-be','replace')
                               for block in re.findall(rb'beginbfchar(.*?)endbfchar',cmap,re.S)
                               for a,b in re.findall(rb'<(\w+)>\s*<(\w+)>',block)}
        lines = []
        for block in blocks:
            body = stream(block)
            if b'Tj' not in body and b'TJ' not in body:
                continue
            font = None
            for m in TOKEN.finditer(body):
                if m[1]:
                    font = fonts.get(m[1])
                elif m[2] or m[3]:
                    tokens = [m[2]] if m[2] else re.findall(STRING,m[3],re.S)
                    lines.append(''.join(literal(t,font) for t in tokens))
                elif lines and lines[-1] != '\n':
                    lines.append('\n')
            lines.append('\n')
        output.append(''.join(lines).strip())
    return output
