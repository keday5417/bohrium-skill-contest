"""Editable PresentationML creation and template/starter adaptation over OPC ZIP parts."""

from pathlib import Path, PurePosixPath
import hashlib
import io
import math
import posixpath
import re
import struct
import tempfile
import unicodedata
from urllib.parse import quote, unquote, urlsplit
from uuid import NAMESPACE_URL, uuid5
from xml.dom import minidom
import xml.etree.ElementTree as ET
import zipfile


P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
ASVG = 'http://schemas.microsoft.com/office/drawing/2016/SVG/main'
NS = {'p': P, 'a': A, 'r': R}
for prefix, uri in {**NS, 'asvg': ASVG}.items():
    ET.register_namespace(prefix, uri)

EMU = 914400
PT = 12700
WIDTH, HEIGHT = 12192000, 6858000
PRES = 'ppt/presentation.xml'
TYPES = '[Content_Types].xml'
SLIDE_CT = 'application/vnd.openxmlformats-officedocument.presentationml.'
THEME_CT = 'application/vnd.openxmlformats-officedocument.theme+xml'
IMAGE_TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'svg': 'image/svg+xml'}
TITLE_TYPES = {'title', 'ctrTitle'}
BODY_TYPES = {'obj', 'body', 'subTitle', 'pic', 'tbl'}
FOOTER_TYPES = {'ftr', 'dt', 'sldNum', 'hdr'}


def _q(prefix, name):
    return '{' + NS[prefix] + '}' + name


def _sub(parent, name, attrs=None):
    prefix, local = name.split(':')
    return ET.SubElement(parent, _q(prefix, local), attrs or {})


def _xml(node):
    return ET.tostring(node, encoding='utf-8', xml_declaration=True)


def _root(prefix, local, **attrs):
    return ET.Element(_q(prefix, local), attrs)


def _safe_xml(data):
    if re.search(br'<!\s*(?:DOCTYPE|ENTITY)\b', data.replace(b'\0', b''), re.I):
        raise ValueError('DTD/entity declarations are unsupported in Office XML')
    return ET.fromstring(data)


def _dom(data):
    _safe_xml(data)
    return minidom.parseString(data)


def _dom_children(node, uri, name):
    return [child for child in node.childNodes if child.namespaceURI == uri and child.localName == name]


def _dom_add(node, uri, name, attrs=None):
    prefix = node.prefix if node.namespaceURI == uri else None
    qualified = f'{prefix}:{name}' if prefix else name
    child = node.ownerDocument.createElementNS(uri, qualified)
    for key, value in (attrs or {}).items():
        child.setAttribute(key, str(value))
    node.appendChild(child)
    return child


def _list_element(doc, name):
    root = doc.documentElement
    found = _dom_children(root, P, name)
    if found:
        return found[0]
    sequence = ['sldMasterIdLst', 'notesMasterIdLst', 'handoutMasterIdLst', 'sldIdLst',
                'sldSz', 'notesSz', 'smartTags', 'embeddedFontLst', 'custShowLst',
                'photoAlbum', 'custDataLst', 'kinsoku', 'defaultTextStyle', 'extLst']
    before = next((child for child in root.childNodes if child.namespaceURI == P and
                   child.localName in sequence[sequence.index(name) + 1:]), None)
    node = _dom_add(root, P, name)
    root.insertBefore(node, before)
    return node


def _relationship_id(doc, child, rid):
    prefix = next((doc.documentElement.attributes.item(index).localName
                   for index in range(doc.documentElement.attributes.length)
                   if doc.documentElement.attributes.item(index).value == R and
                   doc.documentElement.attributes.item(index).prefix == 'xmlns'), 'r')
    child.setAttributeNS(R, f'{prefix}:id', rid)
    if not doc.documentElement.hasAttribute('xmlns:' + prefix):
        child.setAttribute('xmlns:' + prefix, R)


def _rels_name(part):
    if not part:
        return '_rels/.rels'
    folder, filename = posixpath.split(part)
    return posixpath.join(folder, '_rels', filename + '.rels')


def _target(part, value):
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or parsed.query:
        raise ValueError(f'invalid internal relationship target: {value}')
    path = unquote(parsed.path)
    if '\\' in path:
        raise ValueError(f'invalid relationship target: {value}')
    if not path:
        return part
    normalized = posixpath.normpath(path.lstrip('/') if path.startswith('/') else
                                    posixpath.join(posixpath.dirname(part), path))
    if normalized in {'', '.', '..'} or normalized.startswith('../'):
        raise ValueError(f'relationship leaves package: {value}')
    return normalized


def _relative(part, target):
    return quote(posixpath.relpath(target, posixpath.dirname(part) or '.'), safe="/!$&'()+,-.;=@_~")


def _rel_xml(relations):
    doc = minidom.getDOMImplementation().createDocument(REL, 'Relationships', None)
    root = doc.documentElement
    root.setAttribute('xmlns', REL)
    for rid, label, target in relations:
        _dom_add(root, REL, 'Relationship', {'Id': rid, 'Type': R + '/' + label, 'Target': target})
    return doc.toxml(encoding='utf-8')


class Package:
    def __init__(self, parts):
        self.parts = parts
        self.types = _dom(parts[TYPES])

    @classmethod
    def read(cls, path):
        with zipfile.ZipFile(path) as archive:
            files = [info for info in archive.infolist() if not info.is_dir()]
            if (sum(info.file_size for info in files) > 250 * 1024**2 or len(files) > 20000 or
                    any(info.file_size > 100 * 1024**2 for info in files)):
                raise ValueError('Office package exceeds safe expanded read limit')
            names = [entry.filename for entry in files]
            if (len(set(names)) != len(names) or any('\\' in name or
                    PurePosixPath(name).is_absolute() or '..' in PurePosixPath(name).parts
                    or name != posixpath.normpath(name) for name in names)):
                raise ValueError('Office package has duplicate or unsafe part names')
            return cls({entry.filename: archive.read(entry) for entry in files})

    def root(self, part):
        return _safe_xml(self.parts[part])

    def relationships(self, part):
        data = self.parts.get(_rels_name(part))
        result = {}
        if data is not None:
            for rel in _safe_xml(data):
                rid, kind, target = (rel.attrib[key] for key in ('Id', 'Type', 'Target'))
                if rid in result:
                    raise ValueError(f'duplicate relationship {rid} in {part}')
                result[rid] = {'kind': kind.rsplit('/', 1)[-1],
                               'part': None if rel.get('TargetMode') == 'External' else _target(part, target)}
        return result

    def linked(self, part, kind):
        return [rel['part'] for rel in self.relationships(part).values()
                if rel['kind'] == kind and rel['part'] is not None]

    def set_relationship(self, part, label, target, replace=False):
        name = _rels_name(part)
        doc = _dom(self.parts.get(name) or _rel_xml([]))
        root = doc.documentElement
        nodes = _dom_children(root, REL, 'Relationship')
        same = [node for node in nodes if node.getAttribute('Type').endswith('/' + label)
                and node.getAttribute('TargetMode') != 'External']
        if replace and same:
            node = same[0]
            node.setAttribute('Target', _relative(part, target))
            for extra in same[1:]:
                root.removeChild(extra)
        else:
            used = {node.getAttribute('Id') for node in nodes}
            index = 1
            while f'rId{index}' in used:
                index += 1
            node = _dom_add(root, REL, 'Relationship', {'Id': f'rId{index}', 'Type': R + '/' + label,
                                                        'Target': _relative(part, target)})
        self.parts[name] = doc.toxml(encoding='utf-8')
        return node.getAttribute('Id')

    def content_type(self, part):
        root = self.types.documentElement
        for child in _dom_children(root, CT, 'Override'):
            if unquote(child.getAttribute('PartName')).lstrip('/') == part:
                return child.getAttribute('ContentType')
        ext = part.rsplit('.', 1)[-1].casefold()
        for child in _dom_children(root, CT, 'Default'):
            if child.getAttribute('Extension').casefold() == ext:
                return child.getAttribute('ContentType')
        return None

    def add(self, part, data, content_type=None):
        self.parts[part] = data
        if content_type and self.content_type(part) != content_type:
            root = self.types.documentElement
            for child in _dom_children(root, CT, 'Override'):
                if unquote(child.getAttribute('PartName')).lstrip('/') == part:
                    child.setAttribute('ContentType', content_type)
                    return
            _dom_add(root, CT, 'Override', {'PartName': '/' + quote(part, safe="/!$&'()+,-.;=@_~"),
                                            'ContentType': content_type})

    def next_name(self, directory, stem, suffix='xml'):
        index = 1
        while f'{directory}/{stem}{index}.{suffix}' in self.parts:
            index += 1
        return f'{directory}/{stem}{index}.{suffix}'

    def write(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(prefix='.p01-', suffix='.pptx', dir=destination.parent, delete=False)
        path = Path(handle.name)
        handle.close()
        try:
            with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
                self.parts[TYPES] = self.types.toxml(encoding='utf-8')
                for name in sorted(self.parts):
                    info = zipfile.ZipInfo(name)
                    info.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(info, self.parts[name])
            path.replace(destination)
        finally:
            path.unlink(missing_ok=True)


def _bbox(shape):
    for path in ('p:spPr/a:xfrm', 'p:xfrm', 'p:grpSpPr/a:xfrm'):
        xfrm = shape.find(path, NS)
        if xfrm is not None:
            off, ext = xfrm.find('a:off', NS), xfrm.find('a:ext', NS)
            if off is not None and ext is not None:
                return [int(off.get('x', 0)), int(off.get('y', 0)),
                        int(ext.get('cx', 0)), int(ext.get('cy', 0))]
    return None


def _shape_tree(root):
    return root.find('p:cSld/p:spTree', NS)


def _shown_shapes(root):
    tree = _shape_tree(root)
    return list(tree) if tree is not None else []


def _get_placeholder(shape):
    placeholder = shape.find('./*/p:nvPr/p:ph', NS)
    if placeholder is None:
        return None
    field = shape.find('.//a:fld', NS)
    return {'type': placeholder.get('type', 'obj'), 'idx': int(placeholder.get('idx', '0')),
            'bbox_emu': _bbox(shape), 'attributes': dict(placeholder.attrib),
            'text': '\n'.join(''.join(node.itertext()) for node in shape.findall('.//a:t', NS)),
            'style': _placeholder_style(shape), 'field_type': field.get('type') if field is not None else None}


def _placeholder_list(root):
    return [item for item in map(_get_placeholder, _shown_shapes(root)) if item is not None]


def _match_placeholder(item, inherited, by_index=False):
    kind = item['type']
    same = next((other for other in inherited if other['idx'] == item['idx'] and other['type'] == kind), None)
    if same:
        return same
    if by_index:
        return next((other for other in inherited if other['idx'] == item['idx']), None)
    family = TITLE_TYPES if kind in TITLE_TYPES else {'body', 'obj'} if kind == 'obj' else {kind}
    return next((other for other in inherited if other['type'] in family), None)


def _effective_placeholders(root, inherited, by_index=False):
    result = []
    for item in _placeholder_list(root):
        ancestor = _match_placeholder(item, inherited, by_index)
        if ancestor:
            if item['bbox_emu'] is None:
                item['bbox_emu'] = ancestor['bbox_emu']
            item['style'] = {**ancestor.get('style', {}), **item['style']}
        result.append(item)
    return result


def _run_style(run):
    if run is None:
        return {}
    result = {}
    if run.get('sz', '').isdecimal():
        result['font_pt'] = int(run.attrib['sz']) / 100
    if 'b' in run.attrib:
        result['bold'] = run.get('b') in {'1', 'true'}
    for field in ('latin', 'ea', 'cs'):
        font = run.find('a:' + field, NS)
        if font is not None and font.get('typeface'):
            result[field] = font.get('typeface')
    solid = run.find('a:solidFill', NS)
    if solid is not None and len(solid):
        result['fill_xml'] = ET.tostring(solid, encoding='unicode')
    return result


def _placeholder_style(shape):
    result = {}
    for path in ('p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr', 'p:txBody/a:p/a:pPr/a:defRPr',
                 'p:txBody/a:p/a:endParaRPr', 'p:txBody/a:p/a:r/a:rPr'):
        result.update(_run_style(shape.find(path, NS)))
    for path in ('p:txBody/a:lstStyle/a:lvl1pPr', 'p:txBody/a:p/a:pPr'):
        paragraph = shape.find(path, NS)
        if paragraph is not None and paragraph.get('algn') in {'l', 'ctr', 'r', 'just'}:
            result['align'] = paragraph.get('algn')
    props = shape.find('p:txBody/a:bodyPr', NS)
    if props is not None:
        result.update({key: int(props.attrib[key]) for key in ('lIns', 'tIns', 'rIns', 'bIns')
                       if props.get(key, '').isdecimal()})
        if props.get('anchor') in {'t', 'ctr', 'b'}:
            result['anchor'] = props.get('anchor')
    return result


def _master_placeholders(master):
    placeholders = _placeholder_list(master)
    for placeholder in placeholders:
        kind = placeholder['type']
        style_name = 'titleStyle' if kind in TITLE_TYPES else 'bodyStyle' if kind in BODY_TYPES else 'otherStyle'
        style = master.find(f'p:txStyles/p:{style_name}/a:lvl1pPr', NS)
        if style is not None:
            defaults = _run_style(style.find('a:defRPr', NS))
            if style.get('algn') in {'l', 'ctr', 'r', 'just'}:
                defaults['align'] = style.get('algn')
            placeholder['style'] = {**defaults, **placeholder['style']}
    return placeholders


def _theme_info(package, part):
    root = package.root(part)
    colors = {}
    for item in root.findall('a:themeElements/a:clrScheme/*', NS):
        if len(item):
            color = item[0]
            value = color.get('val') if color.tag == _q('a', 'srgbClr') else color.get('lastClr')
            if value:
                colors[item.tag.rsplit('}', 1)[-1]] = value
    fonts = {}
    for role in ('majorFont', 'minorFont'):
        font = root.find(f'a:themeElements/a:fontScheme/a:{role}', NS)
        if font is not None:
            fonts[role] = {item.tag.rsplit('}', 1)[-1]: item.get('typeface') for item in font
                           if item.get('typeface') and item.tag in {_q('a', name) for name in ('latin', 'ea', 'cs')}}
    return {'part': part, 'name': root.get('name', ''), 'colors': colors, 'fonts': fonts}


def _inspect(package):
    presentation_parts = package.linked('', 'officeDocument')
    part = presentation_parts[0] if presentation_parts else PRES
    root = package.root(part)
    sz = root.find('p:sldSz', NS)
    if sz is None:
        width, height = WIDTH, HEIGHT
    else:
        width, height = int(sz.attrib['cx']), int(sz.attrib['cy'])
    if width < EMU or height < EMU:
        raise ValueError('presentation slide size is too small or invalid')
    relations = package.relationships(part)
    masters, layouts, themes = [], [], {}
    for item in root.findall('p:sldMasterIdLst/p:sldMasterId', NS):
        master_part = relations[item.attrib[_q('r', 'id')]]['part']
        master = package.root(master_part)
        placeholders = _master_placeholders(master)
        theme_parts = package.linked(master_part, 'theme')
        for theme_part in theme_parts:
            themes[theme_part] = _theme_info(package, theme_part)
        layout_parts = package.linked(master_part, 'slideLayout')
        masters.append({'part': master_part, 'layouts': layout_parts, 'themes': theme_parts,
                        'placeholders': placeholders})
        for layout_part in layout_parts:
            layout = package.root(layout_part)
            common = layout.find('p:cSld', NS)
            layouts.append({'part': layout_part, 'master': master_part,
                            'type': layout.get('type', 'cust'),
                            'name': common.get('name', '') if common is not None else '',
                            'placeholders': _effective_placeholders(layout, placeholders)})
    slides = []
    for item in root.findall('p:sldIdLst/p:sldId', NS):
        rid = item.attrib[_q('r', 'id')]
        slide_part = relations[rid]['part']
        slide = package.root(slide_part)
        layout_part = next(iter(package.linked(slide_part, 'slideLayout')), None)
        layout = next((entry for entry in layouts if entry['part'] == layout_part), {})
        slides.append({'part': slide_part, 'presentation_id': int(item.attrib['id']),
                       'relationship_id': rid, 'layout': layout_part,
                       'notes_part': next(iter(package.linked(slide_part, 'notesSlide')), None),
                       'placeholders': _effective_placeholders(slide, layout.get('placeholders', []), True)})
    return {'presentation': part, 'slide_size': {'cx': width, 'cy': height},
            'masters': masters, 'layouts': layouts, 'themes': list(themes.values()), 'slides': slides}


def inspect_template(path):
    """Read the actual presentation size, ordered slides, masters, layouts and themes."""
    return _inspect(Package.read(path))


def _xfrm(parent, bbox, prefix='a'):
    x, y, width, height = bbox
    cross = _sub(parent, f'{prefix}:xfrm')
    _sub(cross, 'a:off', {'x': str(x), 'y': str(y)})
    _sub(cross, 'a:ext', {'cx': str(width), 'cy': str(height)})
    return cross


def _sheet(root, name=None):
    common = _sub(root, 'p:cSld', {'name': name} if name else None)
    tree = _sub(common, 'p:spTree')
    nv = _sub(tree, 'p:nvGrpSpPr')
    _sub(nv, 'p:cNvPr', {'id': '1', 'name': ''})
    _sub(nv, 'p:cNvGrpSpPr')
    _sub(nv, 'p:nvPr')
    cross = _xfrm(_sub(tree, 'p:grpSpPr'), (0, 0, 0, 0))
    _sub(cross, 'a:chOff', {'x': '0', 'y': '0'})
    _sub(cross, 'a:chExt', {'cx': '0', 'cy': '0'})
    return tree


def _scheme(parent, role, transform=None):
    color = _sub(_sub(parent, 'a:solidFill'), 'a:schemeClr', {'val': role})
    if transform:
        _sub(color, 'a:' + transform[0], {'val': transform[1]})
    return color


def _cover_args(language):
    lang = str(language or '')
    key = lang.lower()
    if key.startswith('zh') or 'chinese' in key or '中文' in key or '汉语' in key:
        return 'zh-CN', '证据', '材料定位', '视觉材料见证据映射', '其余内容见备注'
    return (lang if re.fullmatch(r'[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*', lang) else 'en-US',
            'Evidence', 'Source location', 'See evidence map for visuals', 'Continued in notes')


def _text_body(parent, name, lines, size, *, color='tx1', bold=False, title=False,
               bullet_from=None, insets=(0, 0, 0, 0), language='en-US', align='l', style=None):
    style = style or {}
    body = _sub(parent, name)
    left, top, right, bottom = insets
    props = _sub(body, 'a:bodyPr', {'lIns': str(left), 'tIns': str(top), 'rIns': str(right),
                                  'bIns': str(bottom), 'wrap': 'square', 'anchor': style.get('anchor', 't')})
    _sub(props, 'a:noAutofit')
    _sub(body, 'a:lstStyle')
    for index, line in enumerate(lines or ['']):
        para = _sub(body, 'a:p')
        is_bullet = bullet_from is not None and index >= bullet_from
        alignment = style.get('align', align)
        pp = _sub(para, 'a:pPr', {'algn': alignment, 'marL': '254000', 'indent': '-203200'} if is_bullet
                  else {'algn': alignment, 'marL': '0', 'indent': '0'})
        _sub(_sub(pp, 'a:lnSpc'), 'a:spcPct', {'val': '115000'})
        _sub(pp, 'a:buChar' if is_bullet else 'a:buNone', {'char': '•'} if is_bullet else None)
        run = _sub(para, 'a:r')
        font_size = str(int(size * 100))
        rp = _sub(run, 'a:rPr', {'lang': language, 'sz': font_size,
                               'b': '1' if style.get('bold', bold) or (bullet_from and index == 0) else '0'})
        if style.get('fill_xml'):
            rp.append(_safe_xml(style['fill_xml'].encode('utf-8')))
        else:
            _scheme(rp, color)
        for category, suffix in (('latin', 'lt'), ('ea', 'ea'), ('cs', 'cs')):
            default_family = f"+{'mj' if title else 'mn'}-{suffix}"
            _sub(rp, 'a:' + category, {'typeface': style.get(category, default_family)})
        _sub(run, 'a:t').text = line
        _sub(para, 'a:endParaRPr', {'lang': language, 'sz': font_size})
    return body


def _shape(tree, shape_id, name, bbox, *, lines=None, size=18, color='tx1',
           bold=False, title=False, placeholder=None, fill=None, bullet_from=None,
           language='en-US', align='l', style=None):
    shape = _sub(tree, 'p:sp')
    nv = _sub(shape, 'p:nvSpPr')
    _sub(nv, 'p:cNvPr', {'id': str(shape_id), 'name': name})
    _sub(nv, 'p:cNvSpPr', {'txBox': '1'} if placeholder is None and lines is not None else None)
    props = _sub(nv, 'p:nvPr')
    if placeholder is not None:
        _sub(props, 'p:ph', placeholder)
    sppr = _sub(shape, 'p:spPr')
    if bbox is not None:
        _xfrm(sppr, bbox)
        if placeholder is None:
            _sub(_sub(sppr, 'a:prstGeom', {'prst': 'rect'}), 'a:avLst')
    if fill is not None:
        _scheme(sppr, fill)
    if placeholder is None:
        if fill is None:
            _sub(sppr, 'a:noFill')
        _sub(_sub(sppr, 'a:ln'), 'a:noFill')
    if lines is not None:
        style = style or {}
        _text_body(shape, 'p:txBody', lines, size, color=color, bold=bold, title=title,
                   bullet_from=bullet_from, language=language, align=align, style=style,
                   insets=_style_insets(style))
    return shape


def _clrmap(root):
    attrs = {'bg1': 'lt1', 'tx1': 'dk1', 'bg2': 'lt2', 'tx2': 'dk2'}
    attrs.update({key: key for key in ('accent1', 'accent2', 'accent3', 'accent4',
                                     'accent5', 'accent6', 'hlink', 'folHlink')})
    return _sub(root, 'p:clrMap', attrs)


def _clr_override(root):
    _sub(_sub(root, 'p:clrMapOvr'), 'a:masterClrMapping')


def _make_theme(accent, font):
    root = _root('a', 'theme', name='Academic Theme')
    sections = _sub(root, 'a:themeElements')
    palette = _sub(sections, 'a:clrScheme', {'name': 'Academic'} )
    for key, value in {'dk1': '172D3B', 'lt1': 'FFFFFF', 'dk2': '445B68', 'lt2': 'F1F7F9',
                       'accent1': accent, 'accent2': '36558F', 'accent3': 'A65D31',
                       'accent4': '4B7077', 'accent5': '775989', 'accent6': '537947',
                       'hlink': '245987', 'folHlink': '674F75'}.items():
        _sub(_sub(palette, 'a:' + key), 'a:srgbClr', {'val': value})
    fonts = _sub(sections, 'a:fontScheme', {'name': 'Academic'})
    for role in ('majorFont', 'minorFont'):
        font_set = _sub(fonts, 'a:' + role)
        _sub(font_set, 'a:latin', {'typeface': font})
        _sub(font_set, 'a:ea', {'typeface': ''})
        _sub(font_set, 'a:cs', {'typeface': ''})
        for script, family in (('Hans', 'Microsoft YaHei'), ('Hant', 'Microsoft JhengHei'), ('Jpan', 'Yu Gothic')):
            _sub(font_set, 'a:font', {'script': script, 'typeface': family})
    styles = _sub(sections, 'a:fmtScheme', {'name': 'Academic'})
    fill = _sub(styles, 'a:fillStyleLst')
    for transform in (None, ('tint', '80000'), ('shade', '80000')):
        _scheme(fill, 'phClr', transform)
    lines = _sub(styles, 'a:lnStyleLst')
    for width in ('6350', '12700', '19050'):
        line = _sub(lines, 'a:ln', {'w': width, 'cap': 'flat', 'cmpd': 'sng', 'algn': 'ctr'})
        _scheme(line, 'phClr')
        _sub(line, 'a:prstDash', {'val': 'solid'})
    effects = _sub(styles, 'a:effectStyleLst')
    for _ in range(3):
        _sub(_sub(effects, 'a:effectStyle'), 'a:effectLst')
    backs = _sub(styles, 'a:bgFillStyleLst')
    for transform in (None, ('tint', '95000'), ('shade', '85000')):
        _scheme(backs, 'phClr', transform)
    return _xml(root)


def _make_master(width, height, footer):
    root = _root('p', 'sldMaster')
    tree = _sheet(root, 'Academic Presentation Master')
    margin = width // 16
    _shape(tree, 2, 'Theme accent line', (margin, height // 19, width // 7, height // 140), fill='accent1')
    _shape(tree, 3, 'Footer separator', (margin, height * 91 // 100, width - 2 * margin, height // 380), fill='accent1')
    if footer:
        _shape(tree, 4, 'Template footer', (margin, height * 93 // 100, width * 55 // 100, height // 24),
               lines=[footer], size=10, color='tx2')
    _shape(tree, 5, 'Title placeholder', (margin, height // 9, width - 2 * margin, height // 6),
           lines=[''], size=32, title=True, placeholder={'type': 'title'})
    _shape(tree, 6, 'Content placeholder', (margin, height * 29 // 100, width - 2 * margin, height * 58 // 100),
           lines=[''], placeholder={'type': 'body', 'idx': '1'})
    _clrmap(root)
    layout_list = _sub(root, 'p:sldLayoutIdLst')
    for index in (1, 2):
        _sub(layout_list, 'p:sldLayoutId', {'id': str(2147483648 + index), _q('r', 'id'): f'rId{index}'})
    _sub(root, 'p:hf', {'dt': '0', 'ftr': '1', 'sldNum': '1'})
    styles = _sub(root, 'p:txStyles')
    for name, size in (('titleStyle', '3200'), ('bodyStyle', '2000'), ('otherStyle', '1800')):
        _sub(_sub(_sub(styles, f'p:{name}'), 'a:lvl1pPr'), 'a:defRPr', {'sz': size})
    return _xml(root)


def _make_layout(width, height, cover):
    root = _root('p', 'sldLayout', type='title' if cover else 'obj', preserve='1')
    tree = _sheet(root, 'Academic Title' if cover else 'Academic Content')
    margin = width // 16
    title = (margin, height * 26 // 100, width - margin * 2, height * 26 // 100) if cover else None
    body = (margin, height * 56 // 100, width - margin * 2, height * 26 // 100) if cover else None
    _shape(tree, 2, 'Title placeholder', title, lines=[''], size=40 if cover else 32, title=True, bold=True,
           placeholder={'type': 'ctrTitle' if cover else 'title'})
    _shape(tree, 3, 'Content placeholder', body, lines=[''], size=23 if cover else 21,
           placeholder={'type': 'subTitle' if cover else 'obj', 'idx': '1'})
    _clr_override(root)
    return _xml(root)


def _fresh_package(width, height, accent, footer, font):
    if not re.fullmatch(r'(?i)[0-9a-f]{6}', accent):
        raise ValueError('accent must be a six-digit RGB value')
    if not 2 * EMU <= min(width, height) <= max(width, height) <= 56 * EMU:
        raise ValueError('unsupported custom slide dimensions')
    doc = minidom.getDOMImplementation().createDocument(CT, 'Types', None)
    types = doc.documentElement
    types.setAttribute('xmlns', CT)
    _dom_add(types, CT, 'Default', {'Extension': 'rels', 'ContentType': 'application/vnd.openxmlformats-package.relationships+xml'})
    _dom_add(types, CT, 'Default', {'Extension': 'xml', 'ContentType': 'application/xml'})
    package = Package({TYPES: doc.toxml(encoding='utf-8')})
    package.parts['_rels/.rels'] = _rel_xml([('rId1', 'officeDocument', PRES)])
    root = _root('p', 'presentation')
    masters = _sub(root, 'p:sldMasterIdLst')
    _sub(masters, 'p:sldMasterId', {'id': '2147483648', _q('r', 'id'): 'rId1'})
    _sub(root, 'p:sldSz', {'cx': str(width), 'cy': str(height)})
    _sub(root, 'p:notesSz', {'cx': str(6858000), 'cy': str(9144000)})
    _sub(root, 'p:defaultTextStyle')
    package.add(PRES, _xml(root), SLIDE_CT + 'presentation.main+xml')
    master = 'ppt/slideMasters/slideMaster1.xml'
    theme = 'ppt/theme/theme1.xml'
    package.parts[_rels_name(PRES)] = _rel_xml([('rId1', 'slideMaster', _relative(PRES, master))])
    package.add(master, _make_master(width, height, footer), SLIDE_CT + 'slideMaster+xml')
    package.add(theme, _make_theme(accent.upper(), font), THEME_CT)
    for index in (1, 2):
        layout = f'ppt/slideLayouts/slideLayout{index}.xml'
        package.add(layout, _make_layout(width, height, index == 1), SLIDE_CT + 'slideLayout+xml')
        package.set_relationship(master, 'slideLayout', layout)
        package.set_relationship(layout, 'slideMaster', master)
    package.set_relationship(master, 'theme', theme)
    return package


def create_template(destination, *, accent='167D86', footer='', font='Aptos', width=WIDTH, height=HEIGHT):
    """Create an illustrative editable template with two layouts and a theme footer."""
    package = _fresh_package(width, height, accent, footer, font)
    package.write(destination)
    return inspect_template(destination)


def _span(text, size):
    total = 0.0
    for character in text:
        if unicodedata.combining(character):
            continue
        if unicodedata.east_asian_width(character) in {'W', 'F'} or ord(character) > 0x1F000:
            total += 1.02
        elif character.isspace() or character in "iIl1!|'.,:;":
            total += 0.29
        elif character in 'MW@%&':
            total += 0.88
        else:
            total += 0.66 if character.isupper() else 0.56
    return total * size * PT


def _wrapped_lines(text, size, width):
    units = re.findall(r'[^\s\u2e80-\u9fff\uf900-\ufaff]+|[\u2e80-\u9fff\uf900-\ufaff]|\s+', text)
    lines, used = 1, 0.0
    for atom in units:
        atom_width = _span(atom, size)
        if atom.isspace():
            used = used + atom_width if used else 0.0
        elif atom_width > width:
            if used:
                lines += 1
            wrapped = max(1, math.ceil(atom_width / width))
            lines += wrapped - 1
            used = atom_width - (wrapped - 1) * width
        elif used + atom_width > width:
            lines += 1
            used = atom_width
        else:
            used += atom_width
    return lines


def _fit(lines, bbox, maximum, minimum, bullet_from=None, insets=(0, 0, 0, 0)):
    left, top, right, bottom = insets
    width = (bbox[2] - left - right) * 0.96
    height = bbox[3] - top - bottom
    if min(width, height) < 1:
        return None
    for size in range(maximum, minimum - 1, -1):
        count = sum(_wrapped_lines(line, size, max(1, width - (254000 if bullet_from is not None
                                                             and index >= bullet_from else 0)))
                    for index, line in enumerate(lines))
        if count * size * PT * 1.20 <= height:
            return size
    return None


def _style_insets(style):
    return tuple(style.get(key, 0) for key in ('lIns', 'tIns', 'rIns', 'bIns'))


def _sized_style(style, maximum, minimum):
    if style.get('font_pt'):
        nominal = max(8, min(96, int(style['font_pt'])))
        return nominal, min(nominal, minimum)
    return maximum, minimum


def _text(value):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', ' ', str(value or '')).strip()


def _clip_text(text, bbox, size, insets=(0, 0, 0, 0)):
    if _fit([text], bbox, size, size, insets=insets) is not None:
        return text
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if _fit([text[:middle].rstrip() + '…'], bbox, size, size, insets=insets) is None:
            high = middle - 1
        else:
            low = middle
    return text[:low].rstrip() + '…'


def _valid_bbox(box, width, height):
    return (box is not None and min(box[:2]) >= 0 and min(box[2:]) > 0 and
            box[0] + box[2] <= width and box[1] + box[3] <= height)


def _intersection(first, second):
    return (min(first[0] + first[2], second[0] + second[2]) - max(first[0], second[0]),
            min(first[1] + first[3], second[1] + second[3]) - max(first[1], second[1]))


def _overlaps(first, second, tolerance=0):
    return min(_intersection(first, second)) > tolerance


def _free_box(region, obstacles, minimum_width, minimum_height):
    x, y, width, height = region
    obstacles = [box for box in obstacles if _overlaps(region, box)]
    edges_x = sorted({x, x + width} | {min(x + width, max(x, edge)) for box in obstacles
                                      for edge in (box[0], box[0] + box[2])})
    edges_y = sorted({y, y + height} | {min(y + height, max(y, edge)) for box in obstacles
                                       for edge in (box[1], box[1] + box[3])})
    best = None
    for left_index, left in enumerate(edges_x):
        for right in edges_x[left_index + 1:]:
            if right - left < minimum_width:
                continue
            blocked = sorted((box[1], box[1] + box[3]) for box in obstacles
                             if box[0] < right and box[0] + box[2] > left)
            for top in edges_y:
                bottom = y + height
                for first, last in blocked:
                    if last <= top:
                        continue
                    bottom = first
                    break
                if bottom - top >= minimum_height:
                    candidate = (left, top, right - left, bottom - top)
                    if best is None or candidate[2] * candidate[3] > best[2] * best[3]:
                        best = candidate
    return best


def _part_obstacles(package, layout, width, height, starter_nodes=()):
    selected = package.root(layout['part'])
    source_nodes = _shown_shapes(selected)
    if selected.get('showMasterSp') not in {'0', 'false'}:
        source_nodes += _shown_shapes(package.root(layout['master']))
    regions = []
    for shape in list(source_nodes) + list(starter_nodes):
        ph = _get_placeholder(shape)
        bbox = _bbox(shape)
        if not _valid_bbox(bbox, width, height) or (ph and ph['type'] not in FOOTER_TYPES):
            continue
        text = ''.join(shape.itertext()).strip()
        is_visual = shape.tag in {_q('p', kind) for kind in ('pic', 'graphicFrame', 'grpSp')}
        # Large decorative background objects can intentionally sit behind content.
        if (text or ph or (is_visual and bbox[2] * bbox[3] < width * height * 0.55)):
            regions.append(bbox)
    return regions[:32]


def _cb(current, preferred, width, height, occupied, min_width, min_height):
    if (_valid_bbox(current, width, height) and current[2] >= min_width and current[3] >= min_height and
            not any(_overlaps(current, item) for item in occupied)):
        return tuple(current), True
    return _free_box(preferred, occupied, min_width, min_height), False


def _find_placeholder(layout, kinds, priority):
    options = [item for item in layout.get('placeholders', []) if item['type'] in kinds and item['bbox_emu']]
    return min(options, key=lambda item: priority.index(item['type'])) if options else None


def _asset_path(root, value):
    if not isinstance(value, str) or '\\' in value:
        raise ValueError('image path must be a relative POSIX path')
    logical = PurePosixPath(value)
    if logical.is_absolute() or '..' in logical.parts:
        raise ValueError('image path must stay in the case input directory')
    root = root.resolve()
    path = (root / value).resolve(strict=True)
    if root not in path.parents or not path.is_file() or path.stat().st_size > 50 * 1024**2:
        raise ValueError('image unreadable, outside input, or exceeds safe size limit')
    return path


def _svg_size(data):
    root = _safe_xml(data)
    if root.tag != '{http://www.w3.org/2000/svg}svg':
        raise ValueError('invalid SVG root')
    banned = {'script', 'foreignObject', 'iframe', 'object', 'embed'}
    for node in root.iter():
        if node.tag.rsplit('}', 1)[-1] in banned:
            raise ValueError('SVG has active content')
        fragments = list(node.attrib.values())
        if node.tag.rsplit('}', 1)[-1] == 'style':
            fragments.append(node.text or '')
        for key, value in node.attrib.items():
            local = key.rsplit('}', 1)[-1].casefold()
            if local.startswith('on') or (local == 'href' and not value.startswith(('#', 'data:image/png;base64,',
                                                                                      'data:image/jpeg;base64,'))):
                raise ValueError('SVG has active content or external references')
        for fragment in fragments:
            if '@import' in fragment.casefold() or any(not item.strip(" \t\r\n'\"").startswith('#')
                    for item in re.findall(r'url\s*\(([^)]*)\)', fragment, re.I)):
                raise ValueError('SVG has external references')
    unit_scale = {'': 1, 'px': 1, 'in': 96, 'pt': 4 / 3, 'pc': 16, 'cm': 96 / 2.54, 'mm': 96 / 25.4}
    result = []
    for key in ('width', 'height'):
        match = re.fullmatch(r'\s*(\d*\.?\d+)\s*(px|in|pt|pc|cm|mm)?\s*', root.get(key, ''), re.I)
        result.append(float(match[1]) * unit_scale[(match[2] or '').casefold()] if match else 0)
    if not all(result):
        view = re.split(r'[,\s]+', root.get('viewBox', '').strip())
        if len(view) == 4:
            result = [float(item) for item in view[2:]]
    return result


def _image_dimensions(data, extension):
    if extension == 'png':
        if (len(data) < 45 or data[:16] != b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' or
                b'\x00\x00\x00\x00IEND\xaeB`\x82' not in data[-32:]):
            raise ValueError('invalid PNG')
        dimensions = struct.unpack_from('>II', data, 16)
    elif extension in {'jpg', 'jpeg'}:
        dimensions = None
        if data[:2] == b'\xff\xd8':
            stream = io.BytesIO(data)
            stream.seek(2)
            sof = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf}
            while stream.read(1) == b'\xff':
                tag = stream.read(1)
                while tag == b'\xff':
                    tag = stream.read(1)
                if not tag or tag[0] in {0, 0xd9, 0xda}:
                    break
                if tag[0] in {0x01, *range(0xd0, 0xd8)}:
                    continue
                size = int.from_bytes(stream.read(2), 'big')
                if size < 2:
                    break
                if tag[0] in sof and size >= 8:
                    payload = stream.read(5)
                    if len(payload) == 5:
                        height, width = struct.unpack('>HH', payload[1:])
                        dimensions = (width, height)
                    break
                stream.seek(size - 2, io.SEEK_CUR)
        if dimensions is None:
            raise ValueError('JPEG dimensions unavailable')
    elif extension == 'svg':
        dimensions = _svg_size(data)
    else:
        raise ValueError(f'unsupported figure extension: {extension}')
    if not all(math.isfinite(item) and 0 < item < 1000000 for item in dimensions):
        raise ValueError('invalid figure dimensions')
    return dimensions


def _image_blob(input_dir, item):
    path = _asset_path(input_dir, item.get('path'))
    suffix = path.suffix.lower().lstrip('.')
    data = path.read_bytes()
    dimensions = _image_dimensions(data, suffix)
    fallback = None
    if suffix == 'svg' and item.get('fallback_path'):
        fallback_path = _asset_path(input_dir, item['fallback_path'])
        fallback_suffix = fallback_path.suffix.lower().lstrip('.')
        if fallback_suffix not in {'png', 'jpg', 'jpeg'}:
            raise ValueError('SVG fallback must be an actual PNG or JPEG')
        fallback_data = fallback_path.read_bytes()
        fallback_width, fallback_height = _image_dimensions(fallback_data, fallback_suffix)
        if abs(dimensions[0] * fallback_height / (dimensions[1] * fallback_width) - 1) > 0.02:
            raise ValueError('SVG and fallback raster have different aspect ratios')
        fallback = (fallback_data, fallback_suffix)
    return data, suffix, dimensions, fallback


def _media(package, slide, data, extension):
    stem = 'ppt/media/p01-' + hashlib.sha256(data).hexdigest()[:24]
    name = stem + '.' + extension
    index = 1
    while name in package.parts and package.parts[name] != data:
        index += 1
        name = f'{stem}-{index}.{extension}'
    package.add(name, data, IMAGE_TYPES[extension])
    return package.set_relationship(slide, 'image', name)


def _picture(tree, shape_id, name, bbox, package, slide, blob, label):
    data, extension, (width, height), fallback = blob
    scale = min(bbox[2] / width, bbox[3] / height)
    cx, cy = max(1, round(width * scale)), max(1, round(height * scale))
    fitted = (bbox[0] + (bbox[2] - cx) // 2, bbox[1] + (bbox[3] - cy) // 2, cx, cy)
    relation = _media(package, slide, data, extension)
    base = _media(package, slide, *fallback) if fallback else relation
    pic = _sub(tree, 'p:pic')
    nv = _sub(pic, 'p:nvPicPr')
    _sub(nv, 'p:cNvPr', {'id': str(shape_id), 'name': name, 'descr': label})
    _sub(_sub(nv, 'p:cNvPicPr'), 'a:picLocks', {'noChangeAspect': '1'})
    _sub(nv, 'p:nvPr')
    fill = _sub(pic, 'p:blipFill')
    image = _sub(fill, 'a:blip', {_q('r', 'embed'): base})
    if extension == 'svg':
        ext_list = _sub(image, 'a:extLst')
        ext = _sub(ext_list, 'a:ext', {'uri': '{96DAC541-7B7A-43D3-8B79-37D633B846F1}'})
        ET.SubElement(ext, '{' + ASVG + '}svgBlip', {_q('r', 'embed'): relation})
    _sub(_sub(fill, 'a:stretch'), 'a:fillRect')
    sppr = _sub(pic, 'p:spPr')
    _xfrm(sppr, fitted)
    _sub(_sub(sppr, 'a:prstGeom', {'prst': 'rect'}), 'a:avLst')
    return fitted


def _table_geometry(rows, box):
    column_count = len(rows[0])
    if not column_count or any(len(row) != column_count for row in rows):
        raise ValueError('data table has inconsistent row lengths')
    if column_count > 12 or len(rows) > 55:
        raise ValueError('native table is too large for one readable slide')
    weights = [max(4, min(24, max(_span(row[col], 1) / PT for row in rows))) for col in range(column_count)]
    widths = [int(box[2] * weight / sum(weights)) for weight in weights]
    widths[-1] += box[2] - sum(widths)
    insets = (38000, 23000, 38000, 23000)
    for size in range(17, 10, -1):
        if min(widths) - insets[0] - insets[2] < 2 * size * PT:
            continue
        heights = [max(round(size * PT * 1.4), max(round(_wrapped_lines(row[index], size,
                     (cell_width - insets[0] - insets[2]) * 0.95) * size * PT * 1.22)
                     for index, cell_width in enumerate(widths))) + insets[1] + insets[3] for row in rows]
        if sum(heights) <= box[3]:
            return widths, heights, size, insets
    raise ValueError('native table exceeds available readable area')


def _table(tree, shape_id, name, box, rows, language, label):
    widths, heights, size, insets = _table_geometry(rows, box)
    height = sum(heights)
    fitted = (box[0], box[1] + (box[3] - height) // 2, box[2], height)
    frame = _sub(tree, 'p:graphicFrame')
    nv = _sub(frame, 'p:nvGraphicFramePr')
    _sub(nv, 'p:cNvPr', {'id': str(shape_id), 'name': name, 'descr': label})
    _sub(nv, 'p:cNvGraphicFramePr')
    _sub(nv, 'p:nvPr')
    _xfrm(frame, fitted, 'p')
    data = _sub(_sub(frame, 'a:graphic'), 'a:graphicData', {'uri': A + '/table'})
    tbl = _sub(data, 'a:tbl')
    _sub(tbl, 'a:tblPr', {'firstRow': '1', 'bandRow': '1'})
    grid = _sub(tbl, 'a:tblGrid')
    for width in widths:
        _sub(grid, 'a:gridCol', {'w': str(width)})
    for index, (row, row_height) in enumerate(zip(rows, heights)):
        tr = _sub(tbl, 'a:tr', {'h': str(row_height)})
        for cell in row:
            tc = _sub(tr, 'a:tc')
            _text_body(tc, 'a:txBody', [cell], size, color='bg1' if index == 0 else 'tx1',
                       bold=index == 0, language=language)
            props = _sub(tc, 'a:tcPr', dict(zip(('marL', 'marT', 'marR', 'marB'), map(str, insets))))
            _scheme(props, 'accent1' if index == 0 else ('bg2' if index % 2 else 'bg1'))
    return fitted


def _insert_shapes(doc, tree, shapes):
    if not shapes:
        return
    holder = _root('p', 'spTree')
    for shape in shapes:
        holder.append(shape)
    parsed = _dom(_xml(holder))
    before = next(iter(_dom_children(tree, P, 'extLst')), None)
    for shape in parsed.documentElement.childNodes:
        node = doc.importNode(shape, True)
        if shape.nodeType == shape.ELEMENT_NODE:
            for prefix, uri in {**NS, 'asvg': ASVG}.items():
                if (parsed.documentElement.hasAttribute('xmlns:' + prefix) and
                        doc.documentElement.getAttribute('xmlns:' + prefix) != uri):
                    node.setAttribute('xmlns:' + prefix, uri)
        tree.insertBefore(node, before)


def _editable_slide(package, part, adaptation, rebind_layout):
    if not adaptation:
        root = _root('p', 'sld')
        _sheet(root)
        _clr_override(root)
        doc = _dom(_xml(root))
    else:
        doc = _dom(package.parts[part])
        if rebind_layout:
            current = _dom_children(doc.documentElement, P, 'clrMapOvr')
            for override in current:
                doc.documentElement.removeChild(override)
    common, = _dom_children(doc.documentElement, P, 'cSld')
    tree, = _dom_children(common, P, 'spTree')
    identifiers, preserved, reusable = [1], [], {}
    for node in list(tree.childNodes):
        if node.nodeType != node.ELEMENT_NODE or node.localName in {'nvGrpSpPr', 'grpSpPr', 'extLst'}:
            continue
        # The full document supplies the original prefixes, including arbitrary template conventions.
        child = None
        for nv in node.childNodes:
            found = _dom_children(nv, P, 'cNvPr')
            if found:
                child = found[0]
                break
        identifier = int(child.getAttribute('id')) if child is not None else 0
        if identifier:
            identifiers.append(identifier)
        name = child.getAttribute('name') if child is not None else ''
        shape_ph = node.getElementsByTagNameNS(P, 'ph') if node.localName == 'sp' else []
        kind = shape_ph[0].getAttribute('type') or 'obj' if shape_ph else None
        if name.startswith('P01|') or kind in (TITLE_TYPES | (BODY_TYPES - {'pic', 'tbl'})):
            role = name.rsplit('|', 1)[-1] if name.startswith('P01|') else 'title' if kind in TITLE_TYPES else 'body'
            if identifier and role in {'title', 'body'}:
                reusable.setdefault(role, identifier)
            tree.removeChild(node)
        elif node.localName in {'sp', 'pic', 'graphicFrame', 'grpSp', 'cxnSp'}:
            preserved.append(identifier)
    identifiers += [int(item.getAttribute('id')) for item in tree.getElementsByTagNameNS(P, 'cNvPr')
                    if item.getAttribute('id')]
    prior = _safe_xml(doc.toxml(encoding='utf-8'))
    obstacles = [shape for shape in _shown_shapes(prior)
                 if shape.find('./*/p:cNvPr', NS) is not None and
                 int(shape.find('./*/p:cNvPr', NS).get('id', '0')) in preserved]
    return doc, tree, max(identifiers) + 1, reusable, obstacles


def _make_notes_master():
    root = _root('p', 'notesMaster')
    tree = _sheet(root, 'Academic Notes Master')
    _shape(tree, 2, 'Slide Image Placeholder', (685800, 685800, 5486400, 3086100),
           placeholder={'type': 'sldImg'})
    _shape(tree, 3, 'Speaker Notes Placeholder', (685800, 4114800, 5486400, 4114800),
           lines=[''], size=12, placeholder={'type': 'body', 'idx': '1'})
    _clrmap(root)
    _sub(root, 'p:hf', {'hdr': '0', 'ftr': '0', 'dt': '0', 'sldNum': '0'})
    _sub(_sub(_sub(root, 'p:notesStyle'), 'a:lvl1pPr'), 'a:defRPr', {'sz': '1200'})
    return _xml(root)


def _ensure_notes_master(package, presentation, metadata):
    for part in package.linked(metadata['presentation'], 'notesMaster'):
        for item in presentation.getElementsByTagNameNS(P, 'notesMasterId'):
            if package.relationships(metadata['presentation']).get(item.getAttributeNS(R, 'id'), {}).get('part') == part:
                return part
    part = package.next_name('ppt/notesMasters', 'notesMaster')
    package.add(part, _make_notes_master(), SLIDE_CT + 'notesMaster+xml')
    theme = next((item['part'] for item in metadata['themes']), None)
    if theme is None:
        theme = package.next_name('ppt/theme', 'theme')
        package.add(theme, _make_theme('167D86', 'Aptos'), THEME_CT)
    package.set_relationship(part, 'theme', theme)
    identifier = package.set_relationship(metadata['presentation'], 'notesMaster', part)
    child = _dom_add(_list_element(presentation, 'notesMasterIdLst'), P, 'notesMasterId')
    _relationship_id(presentation, child, identifier)
    return part


def _notes_part(package, slide, master, notes, language):
    known = package.linked(slide, 'notesSlide')
    notes_part = known[0] if known else package.next_name('ppt/notesSlides', 'notesSlide')
    if notes_part in package.parts:
        doc = _dom(package.parts[notes_part])
        common, = _dom_children(doc.documentElement, P, 'cSld')
        tree, = _dom_children(common, P, 'spTree')
        next_id = max((int(item.getAttribute('id')) for item in tree.getElementsByTagNameNS(P, 'cNvPr')
                       if item.getAttribute('id')), default=1) + 1
        placeholder = {'type': 'body', 'idx': '1'}
        for item in _dom_children(tree, P, 'sp'):
            tags = item.getElementsByTagNameNS(P, 'ph')
            if tags and tags[0].getAttribute('type') == 'body':
                next_id = int(item.getElementsByTagNameNS(P, 'cNvPr')[0].getAttribute('id'))
                placeholder = {key: tags[0].getAttribute(key) for key in ('type', 'idx', 'sz', 'orient')
                               if tags[0].hasAttribute(key)}
                tree.removeChild(item)
                break
        temp = _root('p', 'spTree')
        _shape(temp, next_id, 'Speaker Notes', None, lines=notes.splitlines(), size=12,
               placeholder=placeholder, language=language)
        _insert_shapes(doc, tree, list(temp))
        data = doc.toxml(encoding='utf-8')
    else:
        root = _root('p', 'notes')
        tree = _sheet(root)
        _shape(tree, 2, 'Slide Image', None, placeholder={'type': 'sldImg'})
        _shape(tree, 3, 'Speaker Notes', None, lines=notes.splitlines(), size=12,
               placeholder={'type': 'body', 'idx': '1'}, language=language)
        _clr_override(root)
        data = _xml(root)
    package.add(notes_part, data, SLIDE_CT + 'notesSlide+xml')
    if not known:
        package.set_relationship(slide, 'notesSlide', notes_part)
    package.set_relationship(notes_part, 'slide', slide, replace=True)
    if not package.linked(notes_part, 'notesMaster'):
        package.set_relationship(notes_part, 'notesMaster', master)
    return notes_part


def _past_content(package, donor, donor_meta, base_meta, document):
    """Import the template's master dependency graph while retaining starter parts."""
    mapping = {}
    all_names = set(package.parts)
    pending = [item['part'] for item in donor_meta['masters']]
    while pending:
        old = pending.pop()
        if old in mapping:
            continue
        new = old
        if new in all_names or _rels_name(new) in all_names:
            stem, suffix = posixpath.splitext(old)
            stem = re.sub(r'\d+$', '', stem)
            index = 1
            while new in all_names or _rels_name(new) in all_names:
                new = f'{stem}{index}{suffix}'
                index += 1
        all_names.add(new)
        all_names.add(_rels_name(new))
        mapping[old] = new
        pending.extend(item['part'] for item in donor.relationships(old).values() if item['part'] not in {None, old})
    for old, new in mapping.items():
        package.add(new, donor.parts[old], donor.content_type(old))
        data = donor.parts.get(_rels_name(old))
        if data is None:
            continue
        rel_doc = _dom(data)
        for node in _dom_children(rel_doc.documentElement, REL, 'Relationship'):
            if node.getAttribute('TargetMode') != 'External':
                destination = node.getAttribute('Target')
                part = mapping[_target(old, destination)]
                fragment = urlsplit(destination).fragment
                node.setAttribute('Target', _relative(new, part) + ('#' + fragment if fragment else ''))
        package.parts[_rels_name(new)] = rel_doc.toxml(encoding='utf-8')
    master_list = _list_element(document, 'sldMasterIdLst')
    next_id = max((int(item.getAttribute('id')) for item in _dom_children(master_list, P, 'sldMasterId')),
                  default=2147483647) + 1
    for item in donor_meta['masters']:
        master_part = mapping[item['part']]
        rid = package.set_relationship(base_meta['presentation'], 'slideMaster', master_part)
        new_node = _dom_add(master_list, P, 'sldMasterId', {'id': next_id})
        _relationship_id(document, new_node, rid)
        next_id += 1
    package.parts[base_meta['presentation']] = document.toxml(encoding='utf-8')
    return {mapping[item['part']] for item in donor_meta['layouts']}


def _select_layout(layouts, role, starter_layout=None, override=None):
    if override:
        match = next((item for item in layouts if override in {item['name'], item['part']}), None)
        if match:
            return match
    for layout in layouts:
        if starter_layout and layout['part'] == starter_layout:
            return layout
    cover = role.lower() in {'cover', 'title', 'opening', '封面'}
    desired = ('title', 'secHead', 'obj', 'tx', 'blank') if cover else ('obj', 'tx', 'twoObj', 'objTx', 'blank', 'title')
    return max(layouts, key=lambda item: (len(desired) - desired.index(item['type']) if item['type'] in desired else 0,
                                         sum(ph['type'] in (TITLE_TYPES | BODY_TYPES) and bool(ph['bbox_emu'])
                                             for ph in item['placeholders'])))


def _template_footers(package, layout):
    master = package.root(layout['master'])
    layout_xml = package.root(layout['part'])
    defaults = {placeholder['type']: placeholder for placeholder in _master_placeholders(master)
                if placeholder['type'] in FOOTER_TYPES}
    flags = layout_xml.find('p:hf', NS)
    if flags is None:
        flags = master.find('p:hf', NS)
    for placeholder in layout['placeholders']:
        kind = placeholder['type']
        if kind in FOOTER_TYPES:
            previous = defaults.get(kind, {})
            defaults[kind] = {**placeholder, 'text': placeholder['text'] or previous.get('text', ''),
                              'field_type': placeholder['field_type'] or previous.get('field_type')}
    return [item for kind, item in defaults.items() if flags is None or flags.get(kind) not in {'0', 'false'}]


def _as_field(shape, part, placeholder):
    kind = placeholder['field_type']
    if not kind:
        return
    para = shape.find('p:txBody/a:p', NS)
    if para is None:
        return
    run = para.find('a:r', NS)
    if run is None:
        return
    field_id = '{' + str(uuid5(NAMESPACE_URL, part + '/' + kind)).upper() + '}'
    field = ET.Element(_q('a', 'fld'), {'id': field_id, 'type': kind})
    field.extend(list(run))
    para.insert(list(para).index(run), field)
    para.remove(run)


def _record_issue(uncertainty, slug, kind, message):
    uncertainty.append({'kind': kind, 'slide_id': slug, 'message': message})


def _visual_slots(box, count):
    column_count = 2 if count > 1 and box[2] >= 5 * EMU and (count > 2 or box[2] > box[3] * 1.4) else 1
    row_count = math.ceil(count / column_count)
    spacing = min(120000, box[2] // 35, box[3] // 35)
    width = (box[2] - (column_count - 1) * spacing) // column_count
    height = (box[3] - (row_count - 1) * spacing) // row_count
    return [(box[0] + (index % column_count) * (width + spacing),
             box[1] + (index // column_count) * (height + spacing), width, height) for index in range(count)]


def _content(package, part, doc, tree, initial, reusable, prior, layout, size, slide,
             evidence_map, input_dir, words, uncertainty, index):
    width, height = size['cx'], size['cy']
    language, locator, section, more_visuals, more_notes = words
    slug = _text(slide['slide_id']).replace('|', '_').replace('\n', '_')
    temp = _root('p', 'spTree')
    elements = []
    shape_id = initial
    canvas_margin = max(90000, width // 19)
    margin_top = max(85000, height // 18)
    y_max = height * 90 // 100
    occupied = _part_obstacles(package, layout, width, height, prior)
    additional_notes = []

    def next_shape(role):
        nonlocal shape_id
        if role in reusable:
            return reusable.pop(role)
        result = shape_id
        shape_id += 1
        return result

    def record(role, bbox, number, **extra):
        elements.append({'element_id': f'{slug}-{number}', 'role': role, 'bbox_emu': list(bbox),
                         'shape_id': number, **extra})

    def textbox(role, bbox, lines, font, **attributes):
        number = next_shape(role)
        _shape(temp, number, f'P01|{slug}|{role}', bbox, lines=lines, size=font, language=language, **attributes)
        record(role, bbox, number, font_pt=font, placeholder=attributes.get('placeholder'))

    existing_footer_kinds = {item['type'] for item in map(_get_placeholder, prior) if item}
    for placeholder in _template_footers(package, layout):
        box = placeholder['bbox_emu']
        style = placeholder['style']
        text = str(index) if placeholder['type'] == 'sldNum' else placeholder['text']
        if (placeholder['type'] not in existing_footer_kinds and text and
                _valid_bbox(box, width, height)):
            maximum, minimum = _sized_style(style, 10, 7)
            font = _fit(text.splitlines(), box, maximum, minimum, insets=_style_insets(style))
            if font:
                number = next_shape('template_footer')
                shape = _shape(temp, number, 'Template ' + placeholder['type'], box, lines=text.splitlines(),
                               size=font, placeholder=placeholder['attributes'], color='tx2', language=language,
                               style=style)
                if placeholder['type'] == 'sldNum' and not placeholder['field_type']:
                    placeholder['field_type'] = 'slidenum'
                _as_field(shape, part, placeholder)
                record('template_footer', box, number, placeholder=placeholder['attributes'])
                occupied.append(box)

    cover = slide.get('role', '').lower() in {'cover', 'title', 'opening', '封面'}
    ph = _find_placeholder(layout, TITLE_TYPES, ('ctrTitle', 'title') if cover else ('title', 'ctrTitle'))
    title_default = (canvas_margin, height * 24 // 100 if cover else margin_top, width - 2 * canvas_margin,
                     height * 25 // 100 if cover else height * 20 // 100)
    title_box, use_ph = _cb(ph['bbox_emu'] if ph else None, title_default, width, height, occupied,
                            width * 28 // 100, min(420000, height // 7))
    title = _text(slide.get('title')) or _text(slide.get('claim')) or slug
    title_lines = title.splitlines()
    if title_box is not None:
        style = ph['style'] if use_ph else {}
        insets = _style_insets(style)
        maximum, minimum = _sized_style(style, *((40, 23) if cover else (32, 18)))
        font = _fit(title_lines, title_box, maximum, minimum, insets=insets)
        if font is None:
            font = minimum
            shortened = _clip_text(' '.join(title_lines), title_box, font, insets)
            if _fit([shortened], title_box, font, font, insets=insets) is None:
                style = {key: value for key, value in style.items() if key not in {'lIns', 'tIns', 'rIns', 'bIns'}}
                font = max(8, title_box[3] // (PT * 2))
                shortened = _clip_text(' '.join(title_lines), title_box, font)
            title_lines = [shortened]
            additional_notes.append(title)
            _record_issue(uncertainty, slug, 'title_fit', 'Full title moved to speaker notes due to available space')
        textbox('title', title_box, title_lines, font, title=True, bold=True,
                placeholder=ph['attributes'] if use_ph else None, style=style)
        occupied.append(title_box)
    else:
        additional_notes.append(title)
        _record_issue(uncertainty, slug, 'template_space', 'No free title area in supplied layout; full title is in notes')

    evidence = {str(item.get('evidence_id')): item for item in evidence_map if isinstance(item, dict)}
    refs = [str(item) for item in slide.get('evidence_ids', [])]
    footer_text = f'{locator}  ' + ' · '.join(refs) if refs else section
    footer_preference = (width * 51 // 100, height * 925 // 1000, width * 43 // 100, height * 52 // 1000)
    footer_box = _free_box(footer_preference, occupied, width // 10, min(145000, height // 23))
    if footer_box:
        lines = [_clip_text(footer_text, footer_box, 9)]
        if _fit(lines, footer_box, 9, 9) is not None:
            textbox('footer', footer_box, lines, 9, color='tx2', align='r')
            occupied.append(footer_box)
    if refs and (not footer_box or title_box is None):
        additional_notes.append(footer_text)

    above = title_box[1] + title_box[3] if title_box else (height * 24 // 100 if cover else margin_top)
    body_top = min(y_max - 1, above + max(80000, height // 70))
    main_preference = (canvas_margin, body_top, width - 2 * canvas_margin, y_max - body_top)
    body_ph = _find_placeholder(layout, BODY_TYPES, ('subTitle', 'body', 'obj', 'pic', 'tbl') if cover
                                else ('body', 'obj', 'subTitle', 'pic', 'tbl'))
    body_current = body_ph['bbox_emu'] if body_ph and body_ph['bbox_emu'][1] >= body_top - 150000 else None
    main_box, use_body = _cb(body_current, main_preference, width, height, occupied, width // 4, height // 14)
    claim = _text(slide.get('claim'))
    bullets = [_text(text) for text in slide.get('bullets', [])]
    raw_lines = [item for item in [claim, *bullets] if item and item != title]
    lines = list(dict.fromkeys(' '.join(item.splitlines()) for item in raw_lines))
    visuals = []
    for figure in slide.get('figures', []):
        label = _text(figure.get('label'))
        try:
            blob = _image_blob(input_dir, figure)
        except (OSError, ValueError, ET.ParseError) as exc:
            _record_issue(uncertainty, slug, 'figure_unavailable', f'{label}: {exc}')
            continue
        visuals.append(('image', label, _text(figure.get('caption')), blob))
    for table in slide.get('tables', []):
        label = _text(table.get('label'))
        rows = [[' '.join(_text(cell).splitlines()) for cell in row] for row in table.get('rows', [])]
        if not rows or not rows[0]:
            _record_issue(uncertainty, slug, 'table_unavailable', f'{label}: no readable source rows')
            continue
        visuals.append(('table', label, _text(table.get('caption')), rows))
    if len(visuals) > 4:
        labels = ', '.join(item[1] for item in visuals[4:])
        _record_issue(uncertainty, slug, 'visual_density', f'Additional visuals require separate pages: {labels}')
        visuals = visuals[:4]
        additional_notes.append(f'{more_visuals}: {labels}')

    prose_box, visuals_box = main_box, main_box
    if main_box and visuals and lines:
        x, y, w, h = main_box
        gap = max(60000, width // 55)
        if w >= 7 * EMU and h >= 2 * EMU:
            prose_width = w * (40 if len(visuals) > 1 else 43) // 100
            prose_box = (x, y, prose_width, h)
            visuals_box = (x + prose_width + gap, y, w - prose_width - gap, h)
        else:
            prose_height = h * 43 // 100
            prose_box = (x, y, w, prose_height)
            visuals_box = (x, y + prose_height + gap, w, h - prose_height - gap)
        use_body = False
    if lines:
        shown = list(lines)
        bullet_from = 1 if claim and claim != title else 0
        maximum = 23 if cover else 21
        minimum = 15 if visuals else 16
        bound = body_ph['attributes'] if use_body and body_ph['type'] not in {'pic', 'tbl'} else None
        style = body_ph['style'] if bound else {}
        maximum, minimum = _sized_style(style, maximum, minimum)
        font = None
        if prose_box is not None:
            while shown:
                font = _fit(shown, prose_box, maximum, minimum, bullet_from, _style_insets(style))
                if font:
                    break
                shown.pop()
        else:
            shown = []
        if shown:
            textbox('body', prose_box, shown, font, bullet_from=bullet_from, placeholder=bound, style=style)
        if len(shown) < len(lines):
            _record_issue(uncertainty, slug, 'body_fit', 'Some points moved to speaker notes due to available space')
            additional_notes.extend(lines[len(shown):])
    if visuals and (visuals_box is None or min(visuals_box[2:]) < 270000):
        labels = ', '.join(item[1] for item in visuals)
        _record_issue(uncertainty, slug, 'visual_fit', f'No readable visual area for {labels}')
        additional_notes.append(f'{more_visuals}: {labels}')
    elif visuals:
        for (kind, label, detail, blob), cell in zip(visuals, _visual_slots(visuals_box, len(visuals))):
            caption = ' · '.join(dict.fromkeys(value for value in (label, detail) if value))
            if detail.casefold().startswith(label.casefold()) and label:
                caption = detail
            caption_height = min(385000, max(170000, cell[3] // 7)) if caption else 0
            area = (cell[0], cell[1], cell[2], cell[3] - caption_height)
            number = next_shape(kind)
            try:
                if min(area[2:]) < 120000:
                    raise ValueError('visual area is too small')
                if kind == 'image':
                    actual = _picture(temp, number, f'P01|{slug}|image', area, package, part, blob, label)
                    if blob[1] == 'svg' and blob[3] is None:
                        _record_issue(uncertainty, slug, 'svg_compatibility', f'{label}: native SVG has no source-provided raster fallback')
                else:
                    actual = _table(temp, number, f'P01|{slug}|table', area, blob, language, label)
                record(kind, actual, number, label=label)
            except ValueError as exc:
                _record_issue(uncertainty, slug, 'visual_fit', f'{label}: {exc}')
                additional_notes.append(f'{more_visuals}: {label}')
                continue
            if caption:
                cap = (cell[0], cell[1] + cell[3] - caption_height, cell[2], caption_height)
                font = _fit([' '.join(caption.splitlines())], cap, 12, 9)
                shown = ' '.join(caption.splitlines()) if font else _clip_text(caption, cap, 9)
                if _fit([shown], cap, font or 9, font or 9):
                    textbox('caption', cap, [shown], font or 9, color='tx2')
                if not font:
                    additional_notes.append(caption)
                    _record_issue(uncertainty, slug, 'caption_fit', f'{label}: full caption moved to notes')
    if not refs and evidence:
        _record_issue(uncertainty, slug, 'evidence_missing', 'Plan did not specify a source locator for this slide')
    _insert_shapes(doc, tree, list(temp))
    notes = _text(slide.get('notes'))
    if additional_notes:
        notes = '\n'.join([notes, more_notes, *additional_notes]).strip()
    return elements, notes


def build_pptx(plan, destination, input_dir, template_path=None, starter_path=None):
    """Create or adapt editable slides and return the actual native-part and layout receipt."""
    destination, input_dir = Path(destination), Path(input_dir)
    template_path = Path(template_path).resolve(strict=True) if template_path else None
    starter_path = Path(starter_path).resolve(strict=True) if starter_path else None
    if destination.resolve() in {template_path, starter_path}:
        raise ValueError('destination must differ from original template and starting presentation')
    if not isinstance(plan.get('slides'), list) or not plan['slides']:
        raise ValueError('slide plan must contain at least one slide')
    source_path = starter_path or template_path
    package = Package.read(source_path) if source_path else _fresh_package(WIDTH, HEIGHT, '167D86', '', 'Aptos')
    metadata = _inspect(package)
    source_slides = metadata['slides'] if starter_path else []
    presentation_part = metadata['presentation']
    presentation = _dom(package.parts[presentation_part])
    uncertainty = []
    target_layouts = metadata['layouts']
    separate = starter_path and template_path and starter_path != template_path
    if separate:
        donor = Package.read(template_path)
        donor_metadata = _inspect(donor)
        if donor_metadata['slide_size'] == metadata['slide_size']:
            intended = _past_content(package, donor, donor_metadata, metadata, presentation)
            metadata = _inspect(package)
            target_layouts = [item for item in metadata['layouts'] if item['part'] in intended]
        else:
            separate = False
            uncertainty.append({'kind': 'template_size_mismatch',
                                'message': 'Starting presentation and requested template have different slide sizes; retained starting geometry and layout'})
    if not target_layouts:
        raise ValueError('presentation has no usable template master/layout relationship')
    note_master = _ensure_notes_master(package, presentation, metadata)
    slide_list = _list_element(presentation, 'sldIdLst')
    for item in _dom_children(slide_list, P, 'sldId'):
        slide_list.removeChild(item)
    next_slide_id = max((item['presentation_id'] for item in metadata['slides']), default=255) + 1
    used_parts = set()
    results = []
    constraints = plan.get('constraints') if isinstance(plan.get('constraints'), dict) else {}
    words = _cover_args(plan.get('language') or constraints.get('language'))
    for index, slide in enumerate(plan['slides'], start=1):
        slug = slide['slide_id']
        target = slide.get('target_slide')
        if target is not None and (type(target) is not int or target < 1 or target > len(source_slides)):
            _record_issue(uncertainty, slug, 'starter_target_missing', f'Starting slide {target} is unavailable')
            target = None
        prior = source_slides[(target or index) - 1] if (target or index) <= len(source_slides) else None
        if prior and prior['part'] in used_parts:
            _record_issue(uncertainty, slug, 'duplicate_starter_target', 'Starting slide selected more than once; wrote this page as a new slide')
            prior = None
        requested_layout = slide.get('layout') or slide.get('layout_name')
        if requested_layout and not any(requested_layout in {item['part'], item['name']} for item in target_layouts):
            _record_issue(uncertainty, slug, 'layout_unavailable', f'Requested layout not found: {requested_layout}')
        layout = _select_layout(target_layouts, slide.get('role', ''), prior['layout'] if prior else None,
                                requested_layout)
        if prior:
            part, presentation_id, presentation_rid = (prior[key] for key in ('part', 'presentation_id', 'relationship_id'))
        else:
            part = package.next_name('ppt/slides', 'slide')
            presentation_id = next_slide_id
            next_slide_id += 1
            presentation_rid = package.set_relationship(presentation_part, 'slide', part)
        if prior and slide.get('keep_original'):
            # Explicitly retained pages keep their original visual hierarchy and relationships.
            part_layout = next((item for item in metadata['layouts'] if item['part'] == prior['layout']), layout)
            notes_part = prior['notes_part']
            if slide.get('notes'):
                notes_part = _notes_part(package, part, note_master, _text(slide['notes']), words[0])
            elements, layout = [], part_layout
        else:
            rebind = bool(prior and prior['layout'] != layout['part'])
            if prior is None or rebind:
                package.set_relationship(part, 'slideLayout', layout['part'], replace=bool(prior))
            doc, tree, next_shape, reusable, occupied = _editable_slide(package, part, bool(prior), rebind)
            elements, notes = _content(package, part, doc, tree, next_shape, reusable, occupied, layout,
                                       metadata['slide_size'], slide, plan.get('evidence_map', []), input_dir, words,
                                       uncertainty, index)
            package.add(part, doc.toxml(encoding='utf-8'), SLIDE_CT + 'slide+xml')
            notes_part = _notes_part(package, part, note_master, notes, words[0])
        used_parts.add(part)
        item = _dom_add(slide_list, P, 'sldId', {'id': presentation_id})
        _relationship_id(presentation, item, presentation_rid)
        results.append({'slide_id': slug, 'part': part, 'layout': layout['part'], 'master': layout['master'],
                        'notes_part': notes_part, 'elements': elements,
                        'starting_slide': prior['part'] if prior else None})
    package.parts[presentation_part] = presentation.toxml(encoding='utf-8')
    package.write(destination)
    themes = metadata['themes']
    if plan.get('language') or constraints.get('language'):
        if words[0] == 'zh-CN':
            generator_themes = {item['master'] for item in target_layouts}
            script_families = {font.get('typeface') for master in generator_themes for name in package.linked(master, 'theme')
                               for font in package.root(name).findall('.//a:font', NS)
                               if font.get('script') in {'Hans', 'Hant'} and font.get('typeface')}
        else:
            script_families = set()
    else:
        script_families = set()
    font_families = sorted(script_families | {value for theme in themes for kind in theme['fonts'].values()
                                            for value in kind.values() if value})
    return {'version': 'p01-ooxml-1', 'mode': 'adapted' if starter_path else 'template' if template_path else 'generated',
            'template': {'input_path': str(template_path) if template_path else None,
                         'starter_path': str(starter_path) if starter_path else None,
                         'slide_size': metadata['slide_size'], 'masters': metadata['masters'],
                         'layouts': metadata['layouts'], 'themes': themes},
            'slide_count': len(results), 'slides': results, 'font_families': font_families,
            'uncertainty': uncertainty}
