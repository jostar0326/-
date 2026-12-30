#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MHRise 模型工坊 - local web app backend.

Reuses the RE Mesh Editor / MHR Studio / RszFile tooling already in the
workspace.  The browser handles live Three.js preview; this backend handles
mesh/mdf2 import, material property edits, optional prefab second-Mesh
injection and cel-outline hull generation.
"""
import base64
import builtins
import colorsys
import contextlib
import copy
import hashlib
import io
import json
import math
import mimetypes
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import numpy as np

APP = Path(__file__).resolve().parent
BUNDLED = (APP / 'vendor').is_dir()
WS = (APP / 'vendor') if BUNDLED else Path('/root/workspace')
STATIC = APP / 'static'
ASSETS = APP / 'assets'
OUTLINE_MDF = ASSETS / 'outline_dummy.mdf2.23'

# Make the existing modding libraries importable.
sys.path.insert(0, str(WS / 'mhrstudio'))
sys.path.insert(0, str(WS / 'RE-Mesh-Editor'))
REASY_HEADLESS = (WS / 'reasy_headless') if BUNDLED else Path('/tmp/old_scripts/canyue/reasy_headless')
if not BUNDLED and not REASY_HEADLESS.exists():
    try:
        subprocess.run(['unzip', '-q', str(WS / '_old_scripts.zip'),
                        'canyue/reasy_headless/*', '-d', '/tmp/old_scripts'],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
if REASY_HEADLESS.exists():
    sys.path.insert(0, str(REASY_HEADLESS))
builtins.sentinel = lambda name: object()
builtins.frozendict = dict

from modules.mesh.file_re_mesh import (readREMesh, ParsedREMeshToREMesh,
                                       writeREMesh)
from modules.mesh.re_mesh_parse import (ParsedREMesh, SubMesh, LODLevel,
                                        VisconGroup)
from modules.mdf.file_re_mdf import readMDF, writeMDF
import modules.mesh.file_re_mesh as frm  # noqa: F401
from mhrs.tex import (parse_tex, unswizzle_mip, swizzle_height_log, ru_div,
                      PACKET, format_layout, HEADER_SIZE as TEX_HEADER_SIZE)
try:
    import texture2ddecoder
except Exception:
    texture2ddecoder = None
try:
    from PIL import Image
except Exception:
    Image = None

from modules.mdf.file_re_mdf import readMDF  # noqa: F811

SESSIONS = {}
SESSIONS_LOCK = threading.Lock()
REGISTRY = None
REGISTRY_LOCK = threading.Lock()
TEXTURE_LOCK = threading.Lock()

MESH_DEFAULT_VERSION = 2109148288
MDF_DEFAULT_VERSION = 23


def quiet():
    return contextlib.ExitStack()


@contextlib.contextmanager
def suppressed():
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        yield


def parse_mesh_version(name, default=MESH_DEFAULT_VERSION):
    m = re.search(r'\.mesh\.(\d+)$', name, re.I)
    return int(m.group(1)) if m else default


def parse_mdf_version(name, default=MDF_DEFAULT_VERSION):
    m = re.search(r'\.mdf2\.(\d+)$', name, re.I)
    return int(m.group(1)) if m else default


def mesh_stem(name):
    base = os.path.basename(name.replace('\\', '/'))
    m = re.match(r'^(.*?)\.mesh(?:\.\d+)?$', base, re.I)
    if m:
        return m.group(1).lower()
    return os.path.splitext(base)[0].lower()


def mdf_stem(name):
    base = os.path.basename(name.replace('\\', '/'))
    m = re.match(r'^(.*?)\.mdf2(?:\.\d+)?$', base, re.I)
    if m:
        return m.group(1).lower()
    return os.path.splitext(base)[0].lower()


def texture_stem(name):
    base = os.path.basename(name.replace('\\', '/')).lower()
    for ext in ('.tex.28', '.tex.27', '.tex', '.png', '.jpg', '.jpeg', '.webp', '.tga', '.dds'):
        if base.endswith(ext):
            return base[:-len(ext)]
    return os.path.splitext(base)[0]


def preview_color(name):
    h = int(hashlib.md5(str(name).encode('utf-8')).hexdigest()[:4], 16) / 65535.0
    r, g, b = colorsys.hsv_to_rgb(h, 0.42, 0.82)
    return '#%02x%02x%02x' % (int(r * 255), int(g * 255), int(b * 255))


def to_signed32(v):
    v = int(v) & 0xFFFFFFFF
    return v - 0x100000000 if v & 0x80000000 else v


def json_clean(obj):
    """Convert numpy scalars/arrays and non-finite floats for JSON."""
    if isinstance(obj, dict):
        return {str(k): json_clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_clean(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return json_clean(obj.tolist())
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        if not math.isfinite(v):
            return 0.0
        return v
    if isinstance(obj, (np.integer, int)) and not isinstance(obj, bool):
        return int(obj)
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    return obj


def make_mesh_temp(data, version):
    fd, path = tempfile.mkstemp(suffix=f'.mesh.{version}', prefix='modstudio_')
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    return Path(path)


def make_mdf_temp(data, version):
    fd, path = tempfile.mkstemp(suffix=f'.mdf2.{version}', prefix='modstudio_')
    with os.fdopen(fd, 'wb') as f:
        f.write(data)
    return Path(path)


def parse_mesh_bytes(data, name, all_lods=True):
    version = parse_mesh_version(name)
    path = make_mesh_temp(data, version)
    try:
        with suppressed():
            m = readREMesh(str(path))
            pr = ParsedREMesh()
            pr.ParseREMesh(m, {
                'importAllLOD': bool(all_lods),
                'importShadowMesh': False,
                'importOcclusionMesh': False,
                'importBlendShapes': False,
            })
        return pr, version, bool(m.fileHeader.contentFlag.hasBlendShape)
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def parse_mdf_bytes(data, name):
    version = parse_mdf_version(name)
    path = make_mdf_temp(data, version)
    try:
        with suppressed():
            mdf = readMDF(str(path))
        return mdf, version
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def write_mesh_bytes(pr, version):
    # ParsedREMesh keeps some arrays as Python lists; RE Mesh Editor's writer
    # expects numpy arrays (notably weightIndicesList.astype).
    for lod in getattr(pr, 'mainMeshLODList', []):
        for vg in lod.visconGroupList:
            for s in vg.subMeshList:
                for attr, dtype in (
                    ('normalList', np.float32), ('tangentList', np.float32),
                    ('uvList', np.float32), ('weightList', np.float32),
                    ('weightIndicesList', np.uint8),
                    ('extraWeightList', np.float32),
                    ('extraWeightIndicesList', np.uint8),
                    ('secondaryWeightList', np.float32),
                    ('secondaryWeightIndicesList', np.uint8),
                ):
                    v = getattr(s, attr, None)
                    if v is not None and not isinstance(v, np.ndarray) and len(v):
                        setattr(s, attr, np.asarray(v, dtype=dtype))
    with suppressed():
        re_mesh = ParsedREMeshToREMesh(pr, version)
    fd, path = tempfile.mkstemp(suffix=f'.mesh.{version}', prefix='modstudio_out_')
    os.close(fd)
    try:
        with suppressed():
            writeREMesh(re_mesh, path)
        return Path(path).read_bytes()
    finally:
        try:
            Path(path).unlink()
        except OSError:
            pass


def write_mdf_bytes(mdf, version):
    fd, path = tempfile.mkstemp(suffix=f'.mdf2.{version}', prefix='modstudio_out_')
    os.close(fd)
    try:
        with suppressed():
            writeMDF(mdf, path)
        return Path(path).read_bytes()
    finally:
        try:
            Path(path).unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- textures ---
def tex_is_supported(data):
    try:
        t = parse_tex(data)
        bw, bh, bb = format_layout(t.format)
        return (bw == 4 and t.format in (71, 72, 77, 78, 98, 99) and
                t.width > 0 and t.height > 0 and t.width <= 8192 and t.height <= 8192)
    except Exception:
        return False


def decode_tex_to_png(data):
    if texture2ddecoder is None or Image is None:
        raise ValueError('当前运行环境缺少贴图解码器')
    t = parse_tex(data)
    bw, bh, bb = format_layout(t.format)
    if bw != 4:
        raise ValueError('不支持的非块压缩贴图格式 %d' % t.format)
    decoders = {
        71: texture2ddecoder.decode_bc1, 72: texture2ddecoder.decode_bc1,
        77: texture2ddecoder.decode_bc3, 78: texture2ddecoder.decode_bc3,
        98: texture2ddecoder.decode_bc7, 99: texture2ddecoder.decode_bc7,
    }
    fn = decoders.get(t.format)
    if not fn:
        raise ValueError('不支持的块压缩格式 %d' % t.format)
    if not t.images or not t.images[0]:
        raise ValueError('没有贴图数据')
    data0, pitch, exact, rows, row2 = t.images[0][0]
    wp = ru_div(ru_div(t.width, bw) * bb, PACKET)
    hp = ru_div(t.height, bh)
    if t.swizzle:
        lin = unswizzle_mip(data0, wp, hp, swizzle_height_log(hp))
    else:
        lin = data0
    if row2 != wp * PACKET:
        lin = b''.join(lin[r * wp * PACKET: r * wp * PACKET + row2] for r in range(rows))
    raw = fn(lin[:exact], t.width, t.height)
    arr = np.frombuffer(raw, dtype=np.uint8).reshape(t.height, t.width, 4)
    rgba = arr[:, :, [2, 1, 0, 3]]  # decoders return BGRA
    img = Image.fromarray(rgba, 'RGBA')
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    return buf.getvalue()


def tex_raw_payload(data):
    """返回 TXW1 头 + 线性 BC 块数据，交给前端 WebAssembly 解码（无需原生解码器）。"""
    t = parse_tex(data)
    bw, bh, bb = format_layout(t.format)
    if bw != 4 or t.format not in (71, 72, 77, 78, 98, 99):
        raise ValueError('不支持的块压缩格式 %d' % t.format)
    if not t.images or not t.images[0]:
        raise ValueError('没有贴图数据')
    data0, pitch, exact, rows, row2 = t.images[0][0]
    wp = ru_div(ru_div(t.width, bw) * bb, PACKET)
    hp = ru_div(t.height, bh)
    if t.swizzle:
        lin = unswizzle_mip(data0, wp, hp, swizzle_height_log(hp))
    else:
        lin = data0
    if row2 != wp * PACKET:
        lin = b''.join(lin[r * wp * PACKET: r * wp * PACKET + row2] for r in range(rows))
    need = ((t.width + 3) // 4) * ((t.height + 3) // 4) * 16
    blocks = bytes(lin[:exact])
    if len(blocks) < need:
        blocks += b'\x00' * (need - len(blocks))
    else:
        blocks = blocks[:need]
    return struct.pack('<4sIII', b'TXW1', t.width, t.height, t.format) + blocks


def prepare_texture(name, data):
    low = name.lower()
    stem = texture_stem(name)
    # 本体回退贴图可能是 PNG（ASTC 已离屏转换），按内容而不是扩展名识别
    if data[:8] == b'\x89PNG\r\n\x1a\n' or data[:3] == b'\xff\xd8\xff' or (data[:4] == b'RIFF' and data[8:12] == b'WEBP'):
        if data[:8] == b'\x89PNG\r\n\x1a\n':
            mime = 'image/png'
        elif data[:4] == b'RIFF':
            mime = 'image/webp'
        else:
            mime = 'image/jpeg'
        return {'name': name, 'stem': stem, 'kind': 'img', 'ok': True,
                'raw': data, 'mime': mime, 'png': None}
    if '.tex' in low:
        if not tex_is_supported(data):
            return {'name': name, 'stem': stem, 'kind': 'tex', 'ok': False,
                    'raw': data, 'mime': 'image/png', 'png': None,
                    'error': '不支持的贴图格式或尺寸'}
        return {'name': name, 'stem': stem, 'kind': 'tex', 'ok': True,
                'raw': data, 'mime': 'image/png', 'png': None}
    if low.endswith(('.png', '.jpg', '.jpeg', '.webp')):
        mime = mimetypes.guess_type(low)[0] or 'application/octet-stream'
        return {'name': name, 'stem': stem, 'kind': 'img', 'ok': True,
                'raw': data, 'mime': mime, 'png': None}
    return None


def get_texture_bytes(session, idx):
    tex = session['textures'][int(idx)]
    if tex['kind'] == 'img':
        return tex['raw'], tex['mime']
    if tex.get('png'):
        return tex['png'], 'image/png'
    with TEXTURE_LOCK:
        if tex.get('png'):
            return tex['png'], 'image/png'
        if texture2ddecoder is not None and Image is not None:
            try:
                png = decode_tex_to_png(tex['raw'])
                tex['png'] = png
                return png, 'image/png'
            except Exception:
                pass
        return tex_raw_payload(tex['raw']), 'application/x-mhr-tex'


# --------------------------------------------------------------- prefab ----
def get_registry():
    global REGISTRY
    if REGISTRY is not None:
        return REGISTRY
    with REGISTRY_LOCK:
        if REGISTRY is not None:
            return REGISTRY
        reg_path = (WS / 'rszmhrise.json') if BUNDLED else Path('/tmp/rszmhrise.json')
        if not reg_path.exists():
            with open(reg_path, 'wb') as f:
                subprocess.run(['git', '-C', str(WS / 'REasy'), 'show',
                                'HEAD:resources/data/dumps/rszmhrise.json'],
                               stdout=f, check=True)
        from utils.type_registry import TypeRegistry
        REGISTRY = TypeRegistry(str(reg_path))
    return REGISTRY


def load_rsz(data, name, REG):
    from file_handlers.rsz.rsz_file import RszFile
    r = RszFile()
    r.filepath = name
    r.type_registry = REG
    r.game_version = 'MHRise'
    with suppressed():
        r.read(data)
    return r


def inject_prefab(prefab_bytes, prefab_name):
    """Add a second via.render.Mesh (black outline hull) to the prefab.
    Returns (new_pf_bytes, info dict) or raises."""
    REG = get_registry()
    from file_handlers.rsz.rsz_file import RszInstanceInfo, RszResourceInfo
    r = load_rsz(prefab_bytes, prefab_name, REG)
    mesh_ids = [i for i in r.object_table
                if REG.get_type_info(r.instance_infos[i].type_id)['name'] == 'via.render.Mesh']
    if not mesh_ids:
        raise ValueError('prefab 中找不到 via.render.Mesh 组件')
    mi = mesh_ids[0]
    orig_mesh = r.parsed_elements[mi]['v2'].value.rstrip('\x00')
    orig_mdf = r.parsed_elements[mi]['v3'].value.rstrip('\x00')

    def add_suffix(path, ext, suffix):
        if path.endswith(ext):
            return path[:-len(ext)] + suffix + ext
        return path + suffix + ext

    hull_mesh_res = add_suffix(orig_mesh, '.mesh', '_hull')
    hull_mdf_res = add_suffix(orig_mdf, '.mdf2', '_hull')

    new = len(r.instance_infos)
    ii = RszInstanceInfo()
    ii.type_id = r.instance_infos[mi].type_id
    ii.crc = r.instance_infos[mi].crc
    r.instance_infos.append(ii)
    fm = copy.deepcopy(r.parsed_elements[mi])
    fm['v2'].value = hull_mesh_res + '\x00'
    fm['v3'].value = hull_mdf_res + '\x00'
    r.parsed_elements[new] = fm
    r.instance_hierarchy[new] = {'children': [], 'parent': None}
    r.object_table.append(new)
    r.gameobjects[0].component_count += 1
    for path in (hull_mesh_res, hull_mdf_res):
        ri = RszResourceInfo()
        ri.string_offset = 0
        ri.reserved = 0
        r.resource_infos.append(ri)
        r.set_resource_string(ri, path)
    out = r.build()
    r2 = load_rsz(out, 'verify', REG)
    if r2.build() != out:
        raise ValueError('prefab 注入后往返校验失败')
    names = [REG.get_type_info(r2.instance_infos[i].type_id)['name']
             for i in r2.object_table]
    if names.count('via.render.Mesh') < 2:
        raise ValueError('prefab 注入失败，未找到两个 Mesh 组件')
    return out, {'orig_mesh': orig_mesh, 'orig_mdf': orig_mdf,
                 'hull_mesh': hull_mesh_res, 'hull_mdf': hull_mdf_res,
                 'mesh_count': names.count('via.render.Mesh')}


# ----------------------------------------------------------- preview data ---
def _viscon_group_stats(groups):
    """Bounding boxes/vertex counts for each LOD0 visibility group."""
    out = []
    for vg in groups:
        pts = []
        count = 0
        for sub in vg.subMeshList:
            p = np.asarray(sub.vertexPosList, dtype=np.float32)
            if p.size:
                pts.append(p.reshape(-1, 3))
                count += len(p)
        if not pts:
            out.append(None)
            continue
        a = np.concatenate(pts, axis=0)
        lo, hi = a.min(0), a.max(0)
        out.append({'verts': count, 'lo': lo, 'hi': hi, 'size': hi - lo})
    return out


def preview_viscon_groups(pr):
    """Choose viscon groups to draw.

    Armor meshes commonly put every separate piece (chest, arms, legs, helm)
    in its own viscon group; all of them are needed. Some monsters use two
    groups covering the same whole-body extent as alternatives (for example
    the small and large 帝皇驹 mounts); those must not be overlaid. When two
    or more groups each span most of the model, show only the largest group.
    """
    groups = pr.mainMeshLODList[0].visconGroupList
    if not groups:
        return []
    if len(groups) == 1:
        return [0]
    stats = _viscon_group_stats(groups)
    valid = [i for i, st in enumerate(stats) if st and st['verts'] > 0]
    if not valid:
        return [0]
    los = np.stack([stats[i]['lo'] for i in valid])
    his = np.stack([stats[i]['hi'] for i in valid])
    lo, hi = los.min(0), his.max(0)
    overall = np.maximum(hi - lo, 1e-6)
    full = [i for i in valid if np.all(stats[i]['size'] >= overall * 0.6)]
    if len(full) >= 2:
        return [max(full, key=lambda i: stats[i]['verts'])]
    return valid


def lod0_submeshes(pr):
    """All LOD0 submeshes in stable flattened order across viscon groups."""
    return [sub for vg in pr.mainMeshLODList[0].visconGroupList
            for sub in vg.subMeshList]


def preview_from_parsed(pr, mesh_materials, textures, sid, meta, warnings):
    if not pr.mainMeshLODList:
        raise ValueError('mesh 没有任何 LOD')
    lod0 = pr.mainMeshLODList[0]
    if not lod0.visconGroupList:
        raise ValueError('mesh 没有任何 viscon group')
    selected_groups = set(preview_viscon_groups(pr))
    subs = []
    flat = 0
    for gi, vg in enumerate(lod0.visconGroupList):
        for si, s in enumerate(vg.subMeshList):
            if gi in selected_groups:
                subs.append((flat, gi, si, s))
            flat += 1
    layers = []
    gmin = [float('inf')] * 3
    gmax = [float('-inf')] * 3
    for idx, group_idx, sub_idx, s in subs:
        pos = np.asarray(s.vertexPosList, dtype=np.float32)
        if pos.size == 0:
            continue
        pos = np.nan_to_num(pos, nan=0.0, posinf=0.0, neginf=0.0)
        n = len(pos)
        nor = np.asarray(s.normalList, dtype=np.float32) if s.normalList is not None else np.zeros((n, 3), np.float32)
        if nor.shape != (n, 3):
            nor = np.zeros((n, 3), np.float32)
        nor = np.nan_to_num(nor, nan=0.0, posinf=0.0, neginf=0.0)
        uv = np.asarray(s.uvList, dtype=np.float32) if s.uvList is not None else np.zeros((n, 2), np.float32)
        if uv.size == 0:
            uv = np.zeros((n, 2), np.float32)
        if uv.ndim != 2 or uv.shape != (n, 2):
            uv = np.zeros((n, 2), np.float32)
        uv = np.nan_to_num(uv, nan=0.0, posinf=0.0, neginf=0.0)
        faces = []
        for f in s.faceList or []:
            a, b, c = int(f[0]), int(f[1]), int(f[2])
            if 0 <= a < n and 0 <= b < n and 0 <= c < n:
                faces.append(a); faces.append(b); faces.append(c)
        if not faces:
            continue
        gmin = [min(gmin[0], float(pos[:, 0].min())), min(gmin[1], float(pos[:, 1].min())), min(gmin[2], float(pos[:, 2].min()))]
        gmax = [max(gmax[0], float(pos[:, 0].max())), max(gmax[1], float(pos[:, 1].max())), max(gmax[2], float(pos[:, 2].max()))]
        mi = int(s.materialIndex)
        mat = mesh_materials[mi] if 0 <= mi < len(mesh_materials) else None
        raw_mname = str(pr.materialNameList[mi]) if 0 <= mi < len(pr.materialNameList) else ''
        layers.append({
            'id': idx,
            'submeshIndex': idx,
            'visconGroup': group_idx,
            'submeshInGroup': sub_idx,
            'materialIndex': mi,
            'materialName': mat['name'] if mat else ('材质 %d' % mi),
            'baseBody': (raw_mname == 'Body' and n <= 1000),
            'vertexCount': int(n),
            'faceCount': len(faces) // 3,
            'visible': True,
            'outline': True,
            'positions': np.round(pos.reshape(-1), 6).tolist(),
            'normals': np.round(nor.reshape(-1), 5).tolist(),
            'uvs': np.round(uv.reshape(-1), 5).tolist(),
            'indices': faces,
        })
    if not layers:
        raise ValueError('mesh 中没有可显示的几何')
    bounds = {'min': gmin, 'max': gmax, 'center': [(gmin[i] + gmax[i]) / 2 for i in range(3)],
              'size': [gmax[i] - gmin[i] for i in range(3)]}
    out = {
        'sid': sid,
        'meta': meta,
        'bounds': bounds,
        'layers': layers,
        'meshMaterialNames': pr.materialNameList,
        'meshMaterials': mesh_materials,
        'textures': [{
            'index': i,
            'name': t['name'],
            'stem': t['stem'],
            'url': f'/api/texture?sid={sid}&i={i}',
            'kind': t['kind'],
        } for i, t in enumerate(textures)],
        'warnings': warnings,
    }
    return out


BASE_TEXTURE_TYPES = ('BaseDielectricMap', 'BaseAlphaMap', 'BaseMap', 'BaseColorMap', 'AlbedoMap', 'BaseDiffuseMap')
AUX_TEXTURE_TYPES = ('NRMR_NRRTMap', 'NormalMap', 'AlphaMap', 'EmissiveMap', 'FxMap', 'FurTex', 'FurVelocityMap', 'UserColorchangeMap', 'VertexAnimMap', 'FurMap', 'MaskMap', 'HeightMap', 'BumpMap')


def base_texture_path(texs):
    for t in BASE_TEXTURE_TYPES:
        p = texs.get(t)
        if p:
            return p
    return ''


def build_mesh_materials(pr, mdf, textures, sid):
    texture_by_name = {}
    texture_by_stem = {}
    texture_hash = {}
    for i, t in enumerate(textures):
        name = str(t.get('name', '')).replace('\\', '/').lstrip('@').lower()
        if name:
            texture_by_name[name] = t
        texture_by_stem.setdefault(str(t['stem']).lower(), []).append(t)
        if 'lo' in t:
            texture_hash[t['lo']] = t
        if 'up' in t:
            texture_hash[t['up']] = t

    def lookup_texture(path):
        p = str(path or '').replace('\\', '/').strip().lstrip('@')
        if not p:
            return None
        pl = p.lower()
        t = texture_by_name.get(pl)
        if t and t.get('ok'):
            return t
        # pak 贴图按路径哈希精确匹配，避免同名不同目录的贴图串用
        for pref in ('', 'natives/stm/', 'natives/nsw/', 'natives/STM/', 'natives/NSW/'):
            for suf in ('', '.28'):
                cand = pref + pl + suf
                lo, up = path_hashes(cand)
                hit = texture_hash.get(lo) or texture_hash.get(up)
                if hit and hit.get('ok'):
                    return hit
                if not pl.endswith('.tex'):
                    lo, up = path_hashes(pref + pl + '.tex' + suf)
                    hit = texture_hash.get(lo) or texture_hash.get(up)
                    if hit and hit.get('ok'):
                        return hit
        cands = [x for x in texture_by_stem.get(str(texture_stem(pl)).lower(), []) if x.get('ok')]
        if len(cands) == 1:
            return cands[0]
        return None

    mdf_by_name = {}
    mdf_by_lower = {}
    for mat in mdf.materialList:
        mdf_by_name.setdefault(mat.materialName, mat)
        mdf_by_lower.setdefault(str(mat.materialName).lower(), mat)
    # Also expose all MDF materials not referenced by the mesh.
    all_materials = []
    mdf_json_by_index = {}
    for idx, mat in enumerate(mdf.materialList):
        props = {}
        for p in mat.propertyList:
            vals = p.propValue if isinstance(p.propValue, (list, tuple)) else [p.propValue]
            try:
                props[p.propName] = [float(x) for x in vals]
            except Exception:
                props[p.propName] = [0.0]
        texs = {t.textureType: t.texturePath for t in mat.textureList}
        bindings = []
        for tb in mat.textureList:
            btype = str(getattr(tb, 'textureType', ''))
            bpath = str(getattr(tb, 'texturePath', '')).replace('\\', '/').strip()
            bstem = texture_stem(bpath)
            bte = lookup_texture(bpath)
            burl = None
            bname = None
            if bte and bte.get('ok'):
                bidx = textures.index(bte)
                burl = f'/api/texture?sid={sid}&i={bidx}'
                bname = bte['name']
            bindings.append({'type': btype, 'path': bpath, 'stem': bstem, 'url': burl, 'name': bname})
        base_path = base_texture_path(texs)
        base_type = next((k for k in BASE_TEXTURE_TYPES if texs.get(k)), '')
        if not base_path:
            for b in bindings:
                if b['url'] and b['type'] not in AUX_TEXTURE_TYPES:
                    base_path = b['path']; base_type = b['type']; break
        stem = texture_stem(base_path)
        tex_entry = lookup_texture(base_path)
        tex_url = None
        tex_name = None
        if tex_entry and tex_entry.get('ok'):
            ti = textures.index(tex_entry)
            tex_url = f'/api/texture?sid={sid}&i={ti}'
            tex_name = tex_entry['name']
        nrm_path = texs.get('NRMR_NRRTMap') or texs.get('NormalMap') or ''
        nrm_stem = texture_stem(nrm_path)
        nrm_entry = lookup_texture(nrm_path)
        nrm_url = None
        nrm_name = None
        if nrm_entry and nrm_entry.get('ok'):
            ni = textures.index(nrm_entry)
            nrm_url = f'/api/texture?sid={sid}&i={ni}'
            nrm_name = nrm_entry['name']
        entry = {
            'index': idx,
            'name': mat.materialName,
            'flags': int(mat.flags.asInt32 & 0xffffffff),
            'flagsHex': '0x%x' % (mat.flags.asInt32 & 0xffffffff),
            'shaderType': int(mat.shaderType),
            'properties': props,
            'textures': texs,
            'textureBindings': bindings,
            'absoluteTextureCount': len(bindings),
            'baseTexturePath': base_path,
            'baseTextureType': base_type,
            'baseTextureStem': stem,
            'textureUrl': tex_url,
            'textureName': tex_name,
            'normalTexturePath': nrm_path,
            'normalTextureStem': nrm_stem,
            'normalTextureUrl': nrm_url,
            'normalTextureName': nrm_name,
            'previewColor': preview_color(mat.materialName),
        }
        mdf_json_by_index[idx] = entry
        all_materials.append(entry)

    mesh_materials = []
    for midx, mname in enumerate(pr.materialNameList):
        mat = None
        mdi = None
        # 优先用同下标的 MDF 材质（同名但不同贴图的材质也能区分）
        if 0 <= midx < len(mdf.materialList):
            cand = mdf.materialList[midx]
            if str(cand.materialName).lower() == str(mname).lower():
                mat = cand
                mdi = midx
        if mat is None:
            mat = mdf_by_name.get(mname)
        if mat is None:
            mat = mdf_by_lower.get(str(mname).lower())
        if mat is not None:
            if mdi is None:
                mdi = next((i for i, m in enumerate(mdf.materialList) if m is mat), None)
            if mdi is not None:
                e = dict(mdf_json_by_index[mdi])
                e['meshMaterialIndex'] = midx
                e['mdfIndex'] = mdi
                mesh_materials.append(e)
                continue
        mesh_materials.append({
            'meshMaterialIndex': midx,
            'mdfIndex': None,
            'name': mname,
            'flags': 0, 'flagsHex': '0x0', 'shaderType': 0,
            'properties': {}, 'textures': {},
            'textureBindings': [], 'absoluteTextureCount': 0,
            'baseTexturePath': '', 'baseTextureStem': '', 'baseTextureType': '',
            'textureUrl': None, 'textureName': None,
            'normalTexturePath': '', 'normalTextureStem': '',
            'normalTextureUrl': None, 'normalTextureName': None,
            'previewColor': preview_color(mname),
        })
    return mesh_materials, all_materials


# -------------------------------------------------------------- sessions ----
def is_bone_offsets(obj):
    if not isinstance(obj, dict) or len(obj) < 5:
        return False
    n = 0
    for k, v in obj.items():
        if isinstance(v, dict) and all(x in v for x in ('x', 'y', 'z')):
            try:
                float(v['x']); float(v['y']); float(v['z'])
                n += 1
            except Exception:
                pass
    return n >= 5


def prepare_skeletons(inputs, builtin=False):
    out = []
    seen = set()
    for name, data in inputs or []:
        if isinstance(data, str):
            data = data.encode('utf-8')
        h = hashlib.sha1(data).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        try:
            obj = json.loads(data.decode('utf-8'))
        except Exception:
            continue
        if not is_bone_offsets(obj):
            continue
        out.append({
            'id': 'sk%d' % len(out),
            'name': os.path.basename(str(name)),
            'data': data,
            'count': len(obj),
            'builtin': bool(builtin),
        })
    return out


def apply_bone_offsets_to_pr(pr, offsets):
    """把骨骼 JSON 的局部平移按权重加到预览顶点上（仅预览 LOD0 第一组）。"""
    if not offsets or not getattr(pr, 'skeleton', None):
        return
    bones = pr.skeleton.boneList or []
    weighted = pr.skeleton.weightedBones or []
    if not bones or not weighted:
        return
    memo = {}

    def world_delta(b):
        key = b.boneIndex
        if key in memo:
            return memo[key]
        o = offsets.get(b.boneName) or {}
        lx, ly, lz = float(o.get('x', 0) or 0), float(o.get('y', 0) or 0), float(o.get('z', 0) or 0)
        if b.parentIndex is not None and b.parentIndex >= 0 and b.parentIndex < len(bones):
            p = bones[b.parentIndex]
            pd = world_delta(p)
            M = p.worldMatrix.matrix
            wx = lx * M[0][0] + ly * M[1][0] + lz * M[2][0]
            wy = lx * M[0][1] + ly * M[1][1] + lz * M[2][1]
            wz = lx * M[0][2] + ly * M[1][2] + lz * M[2][2]
            res = (pd[0] + wx, pd[1] + wy, pd[2] + wz)
        else:
            res = (lx, ly, lz)
        memo[key] = res
        return res

    delta_by_name = {}
    for b in bones:
        delta_by_name[b.boneName] = world_delta(b)
    weighted_deltas = [delta_by_name.get(n, (0.0, 0.0, 0.0)) for n in weighted]
    if not weighted_deltas:
        return
    deltas = np.asarray(weighted_deltas, dtype=np.float32)
    try:
        subs = lod0_submeshes(pr)
    except Exception:
        return
    for sub in subs:
        if not sub.vertexPosList or not sub.weightList or not sub.weightIndicesList:
            continue
        n = len(sub.vertexPosList)
        if len(sub.weightList) != n or len(sub.weightIndicesList) != n:
            continue
        pos = np.asarray(sub.vertexPosList, dtype=np.float32)
        try:
            w = np.asarray(sub.weightList, dtype=np.float32)
            wi = np.asarray(sub.weightIndicesList, dtype=np.int32)
            if w.ndim == 1:
                w = w.reshape(n, -1)
            if wi.ndim == 1:
                wi = wi.reshape(n, -1)
            k = min(w.shape[1], wi.shape[1])
            if k <= 0:
                continue
            w = w[:, :k]
            wi = np.clip(wi[:, :k], 0, len(weighted_deltas) - 1)
            disp = (deltas[wi] * w[:, :, None]).sum(axis=1)
            sub.vertexPosList = (pos + disp).tolist()
        except Exception:
            continue


def handle_load_skeleton(sid, raw, name='bones.zip'):
    with SESSIONS_LOCK:
        session = SESSIONS.get(sid)
    if not session:
        raise ValueError('会话已过期，请重新导入模型')
    inputs = []
    if raw[:2] == b'PK':
        z = zipfile.ZipFile(io.BytesIO(raw))
        for info in z.infolist():
            if info.filename.lower().endswith('.json'):
                try:
                    inputs.append((info.filename, z.read(info)))
                except Exception:
                    pass
    else:
        inputs.append((name, raw))
    skels = prepare_skeletons(inputs)
    if not skels:
        raise ValueError('没有找到骨骼 JSON 文件（需要含骨骼名到 x/y/z 的 JSON）')
    with SESSIONS_LOCK:
        existing = {hashlib.sha1(sk['data']).hexdigest() for sk in session.get('skeletons', [])}
        for sk in skels:
            h = hashlib.sha1(sk['data']).hexdigest()
            if h in existing:
                continue
            existing.add(h)
            sk['id'] = 'sk%d' % len(session.setdefault('skeletons', []))
            session['skeletons'].append(sk)
        out = [{'id': sk['id'], 'name': sk['name'], 'count': sk['count'], 'builtin': bool(sk.get('builtin'))} for sk in session.get('skeletons', [])]
    return {'skeletons': out}


def render_geometry_with_skeleton(session, skeleton_id):
    offsets = {}
    if skeleton_id:
        for sk in session.get('skeletons') or []:
            if sk['id'] == skeleton_id:
                offsets = json.loads(sk['data'].decode('utf-8'))
                break
        else:
            raise ValueError('找不到所选骨骼')
    if session.get('multi'):
        parts = session.get('parts') or []
    else:
        parts = [{
            'mesh_name': session['mesh_name'], 'mesh_data': session['mesh_data'],
            'mdf_name': session['mdf_name'], 'mdf_data': session['mdf_data'],
        }]
    parsed = []
    for part in parts:
        pr, _, _ = parse_mesh_bytes(part['mesh_data'], part['mesh_name'], all_lods=False)
        if offsets:
            apply_bone_offsets_to_pr(pr, offsets)
        parsed.append(pr)
    layer_map = session.get('layer_map') or {}
    out = []
    gmin = [float('inf')] * 3
    gmax = [float('-inf')] * 3
    for gid, (pi, local_sub) in sorted(layer_map.items()):
        if pi >= len(parsed):
            continue
        try:
            subs = lod0_submeshes(parsed[pi])
            sub = subs[local_sub]
            pos = np.asarray(sub.vertexPosList, dtype=np.float32)
        except Exception:
            continue
        if pos.size == 0:
            continue
        pos = np.nan_to_num(pos, nan=0.0, posinf=0.0, neginf=0.0)
        for k in range(3):
            gmin[k] = min(gmin[k], float(pos[:, k].min()))
            gmax[k] = max(gmax[k], float(pos[:, k].max()))
        out.append({'id': int(gid), 'positions': np.round(pos.reshape(-1), 6).tolist()})
    if not out:
        raise ValueError('没有可更新的几何')
    bounds = {
        'min': gmin, 'max': gmax,
        'center': [(gmin[i] + gmax[i]) / 2 for i in range(3)],
        'size': [gmax[i] - gmin[i] for i in range(3)],
    }
    matched = 0
    warning = None
    if offsets:
        names = set()
        for pr in parsed:
            try:
                for b in pr.skeleton.boneList or []:
                    names.add(b.boneName)
            except Exception:
                pass
        matched = sum(1 for k in offsets.keys() if k in names)
        total = len(offsets)
        if total and matched < total * 0.5:
            warning = '所选骨骼只匹配当前模型 %d/%d 根骨骼，可能不是这个模型的骨骼（请选同名骨骼）' % (matched, total)
    return {'layers': out, 'bounds': bounds, 'skeleton': skeleton_id or None,
            'matchedBones': matched, 'totalBones': len(offsets), 'warning': warning}


def detect_cel_from_mdfs(mdfs, cel_files=None):
    reasons = []
    if cel_files:
        names = []
        for x in cel_files[:5]:
            n = os.path.basename(str(x))
            if n and n not in names:
                names.append(n)
        reasons.append('包含内置着色器/描边文件：' + '、'.join(names))
    marker_name = None
    for mdf in mdfs:
        try:
            mats = mdf.materialList
        except Exception:
            continue
        for mat in mats:
            for p in getattr(mat, 'propertyList', []) or []:
                if getattr(p, 'propName', None) != 'Film_Thickness':
                    continue
                vals = p.propValue if isinstance(p.propValue, (list, tuple)) else [p.propValue]
                try:
                    nums = [float(v) for v in vals]
                except Exception:
                    nums = []
                if any(abs(v - 137.5) < 0.8 for v in nums):
                    marker_name = getattr(mat, 'materialName', '?')
                    break
            if marker_name:
                break
        if marker_name:
            break
    if marker_name:
        reasons.append('材质 %s 的 Film_Thickness=137.5（内置卡通着色器标记）' % marker_name)
    return reasons


def create_session(mesh_name, mesh_data, mdf_name, mdf_data,
                   prefab_name=None, prefab_data=None, texture_inputs=None,
                   warnings=None, skeleton_inputs=None, cel_files=None):
    warnings = list(warnings or [])
    pr, mesh_version, has_shape_keys = parse_mesh_bytes(mesh_data, mesh_name, all_lods=True)
    mdf, mdf_version = parse_mdf_bytes(mdf_data, mdf_name)
    if has_shape_keys:
        warnings.append('检测到原 mesh 含 ShapeKey/BlendShape；本工具当前只编辑主网格，导出时可能不会保留 ShapeKey。')
    if len(pr.mainMeshLODList) > 1:
        warnings.append('检测到 %d 个 LOD；预览使用 LOD0，导出会尽量把材质层修改同步到所有 LOD。' % len(pr.mainMeshLODList))
    groups0 = pr.mainMeshLODList[0].visconGroupList
    if len(groups0) > 1:
        selected0 = preview_viscon_groups(pr)
        if len(selected0) < len(groups0):
            warnings.append('检测到 %d 个 viscon 组，其中有整模互斥变体；预览只显示主变体，其余组保留在导出中。' % len(groups0))
        else:
            warnings.append('检测到 %d 个 viscon 组；预览合并显示全部部件。' % len(groups0))
    textures = []
    for name, data in (texture_inputs or []):
        t = prepare_texture(name, data)
        if t is None:
            continue
        if not t['ok']:
            warnings.append('贴图 %s 跳过：%s' % (name, t.get('error', '不支持')))
            continue
        textures.append(t)
    sid = uuid.uuid4().hex
    skeletons = prepare_skeletons(skeleton_inputs)
    session = {
        'sid': sid,
        'created': time.time(),
        'skeletons': skeletons,
        'mesh_name': os.path.basename(mesh_name),
        'mesh_data': mesh_data,
        'mesh_version': mesh_version,
        'mdf_name': os.path.basename(mdf_name),
        'mdf_data': mdf_data,
        'mdf_version': mdf_version,
        'prefab_name': os.path.basename(prefab_name) if prefab_name else None,
        'prefab_data': prefab_data,
        'textures': textures,
    }
    with SESSIONS_LOCK:
        # Prune very old sessions (keep max 20).
        SESSIONS[sid] = session
        if len(SESSIONS) > 20:
            for old in sorted(SESSIONS, key=lambda k: SESSIONS[k]['created'])[:-20]:
                SESSIONS.pop(old, None)
    mesh_materials, all_materials = build_mesh_materials(pr, mdf, textures, sid)
    meta = {
        'meshName': session['mesh_name'],
        'mdfName': session['mdf_name'],
        'meshVersion': mesh_version,
        'mdfVersion': mdf_version,
        'lodCount': len(pr.mainMeshLODList),
        'hasShapeKeys': has_shape_keys,
        'prefabName': session['prefab_name'],
        'textureCount': len(textures),
        'mdfMaterialCount': len(all_materials),
    }
    data = preview_from_parsed(pr, mesh_materials, textures, sid, meta, warnings)
    data['mdfMaterials'] = all_materials
    data['skeletons'] = [{'id': sk['id'], 'name': sk['name'], 'count': sk['count'], 'builtin': bool(sk.get('builtin'))} for sk in skeletons]
    cel_reasons = detect_cel_from_mdfs([mdf], cel_files)
    data['builtinCel'] = bool(cel_reasons)
    data['celReasons'] = cel_reasons
    session['layer_map'] = {int(l['id']): (0, int(l['id'])) for l in data.get('layers', [])}
    return data


# --------------------------------------------------------------- import -----
def classify_files(files):
    mesh = None
    mdf = None
    prefabs = []
    textures = []
    warnings = []
    for f in files:
        name = str(f.get('name', 'unknown'))
        low = name.lower()
        if '.mesh' in low and (mesh is None):
            mesh = (name, f['data'])
        elif '.mdf2' in low and (mdf is None):
            mdf = (name, f['data'])
        elif '.pfb' in low:
            prefabs.append((name, f['data']))
        elif '.tex' in low or low.endswith(('.png', '.jpg', '.jpeg', '.webp')):
            textures.append((name, f['data']))
    return mesh, mdf, prefabs, textures, warnings


# ------------------------------------------------------------- pak import ---
def _pak_decompress(raw, kind, want, where=''):
    if kind == 0:
        out = raw
    elif kind == 1:
        try:
            out = zlib.decompress(raw, -15)
        except Exception:
            out = zlib.decompress(raw)
    else:
        out = None
        try:
            from compression import zstd  # Python 3.14 stdlib
            out = zstd.decompress(raw)
        except Exception:
            try:
                import zstandard
                out = zstandard.ZstdDecompressor().decompress(raw)
            except Exception:
                try:
                    import lz4.frame
                    out = lz4.frame.decompress(raw)
                except Exception:
                    out = None
        if out is None:
            raise ValueError('不支持的 pak 压缩类型 %d' % kind)
    if want and len(out) != want:
        raise ValueError('pak 解压后大小不符：%d != %d' % (len(out), want))
    return out


_MM = 0xFFFFFFFF
_MC1 = 0xCC9E2D51
_MC2 = 0x1B873593


def murmur3_32(data, seed=0xFFFFFFFF):
    h = seed
    n = len(data) & ~3
    for i in range(0, n, 4):
        k = data[i] | (data[i + 1] << 8) | (data[i + 2] << 16) | (data[i + 3] << 24)
        k = (k * _MC1) & _MM
        k = ((k << 15) | (k >> 17)) & _MM
        k = (k * _MC2) & _MM
        h ^= k
        h = ((h << 13) | (h >> 19)) & _MM
        h = (h * 5 + 0xE6546B64) & _MM
    tail = data[n:]
    k = 0
    if len(tail) >= 3:
        k ^= tail[2] << 16
    if len(tail) >= 2:
        k ^= tail[1] << 8
    if len(tail) >= 1:
        k ^= tail[0]
        k = (k * _MC1) & _MM
        k = ((k << 15) | (k >> 17)) & _MM
        k = (k * _MC2) & _MM
        h ^= k
    h ^= len(data) & _MM
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & _MM
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & _MM
    h ^= h >> 16
    return h & _MM


def path_hashes(path):
    p = str(path).replace('\\', '/')
    return (murmur3_32(p.lower().encode('utf-16le')),
            murmur3_32(p.upper().encode('utf-16le')))


_PL279_PATH_CACHE = {}


def _pl279_path_map():
    if not _PL279_PATH_CACHE:
        names = []
        for part in ('wst', 'arm', 'body', 'leg', 'helm'):
            for ext in ('mesh.2109148288', 'mdf2.23', 'chain.48', 'user.2'):
                names.append('natives/nsw/player/mod/f/pl279/f_%s279.%s' % (part, ext))
        names += [
            'natives/nsw/player/mod/f/pl279/f_wst279_drv.jcns.21',
            'natives/nsw/player/mod/f/bone/f_shadow.mesh.2109148288',
        ]
        for path in names:
            lo, up = path_hashes(path)
            _PL279_PATH_CACHE[lo] = (path, up)
    return _PL279_PATH_CACHE


def read_pak_entries(data, prefix='p'):
    """从 MHRise .pak 字节中取出 mesh/mdf/tex/pfb 资源（靠魔数识别，不依赖路径表）。"""
    if len(data) < 16 or data[:4] != b'KPKA':
        return []
    magic, major, minor, flags, count, _fp = struct.unpack_from('<4sBBHII', data, 0)
    if magic != b'KPKA':
        return []
    if flags & 8:
        raise ValueError('该 pak 条目表加密，暂不支持')
    stride = 48 if (major, minor) >= (4, 0) else 24
    if 16 + stride * count > len(data):
        raise ValueError('pak 条目表越界')
    out = []
    for idx in range(count):
        if stride == 48:
            lo, up, off, csz, dsz, attr, ck = struct.unpack_from(
                '<IIqqqqQ', data, 16 + 48 * idx)
        else:
            off, dsz, lo, up = struct.unpack_from('<qqII', data, 16 + 24 * idx)
            csz, attr = dsz, 0
        if off < 0 or csz < 0 or off + csz > len(data):
            continue
        try:
            payload = _pak_decompress(data[off:off + csz], attr & 0xF, dsz)
        except Exception:
            continue
        magic = payload[:4]
        base = '__%s_%03d' % (prefix, idx)
        entry = {'data': payload, 'lo': lo, 'up': up}
        known = _pl279_path_map().get(lo)
        if known and known[1] == up:
            entry['path'] = known[0]
        if magic == b'MESH':
            entry['name'] = base + '.mesh.2109148288'
        elif magic == b'MDF\x00':
            entry['name'] = base + '.mdf2.23'
        elif magic == b'TEX\x00':
            entry['name'] = base + '.tex.28'
        elif magic == b'PFB\x00':
            entry['name'] = base + '.pfb.17'
        else:
            continue
        out.append(entry)
    return out


def base_tex_stats(parts, textures):
    """统计这组部件里有多少个基础贴图（BaseDielectricMap）能在 pak 里匹配到。"""
    by_hash = {}
    for e in textures:
        if 'lo' in e:
            by_hash[e['lo']] = e
        if 'up' in e:
            by_hash[e['up']] = e
    matched = total = 0
    seen = set()
    for _m, xe in parts:
        try:
            mdf, _ = parse_mdf_bytes(xe['data'], xe['name'])
        except Exception:
            continue
        for mat in mdf.materialList:
            for t in mat.textureList:
                if str(getattr(t, 'textureType', '')) not in BASE_TEXTURE_TYPES:
                    continue
                path = str(getattr(t, 'texturePath', '')).replace('\\', '/').strip().lstrip('@')
                if not path:
                    continue
                key = (mat.materialName, path)
                if key in seen:
                    continue
                seen.add(key)
                total += 1
                hit = False
                for pref in ('', 'natives/stm/', 'natives/nsw/', 'natives/STM/', 'natives/NSW/'):
                    for suf in ('', '.28'):
                        cands = [pref + path + suf]
                        if not path.lower().endswith('.tex'):
                            cands.append(pref + path + '.tex' + suf)
                        for cand in cands:
                            lo, up = path_hashes(cand)
                            if lo in by_hash or up in by_hash:
                                hit = True
                                break
                        if hit:
                            break
                    if hit:
                        break
                if hit:
                    matched += 1
    return matched, total


def bind_pak_texture_names(parts, textures):
    """pak 贴图没有原文件名；用 MDF 里的贴图路径算 Murmur3 与 pak 条目哈希匹配，补回名字。"""
    by_hash = {}
    for e in textures:
        if 'lo' in e:
            by_hash[e['lo']] = e
        if 'up' in e:
            by_hash[e['up']] = e
    if not by_hash:
        return
    for _m, xe in parts:
        try:
            mdf, _ = parse_mdf_bytes(xe['data'], xe['name'])
        except Exception:
            continue
        for mat in mdf.materialList:
            for t in mat.textureList:
                path = str(getattr(t, 'texturePath', '')).replace('\\', '/').strip().lstrip('@')
                if not path:
                    continue
                cands = []
                for pref in ('', 'natives/stm/', 'natives/nsw/', 'natives/STM/', 'natives/NSW/'):
                    for suf in ('', '.28'):
                        cands.append(pref + path + suf)
                        if not path.lower().endswith('.tex'):
                            cands.append(pref + path + '.tex' + suf)
                for cand in cands:
                    lo, up = path_hashes(cand)
                    hit = by_hash.get(lo) or by_hash.get(up)
                    if hit is not None:
                        hit['name'] = path
                        break


def create_session_multi(parts, texture_inputs=None, warnings=None, skeleton_inputs=None, cel_files=None):
    """把同一个 mod 的多个 mesh/mdf 部件合并成一份预览；导出时再按部件拆回。"""
    warnings = list(warnings or [])
    sid = uuid.uuid4().hex
    skeletons = prepare_skeletons(skeleton_inputs)
    textures = []
    seen_tex = set()
    for name, data in texture_inputs or []:
        h = hashlib.sha1(data).hexdigest()
        if h in seen_tex:
            continue
        seen_tex.add(h)
        t = prepare_texture(name, data)
        if t is None:
            continue
        if not t['ok']:
            warnings.append('贴图 %s 跳过：%s' % (name, t.get('error', '不支持')))
            continue
        textures.append(t)

    combined_mesh = []
    combined_mdf = []
    combined_layers = []
    layer_map = {}
    mesh_mat_map = {}
    mdf_map = {}
    session_parts = []
    gmin = [float('inf')] * 3
    gmax = [float('-inf')] * 3
    mesh_names = []
    mdf_names = []
    first_ver = (0, 0)
    has_shape = False
    lod_count = 1

    for pi, part in enumerate(parts):
        try:
            pr, mv, sk = parse_mesh_bytes(part['mesh_data'], part['mesh_name'], all_lods=True)
            mdf, dfv = parse_mdf_bytes(part['mdf_data'], part['mdf_name'])
            local_mesh, local_all = build_mesh_materials(pr, mdf, textures, sid)
            meta_local = {
                'meshName': os.path.basename(part['mesh_name']),
                'mdfName': os.path.basename(part['mdf_name']),
                'meshVersion': mv, 'mdfVersion': dfv,
                'lodCount': len(pr.mainMeshLODList),
                'hasShapeKeys': sk, 'prefabName': None,
                'textureCount': len(textures), 'mdfMaterialCount': len(local_all),
            }
            pdata = preview_from_parsed(pr, local_mesh, textures, sid, meta_local, [])
        except Exception as e:
            warnings.append('部件 %s 跳过：%s' % (part.get('mesh_name'), e))
            continue

        slot = len(session_parts)
        local_mdf_to_global = {}
        for lm in local_all:
            gidx = len(combined_mdf)
            e = dict(lm)
            e['index'] = gidx
            combined_mdf.append(e)
            local_mdf_to_global[lm.get('index')] = gidx
            mdf_map[gidx] = (slot, lm.get('index'))

        local_mesh_off = len(combined_mesh)
        for lm in local_mesh:
            e = dict(lm)
            if e.get('mdfIndex') is not None:
                e['mdfIndex'] = local_mdf_to_global.get(e['mdfIndex'], e['mdfIndex'])
            gidx = len(combined_mesh)
            e['meshMaterialIndex'] = gidx
            combined_mesh.append(e)
            mesh_mat_map[gidx] = (slot, lm.get('meshMaterialIndex'))

        for layer in pdata['layers']:
            e = dict(layer)
            e['materialIndex'] = local_mesh_off + int(layer['materialIndex'])
            gid = len(combined_layers)
            local_sub = int(layer['id'])
            e['id'] = gid
            e['submeshIndex'] = gid
            combined_layers.append(e)
            layer_map[gid] = (slot, local_sub)

        b = pdata['bounds']
        for k in range(3):
            gmin[k] = min(gmin[k], b['min'][k])
            gmax[k] = max(gmax[k], b['max'][k])
        session_parts.append({
            'mesh_name': part['mesh_name'], 'mesh_data': part['mesh_data'],
            'mdf_name': part['mdf_name'], 'mdf_data': part['mdf_data'],
        })
        mesh_names.append(os.path.basename(part['mesh_name']))
        mdf_names.append(os.path.basename(part['mdf_name']))
        if not first_ver[0]:
            first_ver = (mv, dfv)
        has_shape = has_shape or bool(sk)
        lod_count = max(lod_count, len(pr.mainMeshLODList))

    if not combined_layers:
        raise ValueError('没有可显示的模型部件')

    bounds = {
        'min': gmin, 'max': gmax,
        'center': [(gmin[i] + gmax[i]) / 2 for i in range(3)],
        'size': [gmax[i] - gmin[i] for i in range(3)],
    }
    meta = {
        'meshName': ' + '.join(mesh_names[:4]) + (' 等 %d 个' % len(mesh_names) if len(mesh_names) > 4 else ''),
        'mdfName': ' + '.join(mdf_names[:4]) + (' 等 %d 个' % len(mdf_names) if len(mdf_names) > 4 else ''),
        'meshVersion': first_ver[0], 'mdfVersion': first_ver[1],
        'lodCount': lod_count, 'hasShapeKeys': has_shape,
        'prefabName': None, 'textureCount': len(textures),
        'mdfMaterialCount': len(combined_mdf), 'partCount': len(session_parts),
    }
    data = {
        'sid': sid, 'meta': meta, 'bounds': bounds, 'layers': combined_layers,
        'meshMaterialNames': [m['name'] for m in combined_mesh],
        'meshMaterials': combined_mesh,
        'textures': [{
            'index': i, 'name': t['name'], 'stem': t['stem'],
            'url': f'/api/texture?sid={sid}&i={i}', 'kind': t['kind'],
        } for i, t in enumerate(textures)],
        'warnings': warnings, 'mdfMaterials': combined_mdf,
        'skeletons': [{'id': sk['id'], 'name': sk['name'], 'count': sk['count'], 'builtin': bool(sk.get('builtin'))} for sk in skeletons],
    }
    session = {
        'sid': sid, 'created': time.time(), 'multi': True,
        'skeletons': skeletons,
        'parts': session_parts, 'textures': textures,
        'mesh_name': session_parts[0]['mesh_name'], 'mdf_name': session_parts[0]['mdf_name'],
        'mesh_version': first_ver[0], 'mdf_version': first_ver[1],
        'prefab_name': None, 'prefab_data': None,
        'layer_map': layer_map, 'mesh_mat_map': mesh_mat_map, 'mdf_map': mdf_map,
    }
    # 内置卡通检测：材质标记 + zip 内 shader/outline 文件
    cel_mdfs = []
    for pp in parts:
        try:
            mdf_obj, _ = parse_mdf_bytes(pp['mdf_data'], pp['mdf_name'])
            cel_mdfs.append(mdf_obj)
        except Exception:
            pass
    cel_reasons = detect_cel_from_mdfs(cel_mdfs, cel_files)
    data['builtinCel'] = bool(cel_reasons)
    data['celReasons'] = cel_reasons
    with SESSIONS_LOCK:
        SESSIONS[sid] = session
        if len(SESSIONS) > 20:
            for old in sorted(SESSIONS, key=lambda k: SESSIONS[k]['created'])[:-20]:
                SESSIONS.pop(old, None)
    return data


def handle_import(payload):
    files = payload.get('files', [])
    zip_select = (payload.get('zipSelect') or '').strip().lower()
    entries = []
    skeleton_inputs = []
    cel_files = []
    for f in files:
        name = str(f.get('name', 'unknown'))
        data = f.get('data')
        if data is None:
            continue
        if isinstance(data, str):
            try:
                data = base64.b64decode(data)
            except Exception as e:
                raise ValueError('文件 %s 的 base64 解码失败：%s' % (name, e))
        if data[:4] == b'KPKA' or name.lower().endswith('.pak'):
            try:
                entries.extend(read_pak_entries(data, 'pak%d' % len(entries)))
            except Exception as e:
                raise ValueError('pak 读取失败（%s）：%s' % (name, e))
        elif name.lower().endswith('.zip') or data[:4] == b'PK\x03\x04':
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for info in z.infolist():
                        if info.is_dir():
                            continue
                        n = info.filename
                        if n.startswith('__MACOSX/') or '/__MACOSX/' in n:
                            continue
                        low = n.lower()
                        raw = z.read(info)
                        if low.endswith('.spv') or ('shader_src' in low) or ('outline' in low) or ('cel' in low and low.endswith('.lua')):
                            cel_files.append(n)
                        if low.endswith('.json'):
                            try:
                                obj = json.loads(raw.decode('utf-8'))
                                if is_bone_offsets(obj):
                                    skeleton_inputs.append((n, raw))
                            except Exception:
                                pass
                            continue
                        if raw[:4] == b'KPKA' or low.endswith('.pak'):
                            try:
                                entries.extend(read_pak_entries(raw, 'pak%d' % len(entries)))
                            except Exception as e:
                                raise ValueError('zip 内 pak 读取失败（%s）：%s' % (n, e))
                            continue
                        if ('.mesh' in low or '.mdf2' in low or '.pfb' in low or
                                '.tex' in low or low.endswith(('.png', '.jpg', '.jpeg', '.webp'))):
                            entries.append({'name': n, 'data': raw})
            except Exception as e:
                raise ValueError('zip 读取失败：%s' % e)
        else:
            ln = name.lower()
            if ln.endswith('.spv') or ('shader_src' in ln) or ('outline' in ln):
                cel_files.append(name)
            if name.lower().endswith('.json'):
                try:
                    obj = json.loads(data.decode('utf-8'))
                    if is_bone_offsets(obj):
                        skeleton_inputs.append((name, data))
                    continue
                except Exception:
                    pass
            entries.append({'name': name, 'data': data})

    def uniq(lst):
        seen = set()
        out = []
        for e in lst:
            h = hashlib.sha1(e['data']).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            out.append(e)
        return out

    meshes = [e for e in entries if '.mesh' in e['name'].lower()]
    mdfs = [e for e in entries if '.mdf2' in e['name'].lower()]
    prefabs = [e for e in entries if '.pfb' in e['name'].lower()]
    textures = uniq([e for e in entries if ('.tex' in e['name'].lower() or
                                            e['name'].lower().endswith(('.png', '.jpg', '.jpeg', '.webp')))])
    # 本体贴图回退：某些随从/装备 mod 只带 mesh/mdf，贴图引用游戏本体资源（如雷狼龙 em057）。
    def append_vanilla_fallbacks():
        base_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'vanilla_tex')
        try:
            with open(os.path.join(base_dir, 'manifest.json'), 'r', encoding='utf-8') as mf:
                manifest = {str(k).replace('\\', '/').lstrip('@').lower(): v for k, v in json.load(mf).items()}
        except Exception:
            return
        existing = set()
        for t in textures:
            nm = str(t.get('name', '')).replace('\\', '/').lstrip('@').lower()
            existing.add(nm)
        refs = set()
        for xe in mdfs:
            try:
                mdf_obj, _ = parse_mdf_bytes(xe['data'], xe['name'])
            except Exception:
                continue
            for mat in mdf_obj.materialList:
                for tb in mat.textureList:
                    pth = str(getattr(tb, 'texturePath', '')).replace('\\', '/').strip().lstrip('@').lower()
                    if pth:
                        refs.add(pth)
        for ref in sorted(refs):
            fn = manifest.get(ref)
            if not fn or ref in existing:
                continue
            fp = os.path.join(base_dir, fn)
            try:
                with open(fp, 'rb') as f:
                    data = f.read()
                textures.append({'name': ref, 'data': data})
                existing.add(ref)
            except Exception:
                pass
    append_vanilla_fallbacks()
    if zip_select:
        meshes_sel = [e for e in meshes if zip_select in e['name'].lower()]
        mdfs_sel = [e for e in mdfs if zip_select in e['name'].lower()]
        if not meshes_sel or not mdfs_sel:
            meshes_sel = [e for e in meshes if zip_select in mesh_stem(e['name'])]
            mdfs_sel = [e for e in mdfs if zip_select in mdf_stem(e['name'])]
        meshes, mdfs = meshes_sel, mdfs_sel
    if not meshes or not mdfs:
        raise ValueError('没有在导入内容里找到 .mesh / .mdf2（pak 或含 pak 的 zip 也可以）')

    def source_of(name):
        m = re.match(r'^__([^_]+)_', name)
        return m.group(1) if m else 'loose'

    mesh_info_cache = {}

    def mesh_info(e):
        h = hashlib.sha1(e['data']).hexdigest()
        if h in mesh_info_cache:
            return mesh_info_cache[h]
        try:
            pr, _, _ = parse_mesh_bytes(e['data'], e['name'], all_lods=False)
            mats = {str(x).lower() for x in pr.materialNameList
                    if str(x).lower() not in ('', 'dummy')}
            verts = sum(len(sm.vertexPosList) for lod in pr.mainMeshLODList
                        for vg in lod.visconGroupList for sm in vg.subMeshList)
            subs = sum(len(vg.subMeshList) for lod in pr.mainMeshLODList
                       for vg in lod.visconGroupList)
        except Exception:
            mats, verts, subs = set(), 0, 0
        mesh_info_cache[h] = (mats, verts, subs)
        return mats, verts, subs

    def mesh_is_full_body(me):
        # A complete armor set packed into one mesh (usually f_body/f_helm)
        # must not be overlaid with another complete set from the same pak.
        mats, verts, subs = mesh_info(me)
        core = {'armor', 'leg', 'arm', 'waist', 'helm', 'inner'}
        return verts >= 30000 and len(mats & core) >= 3 and subs > 1

    mdf_info_cache = {}

    def mdf_info(e):
        h = hashlib.sha1(e['data']).hexdigest()
        if h in mdf_info_cache:
            return mdf_info_cache[h]
        try:
            mdf_obj, _ = parse_mdf_bytes(e['data'], e['name'])
            mats = {str(m.materialName).lower() for m in mdf_obj.materialList}
        except Exception:
            mats = set()
        mdf_info_cache[h] = mats
        return mats

    # 一个 mod zip 里可能有多个 pak（重复/PC-NS/高低模）；先选总可见几何最大的组。
    groups = {}
    for e in meshes:
        mats, verts, subs = mesh_info(e)
        if not mats:
            continue
        groups.setdefault(source_of(e['name']), []).append(e)
    if not groups:
        groups = {'all': meshes}
    best_group = max(groups, key=lambda g: sum(len(e['data']) for e in groups[g]))
    keep = {id(e) for e in groups[best_group]}
    meshes = [e for e in meshes if id(e) in keep]
    if best_group != 'all':
        mdfs = [e for e in mdfs if source_of(e['name']) == best_group] or mdfs
        prefabs = [e for e in prefabs if source_of(e['name']) == best_group]
    # 不再对 mesh 去重：同一份 mesh 字节可能对应男号/女号两套 MDF（贴图路径不同）。
    prefabs = uniq(prefabs)
    auto_warnings = []

    def entry_index(name):
        m = re.search(r'__[^_]+_(\d+)\.', name)
        return int(m.group(1)) if m else None

    variant_cache = {}

    def variant_of(xe):
        h = hashlib.sha1(xe['data']).hexdigest()
        if h in variant_cache:
            return variant_cache[h]
        var = ''
        try:
            mdf_obj, _ = parse_mdf_bytes(xe['data'], xe['name'])
            for mat in mdf_obj.materialList:
                for t in mat.textureList:
                    p = str(getattr(t, 'texturePath', '')).replace('\\', '/').lower()
                    mm = re.search(r'player/mod/([fm])/', p)
                    if mm:
                        var = '男号' if mm.group(1) == 'm' else '女号'
                        break
                if var:
                    break
        except Exception:
            pass
        variant_cache[h] = var
        return var

    mdf_by_stem = {mdf_stem(e.get('path') or e['name']): e for e in mdfs}
    used_mdfs = set()
    parts = []
    for me in meshes:
        mats, verts, subs = mesh_info(me)
        if not mats:
            continue
        candidates = []
        exact = mdf_by_stem.get(mesh_stem(me.get('path') or me['name']))
        if exact is not None:
            candidates.append(exact)
        for xe in mdfs:
            if mats & mdf_info(xe):
                candidates.append(xe)
        if not candidates:
            candidates = [max(mdfs, key=lambda e: len(e['data']))]
        mi = entry_index(me['name'])

        def mdf_score(xe):
            xi = entry_index(xe['name'])
            return (
                0 if source_of(xe['name']) == source_of(me['name']) else 1,
                0 if mats.issubset(mdf_info(xe)) else 1,
                0 if xe is exact else 1,
                -len(mats & mdf_info(xe)),
                0 if id(xe) not in used_mdfs else 1,
                abs(mi - xi) if (mi is not None and xi is not None) else 999,
                -len(xe['data']),
            )

        best_mdf = min(candidates, key=mdf_score)
        used_mdfs.add(id(best_mdf))
        parts.append((me, best_mdf))
    if not parts:
        raise ValueError('检测到 mesh/mdf 但都是 dummy 或无法配对')

    # 去掉完全相同的 (mesh,mdf) 组合（重复 pak），保留不同变体。
    seen_pairs = set()
    uniq_parts = []
    for me, xe in parts:
        k = (hashlib.sha1(me['data']).hexdigest(), hashlib.sha1(xe['data']).hexdigest())
        if k in seen_pairs:
            continue
        seen_pairs.add(k)
        uniq_parts.append((me, xe))
    parts = uniq_parts
    variant_stats = {}
    for p in parts:
        v = variant_of(p[1])
        if v not in variant_stats:
            variant_stats[v] = base_tex_stats([q for q in parts if variant_of(q[1]) == v], textures)
    parts.sort(key=lambda p: (-variant_stats.get(variant_of(p[1]), (0, 0))[0],
                              variant_of(p[1]), -len(p[0]['data'])))

    full_body_idx = {i for i, (cm, _cx) in enumerate(parts) if mesh_is_full_body(cm)}
    choice = payload.get('choice')
    if choice is None and len(parts) > 1:
        choices = []
        groups = {}
        for ci, (cm, cx) in enumerate(parts):
            groups.setdefault(variant_of(cx), []).append(ci)
        # 合并选项排在最前面，优先推荐贴图最全的变体（如男号 6/6）。
        for var, idxs in sorted(groups.items(),
                                key=lambda kv: (-variant_stats.get(kv[0], (0, 0))[0], kv[0])):
            if len(idxs) < 2 or sum(1 for i in idxs if i in full_body_idx) > 1:
                continue
            key = ('all:' + var) if var else 'all'
            tm, tt = variant_stats.get(var, (0, 0))
            hint = '，贴图 %d/%d' % (tm, tt) if tt else ''
            choices.append({
                'index': key,
                'label': '合并全部 %d 个部件%s' % (len(idxs), ('（' + var + hint + '）' if var else (('（贴图 %d/%d）' % (tm, tt)) if tt else ''))),
                'materials': [],
                'vertices': sum(mesh_info(parts[i][0])[1] for i in idxs),
                'layers': sum(mesh_info(parts[i][0])[2] for i in idxs),
                'variant': var,
            })
        for ci, (cm, cx) in enumerate(parts):
            cmats, cverts, csubs = mesh_info(cm)
            var = variant_of(cx)
            prefix = (var + ' · ') if var else ''
            stem = mesh_stem(cm.get('path') or cm['name'])
            body_tag = ''
            if ci in full_body_idx:
                body_tag = ' · 全身甲（带盾）' if 'shield' in cmats else ' · 全身甲（无盾）'
            label = prefix + stem + body_tag + ' · ' + '、'.join(sorted(cmats)[:4]) + ' · %d 顶点 · %d 层' % (cverts, csubs)
            choices.append({
                'index': ci, 'label': label, 'materials': sorted(cmats),
                'vertices': cverts, 'layers': csubs, 'variant': var,
            })
        return {'needsChoice': True, 'choices': choices, 'warnings': auto_warnings}

    if choice is not None:
        cs = str(choice)
        if cs.startswith('all'):
            if ':' in cs:
                vkey = cs.split(':', 1)[1]
                parts = [p for p in parts if variant_of(p[1]) == vkey]
                if not parts:
                    raise ValueError('选择的模型组为空')
            # Older clients may send "all" even when the modal no longer offers
            # it. Never overlay two complete armor sets; keep the largest one.
            full = [p for p in parts if mesh_is_full_body(p[0])]
            if len(full) > 1:
                best = max(full, key=lambda p: mesh_info(p[0])[1])
                parts = [best]
                auto_warnings.append('检测到多个全身甲变体，已只保留体积最大的一件；其余变体请单独选择。')
            else:
                auto_warnings.append('已选择合并 %d 个部件（%s）。' %
                                     (len(parts), variant_of(parts[0][1]) or '默认'))
        else:
            try:
                idx = int(cs)
            except Exception:
                raise ValueError('模型选择无效')
            if not (0 <= idx < len(parts)):
                raise ValueError('模型选择超出范围')
            parts = [parts[idx]]
            auto_warnings.append('已选择部件：%s%s' %
                                 ((variant_of(parts[0][1]) + ' / ') if variant_of(parts[0][1]) else '',
                                  '、'.join(sorted(mesh_info(parts[0][0])[0]))))

    if len(parts) > 1:
        auto_warnings.append('已自动合并 %d 个部件显示（%s）。' %
                             (len(parts), ', '.join(mesh_stem(m['name']) for m, _ in parts[:6])))
        auto_warnings.append('多部件 mod 的导出会按部件分别生成 mesh/mdf；prefab 暂不自动注入。')
        bind_pak_texture_names(parts, textures)
        texture_inputs = [(e['name'], e['data']) for e in textures]
        return create_session_multi(
            [{'mesh_name': m.get('path') or m['name'], 'mesh_data': m['data'],
              'mdf_name': x.get('path') or x['name'], 'mdf_data': x['data']} for m, x in parts],
            texture_inputs, auto_warnings, skeleton_inputs, cel_files)

    mesh, mdf = parts[0]
    prefab = None
    stem = mesh_stem(mesh['name'])
    if prefabs:
        sel = [e for e in prefabs if stem and stem in e['name'].lower()]
        if sel:
            prefab = sel[0]
        elif len(prefabs) == 1:
            prefab = prefabs[0]
    warnings = list(auto_warnings)
    if not prefab:
        warnings.append('未选择 prefab；卡通包会导出描边 mesh/mdf，但不会自动改 prefab。')
    bind_pak_texture_names([(mesh, mdf)], textures)
    texture_inputs = [(e['name'], e['data']) for e in textures]
    return create_session(mesh.get('path') or mesh['name'], mesh['data'],
                          mdf.get('path') or mdf['name'], mdf['data'],
                          prefab['name'] if prefab else None, prefab['data'] if prefab else None,
                          texture_inputs, warnings, skeleton_inputs, cel_files)


def handle_demo():
    demo = ASSETS / 'demo'
    if not demo.exists():
        raise ValueError('缺少示例资源')
    entries = []
    for p in sorted(demo.iterdir()):
        if p.is_file():
            entries.append({'name': p.name, 'data': p.read_bytes()})
    meshes = [e for e in entries if '.mesh' in e['name'].lower()]
    mdfs = [e for e in entries if '.mdf2' in e['name'].lower()]
    prefabs = [e for e in entries if '.pfb' in e['name'].lower()]
    textures = [e for e in entries if '.tex' in e['name'].lower() or e['name'].lower().endswith(('.png', '.jpg'))]
    if not meshes or not mdfs:
        raise ValueError('示例资源不完整')
    mesh, mdf = meshes[0], mdfs[0]
    prefab = prefabs[0] if prefabs else None
    return create_session(mesh['name'], mesh['data'], mdf['name'], mdf['data'],
                          prefab['name'] if prefab else None, prefab['data'] if prefab else None,
                          [(e['name'], e['data']) for e in textures],
                          ['已加载示例模型（含 prefab）。'])


# --------------------------------------------------------------- export -----
def build_hull_mesh(pr, submeshes, thickness):
    if not submeshes or thickness <= 0:
        return None
    sm = {}
    normals_for = {}
    for s in submeshes:
        n = len(s.vertexPosList)
        nor = np.asarray(s.normalList, dtype=np.float32) if s.normalList is not None else None
        if nor is None or nor.shape != (n, 3):
            nor = np.zeros((n, 3), dtype=np.float32)
        normals_for[id(s)] = nor
        for v in range(n):
            p = s.vertexPosList[v]
            nv = nor[v]
            l = float(np.sqrt(float(nv[0]) ** 2 + float(nv[1]) ** 2 + float(nv[2]) ** 2)) or 1.0
            key = (round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5))
            acc = sm.setdefault(key, [0.0, 0.0, 0.0])
            acc[0] += float(nv[0]) / l
            acc[1] += float(nv[1]) / l
            acc[2] += float(nv[2]) / l

    pos, nor_out, tan_out, uv_out, wt_out, wi_out, faces = [], [], [], [], [], [], []
    for s in submeshes:
        nor = normals_for[id(s)]
        if not s.faceList:
            continue
        n = len(s.vertexPosList)
        used = sorted({int(v) for f in s.faceList for v in f if 0 <= int(v) < n})
        hmap = {}
        have_tan = s.tangentList is not None and len(s.tangentList) >= n
        have_uv = s.uvList is not None and len(s.uvList) >= n
        have_w = s.weightList is not None and s.weightIndicesList is not None and len(s.weightList) >= n and len(s.weightIndicesList) >= n
        for v in used:
            p = s.vertexPosList[v]
            nv = nor[v]
            key = (round(float(p[0]), 5), round(float(p[1]), 5), round(float(p[2]), 5))
            acc = sm[key]
            l = float(np.sqrt(acc[0] ** 2 + acc[1] ** 2 + acc[2] ** 2)) or 1.0
            dx, dy, dz = acc[0] / l, acc[1] / l, acc[2] / l
            hmap[v] = len(pos)
            pos.append([float(p[0]) + dx * thickness, float(p[1]) + dy * thickness, float(p[2]) + dz * thickness])
            nor_out.append([float(nv[0]), float(nv[1]), float(nv[2])])
            if have_tan:
                t = s.tangentList[v]
                tan_out.append([float(t[0]), float(t[1]), float(t[2]), float(t[3]) if len(t) > 3 else 1.0])
            else:
                tan_out.append([1.0, 0.0, 0.0, 1.0])
            if have_uv:
                u = s.uvList[v]
                uv_out.append([float(u[0]), float(u[1])])
            else:
                uv_out.append([0.0, 0.0])
            if have_w:
                wt_out.append([float(x) for x in s.weightList[v]])
                wi_out.append([int(x) for x in s.weightIndicesList[v]])
            else:
                wt_out.append([1.0] + [0.0] * 7)
                wi_out.append([0] * 8)
        for f in s.faceList:
            a, b, c = int(f[0]), int(f[1]), int(f[2])
            if a in hmap and b in hmap and c in hmap:
                faces.append([hmap[c], hmap[b], hmap[a]])  # reverse winding
    if not pos or not faces:
        return None
    if len(pos) >= 65535:
        raise ValueError('描边外壳顶点数超过 16 位上限（%d >= 65535），请减少参与描边的层或拆件。' % len(pos))
    ns = SubMesh()
    ns.vertexPosList = pos
    ns.normalList = np.array(nor_out, dtype=np.float32)
    ns.tangentList = np.array(tan_out, dtype=np.float32)
    ns.uvList = np.array(uv_out, dtype=np.float32)
    ns.uv2List = []
    ns.colorList = []
    ns.weightList = np.array(wt_out, dtype=np.float32)
    ns.weightIndicesList = np.array(wi_out, dtype=np.uint8)
    ns.faceList = faces
    ns.materialIndex = 0
    ns.isReusedMesh = False

    out = ParsedREMesh()
    out.materialNameList = ['dummy']
    out.skeleton = copy.deepcopy(pr.skeleton)
    lod = LODLevel()
    lod.lodDistance = 0.0
    vg = VisconGroup()
    vg.visconGroupNum = 0
    vg.subMeshList = [ns]
    lod.visconGroupList = [vg]
    out.mainMeshLODList = [lod]
    out.boundingBox = copy.deepcopy(pr.boundingBox)
    out.boundingBox.min.x = min(float(p[0]) for p in pos) - 0.03
    out.boundingBox.min.y = min(float(p[1]) for p in pos) - 0.03
    out.boundingBox.min.z = min(float(p[2]) for p in pos) - 0.03
    out.boundingBox.max.x = max(float(p[0]) for p in pos) + 0.03
    out.boundingBox.max.y = max(float(p[1]) for p in pos) + 0.03
    out.boundingBox.max.z = max(float(p[2]) for p in pos) + 0.03
    out.boundingSphere = copy.deepcopy(pr.boundingSphere)
    out.boundingSphere.r = max(out.boundingSphere.r, 0.03)
    out.bufferHasPosition = True
    out.bufferHasNorTan = True
    out.bufferHasUV = True
    out.bufferHasWeight = True
    out.bufferHasUV2 = False
    out.bufferHasColor = False
    out.bufferHasIntFaces = False
    out.bufferHasExtraWeight = False
    out.bufferHasSecondaryWeight = False
    return out


def apply_material_edits(mdf, edits):
    for edit in edits or []:
        try:
            idx = int(edit.get('index'))
        except Exception:
            continue
        if not (0 <= idx < len(mdf.materialList)):
            continue
        mat = mdf.materialList[idx]
        props = edit.get('properties') or {}
        for p in mat.propertyList:
            if p.propName in props:
                vals = props[p.propName]
                if not isinstance(vals, (list, tuple)):
                    vals = [vals]
                if len(vals) == p.paramCount:
                    try:
                        p.propValue = [float(x) for x in vals]
                    except Exception:
                        pass
        if 'flagsHex' in edit and edit['flagsHex'] is not None:
            try:
                mat.flags.asInt32 = to_signed32(int(str(edit['flagsHex']), 0))
            except Exception:
                pass


def apply_layer_edits(pr, layers_edit):
    """Apply layer visibility/material edits with flattened (group, submesh) ids.

    Preview layer ids are the flattened index across all LOD0 viscon groups.
    A group that is intentionally not shown in the preview stays untouched in
    the export; edits only affect the flattened ids sent by the frontend.
    """
    if not pr.mainMeshLODList or not pr.mainMeshLODList[0].visconGroupList:
        raise ValueError('mesh 结构不完整')
    groups0 = pr.mainMeshLODList[0].visconGroupList
    flat = []
    for gi, vg in enumerate(groups0):
        for si, sub in enumerate(vg.subMeshList):
            flat.append((gi, si, sub))
    if not flat:
        raise ValueError('mesh 没有可编辑的子网格')
    if not layers_edit:
        layers_edit = [{'submeshIndex': i, 'materialIndex': int(sub.materialIndex),
                        'visible': True, 'outline': True}
                       for i, (_, _, sub) in enumerate(flat)]
    edit_by_idx = {}
    ordered = []
    for le in layers_edit:
        try:
            idx = int(le.get('submeshIndex'))
        except Exception:
            continue
        if 0 <= idx < len(flat) and idx not in edit_by_idx:
            edit_by_idx[idx] = le
            ordered.append(idx)
    if not ordered:
        ordered = list(range(len(flat)))
        for i in ordered:
            edit_by_idx[i] = {'submeshIndex': i, 'materialIndex': int(flat[i][2].materialIndex),
                              'visible': True, 'outline': True}
    visible_order = [i for i in ordered if edit_by_idx[i].get('visible', True)]
    if not visible_order:
        raise ValueError('至少保留一个可见材质层')
    edits_gs = {(flat[i][0], flat[i][1]): edit_by_idx[i] for i in ordered}
    hull_subs = [flat[i][2] for i in ordered
                 if edit_by_idx[i].get('visible', True) and edit_by_idx[i].get('outline', True)]

    # Material values and visibility are synchronized to matching LODs/groups.
    for lod in pr.mainMeshLODList:
        for gi, vg in enumerate(lod.visconGroupList):
            group_edits = {si: edits_gs[(gi, si)] for (g, si) in edits_gs if g == gi}
            if not group_edits:
                continue
            for si, sub in enumerate(vg.subMeshList):
                le = group_edits.get(si)
                if le is None or le.get('materialIndex') is None:
                    continue
                try:
                    mi = int(le['materialIndex'])
                except Exception:
                    continue
                if 0 <= mi < len(pr.materialNameList):
                    sub.materialIndex = mi
            ordered_si = [si for (gi0, si) in edits_gs if gi0 == gi]
            # Keep the frontend order, drop hidden layers, and preserve any
            # submesh that was not part of this preview selection.
            new_subs = []
            used = set()
            for si in ordered_si:
                if si >= len(vg.subMeshList):
                    continue
                used.add(si)
                if group_edits.get(si, {}).get('visible', True):
                    new_subs.append(vg.subMeshList[si])
            for si, sub in enumerate(vg.subMeshList):
                if si not in used:
                    new_subs.append(sub)
            vg.subMeshList = new_subs
    return hull_subs

def filename_base_for_export(session, prefab_info=None, hull=False):
    mesh_ver = session['mesh_version']
    mdf_ver = session['mdf_version']
    if prefab_info:
        orig_mesh = prefab_info['orig_mesh']
        orig_mdf = prefab_info['orig_mdf']
        def base_with_version(res, ext, version, suffix=''):
            base = os.path.basename(res).replace('\\', '/')
            if base.lower().endswith(ext):
                core = base[:-len(ext)]
            else:
                core = os.path.splitext(base)[0]
            core += suffix
            return core + ext + '.' + str(version)
        main_mesh = base_with_version(orig_mesh, '.mesh', mesh_ver)
        main_mdf = base_with_version(orig_mdf, '.mdf2', mdf_ver)
        hull_mesh = base_with_version(prefab_info['hull_mesh'], '.mesh', mesh_ver) if hull else None
        hull_mdf = base_with_version(prefab_info['hull_mdf'], '.mdf2', mdf_ver) if hull else None
        return main_mesh, main_mdf, hull_mesh, hull_mdf
    # No prefab: use uploaded base names.
    def norm_name(name, ext, version):
        base = os.path.basename(name.replace('\\', '/'))
        m = re.match(r'^(.*?)' + re.escape(ext) + r'(?:\.\d+)?$', base, re.I)
        core = m.group(1) if m else os.path.splitext(base)[0]
        return core + ext + '.' + str(version)
    main_mesh = norm_name(session['mesh_name'], '.mesh', mesh_ver)
    main_mdf = norm_name(session['mdf_name'], '.mdf2', mdf_ver)
    if not hull:
        return main_mesh, main_mdf, None, None
    core_mesh = re.sub(r'\.mesh\.\d+$', '', main_mesh, flags=re.I)
    core_mdf = re.sub(r'\.mdf2\.\d+$', '', main_mdf, flags=re.I)
    return main_mesh, main_mdf, core_mesh + '_hull.mesh.' + str(mesh_ver), core_mdf + '_hull.mdf2.' + str(mdf_ver)


def export_multi_session(session, edits, cel, thickness_mm):
    """多部件会话：把前端对合并预览的编辑按部件映射回去，分别导出。"""
    layers_all = edits.get('layers') or []
    mats_all = edits.get('materials') or []
    layer_by_gid = {}
    for le in layers_all:
        try:
            layer_by_gid[int(le.get('submeshIndex'))] = le
        except Exception:
            pass
    mat_by_gidx = {}
    for me in mats_all:
        try:
            mat_by_gidx[int(me.get('index'))] = me
        except Exception:
            pass

    warnings = ['多部件 mod 暂不自动注入 prefab（导出 mesh/mdf/hull 仍可用）。']
    out_files = {}
    for pi, part in enumerate(session['parts']):
        pr, mv, _ = parse_mesh_bytes(part['mesh_data'], part['mesh_name'], all_lods=True)
        mdf, dfv = parse_mdf_bytes(part['mdf_data'], part['mdf_name'])
        part_layers = []
        for gid, (p_idx, local_sub) in session.get('layer_map', {}).items():
            if p_idx != pi:
                continue
            ge = layer_by_gid.get(gid)
            if ge is None:
                continue
            le = {
                'submeshIndex': local_sub,
                'visible': ge.get('visible', True),
                'outline': ge.get('outline', True),
            }
            mi = ge.get('materialIndex')
            if mi is not None:
                try:
                    mm = session.get('mesh_mat_map', {}).get(int(mi))
                    if mm and mm[0] == pi:
                        le['materialIndex'] = mm[1]
                except Exception:
                    pass
            part_layers.append(le)

        part_mats = []
        for gidx, me in mat_by_gidx.items():
            mm = session.get('mdf_map', {}).get(gidx)
            if mm and mm[0] == pi:
                e = dict(me)
                e['index'] = mm[1]
                part_mats.append(e)
        apply_material_edits(mdf, part_mats)
        hull_subs = apply_layer_edits(pr, part_layers)

        hull = None
        if cel.get('enabled', False) and thickness_mm > 0 and hull_subs:
            hull = build_hull_mesh(pr, hull_subs, thickness_mm / 1000.0)

        pseudo = {
            'mesh_name': part['mesh_name'], 'mdf_name': part['mdf_name'],
            'mesh_version': mv, 'mdf_version': dfv,
        }
        main_mesh_name, main_mdf_name, hull_mesh_name, hull_mdf_name = filename_base_for_export(
            pseudo, None, hull=bool(hull))
        for name, data in (
            (main_mesh_name, write_mesh_bytes(pr, mv)),
            (main_mdf_name, write_mdf_bytes(mdf, dfv)),
        ):
            key = name
            if key in out_files:
                key = 'part%d_%s' % (pi, name)
            out_files[key] = data
        if hull is not None:
            hname = hull_mesh_name if hull_mesh_name not in out_files else 'part%d_%s' % (pi, hull_mesh_name)
            out_files[hname] = write_mesh_bytes(hull, mv)
            dname = hull_mdf_name if hull_mdf_name not in out_files else 'part%d_%s' % (pi, hull_mdf_name)
            out_files[dname] = OUTLINE_MDF.read_bytes()

    note = [
        'MHRise 模型工坊导出包（多部件）',
        '',
        '共 %d 个部件，已按部件分别导出 mesh/mdf。' % len(session['parts']),
        '描边厚度：%.2f mm（如启用卡通包）。' % thickness_mm,
        '多部件 mod 的 prefab 未自动注入；需要手动把 hull 作为第二个 via.render.Mesh 挂接。',
    ]
    if warnings:
        note.extend(['', '提示：'] + ['- ' + w for w in warnings])
    out_files['说明.txt'] = ('\n'.join(note) + '\n').encode('utf-8')
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in out_files.items():
            z.writestr(name, data)
    return zbuf.getvalue(), warnings


def handle_export(payload):
    sid = payload.get('sid')
    with SESSIONS_LOCK:
        session = SESSIONS.get(sid)
    if not session:
        raise ValueError('会话已过期，请重新导入模型')
    edits = payload.get('edits') or {}
    cel = edits.get('cel') or {}
    cel_on = bool(cel.get('enabled', False))
    thickness_mm = float(cel.get('thickness', 7.5) or 0.0)
    thickness_mm = max(0.0, min(50.0, thickness_mm))

    if session.get('multi'):
        return export_multi_session(session, edits, cel, thickness_mm)

    pr, mesh_ver, _ = parse_mesh_bytes(session['mesh_data'], session['mesh_name'], all_lods=True)
    mdf, mdf_ver = parse_mdf_bytes(session['mdf_data'], session['mdf_name'])
    apply_material_edits(mdf, edits.get('materials'))
    hull_subs = apply_layer_edits(pr, edits.get('layers'))

    warnings = []
    hull = None
    if cel_on:
        if thickness_mm <= 0:
            warnings.append('描边厚度为 0，未生成描边外壳。')
        elif not hull_subs:
            warnings.append('没有勾选参与描边的材质层，未生成描边外壳。')
        else:
            hull = build_hull_mesh(pr, hull_subs, thickness_mm / 1000.0)
            if hull is None:
                warnings.append('没有可用的描边几何，未生成描边外壳。')

    # Only inject the prefab when there is actually an outline hull to attach.
    prefab_info = None
    prefab_injected = None
    if hull is not None and session.get('prefab_data'):
        try:
            prefab_injected, prefab_info = inject_prefab(session['prefab_data'], session['prefab_name'])
        except Exception as e:
            warnings.append('prefab 注入失败（将不包含修改后的 prefab）：%s' % e)
            prefab_injected = None
            prefab_info = None

    main_mesh_name, main_mdf_name, hull_mesh_name, hull_mdf_name = filename_base_for_export(
        session, prefab_info, hull=bool(hull))
    mesh_bytes = write_mesh_bytes(pr, mesh_ver)
    mdf_bytes = write_mdf_bytes(mdf, mdf_ver)
    out_files = {main_mesh_name: mesh_bytes, main_mdf_name: mdf_bytes}
    if hull is not None:
        hull_bytes = write_mesh_bytes(hull, mesh_ver)
        out_files[hull_mesh_name] = hull_bytes
        out_files[hull_mdf_name] = OUTLINE_MDF.read_bytes()

    if prefab_injected is not None and session.get('prefab_name'):
        out_files[session['prefab_name']] = prefab_injected

    note = []
    note.append('MHRise 模型工坊导出包')
    note.append('')
    note.append('主模型 mesh：%s' % main_mesh_name)
    note.append('材质 mdf：%s' % main_mdf_name)
    if hull is not None:
        note.append('描边外壳 mesh：%s' % hull_mesh_name)
        note.append('描边 dummy 材质：%s' % hull_mdf_name)
        note.append('描边厚度：%.2f mm；导出外壳为反向绕序黑壳。' % thickness_mm)
    if prefab_injected is not None:
        note.append('prefab：%s（已注入第二个 via.render.Mesh 指向描边外壳）' % session['prefab_name'])
    elif session.get('prefab_data'):
        note.append('prefab：上传的 prefab 未修改（注入失败或未启用卡通描边）。')
    else:
        note.append('未上传 prefab：描边外壳需要在 prefab 中作为第二个 via.render.Mesh 挂接，或下次导入时附带 prefab。')
    note.append('')
    note.append('说明：卡通预览的 Toon 色阶是实时预览效果；导出到 MHRise 的卡通包提供黑色反向壳描边 + 你在材质面板中修改的 MDF 参数。')
    if warnings:
        note.append('')
        note.append('提示：')
        note.extend('- ' + w for w in warnings)
    out_files['说明.txt'] = ('\n'.join(note) + '\n').encode('utf-8')

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name, data in out_files.items():
            z.writestr(name, data)
    return zbuf.getvalue(), warnings


# ---------------------------------------------------------------- HTTP ------
MIME = {
    '.html': 'text/html; charset=utf-8',
    '.js': 'text/javascript; charset=utf-8',
    '.mjs': 'text/javascript; charset=utf-8',
    '.wasm': 'application/wasm',
    '.css': 'text/css; charset=utf-8',
    '.json': 'application/json; charset=utf-8',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.webp': 'image/webp',
    '.webmanifest': 'application/manifest+json',
}


class Handler(BaseHTTPRequestHandler):
    server_version = 'ModStudio/1.0'

    def log_message(self, fmt, *args):
        # Keep the console reasonably quiet.
        try:
            msg = fmt % args
            if '/api/' in msg or ' 404 ' in msg or ' 500 ' in msg:
                sys.stderr.write('[modstudio] ' + msg + '\n')
        except Exception:
            pass

    def send_json(self, obj, status=200):
        body = json.dumps(json_clean(obj), ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, data, status=200, ctype='application/octet-stream', extra=None):
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def serve_file(self, path):
        try:
            data = path.read_bytes()
        except Exception:
            self.send_error(404)
            return
        ctype = MIME.get(path.suffix.lower()) or mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
        self.send_bytes(data, 200, ctype)

    def do_GET(self):
        parsed = urlparse(self.path)
        p = parsed.path
        if p == '/api/health':
            self.send_json({'ok': True, 'app': 'modstudio'})
            return
        if p in ('/', '/index.html'):
            self.serve_file(STATIC / 'index.html')
            return
        if p in ('/style.css', '/app.js', '/app-config.js', '/three.module.js', '/bundle.js',
                 '/icon-192.png', '/icon-512.png') or p.startswith('/addons/'):
            rel = p.lstrip('/')
            target = (STATIC / rel).resolve()
            if not str(target).startswith(str(STATIC.resolve())):
                self.send_error(403); return
            self.serve_file(target)
            return
        if p == '/manifest.webmanifest':
            self.serve_file(STATIC / 'manifest.webmanifest')
            return
        if p.startswith('/static/'):
            rel = p[len('/static/'):]
            target = (STATIC / rel).resolve()
            if not str(target).startswith(str(STATIC.resolve())):
                self.send_error(403); return
            self.serve_file(target)
            return
        if p.startswith('/vendor/'):
            rel = p[len('/vendor/'):]
            target = (STATIC / 'vendor' / rel).resolve()
            if not str(target).startswith(str((STATIC / 'vendor').resolve())):
                self.send_error(403); return
            self.serve_file(target)
            return
        if p == '/api/texture':
            qs = parse_qs(parsed.query)
            sid = (qs.get('sid') or [''])[0]
            idx = (qs.get('i') or ['0'])[0]
            with SESSIONS_LOCK:
                session = SESSIONS.get(sid)
            if not session:
                self.send_error(404); return
            try:
                data, mime = get_texture_bytes(session, int(idx))
            except Exception as e:
                self.send_error(404); return
            self.send_bytes(data, 200, mime)
            return
        if p == '/api/demo':
            try:
                data = handle_demo()
                self.send_json(data)
            except Exception as e:
                self.send_json({'error': str(e)}, 400)
            return
        self.send_error(404)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Content-Length', '0')
        self.end_headers()

    def do_POST(self):
        parsed = urlparse(self.path)
        p = parsed.path
        length = int(self.headers.get('Content-Length', '0') or '0')
        if length > 256 * 1024 * 1024:
            self.send_json({'error': '请求太大'}, 413); return
        if p == '/api/import_raw':
            try:
                q = parse_qs(parsed.query)
                name = (q.get('name') or ['upload.zip'])[0]
                choice = (q.get('choice') or [None])[0]
                raw = self.rfile.read(length) if length else b''
                payload = {'files': [{'name': name, 'data': raw}], 'choice': choice}
                data = handle_import(payload)
                self.send_json(data)
            except Exception as e:
                self.send_json({'error': str(e)}, 400)
            return
        if p == '/api/load_skeleton':
            try:
                q = parse_qs(parsed.query)
                sid = (q.get('sid') or [''])[0]
                name = (q.get('name') or ['bones.zip'])[0]
                raw = self.rfile.read(length) if length else b''
                data = handle_load_skeleton(sid, raw, name)
                self.send_json(data)
            except Exception as e:
                self.send_json({'error': str(e)}, 400)
            return
        try:
            raw = self.rfile.read(length) if length else b'{}'
            payload = json.loads(raw.decode('utf-8') or '{}')
        except Exception as e:
            self.send_json({'error': 'JSON 解析失败：%s' % e}, 400); return
        try:
            if p == '/api/import':
                data = handle_import(payload)
                self.send_json(data)
                return
            if p == '/api/skeleton':
                sid = payload.get('sid')
                sk = payload.get('skeleton') or None
                with SESSIONS_LOCK:
                    session = SESSIONS.get(sid)
                if not session:
                    raise ValueError('会话已过期，请重新导入模型')
                data = render_geometry_with_skeleton(session, sk)
                self.send_json(data)
                return
            if p == '/api/export':
                data, warnings = handle_export(payload)
                self.send_bytes(data, 200, 'application/zip',
                                {'Content-Disposition': 'attachment; filename="mhrise_modstudio_export.zip"',
                                 'X-ModStudio-Warnings': json.dumps(warnings, ensure_ascii=True)})
                return
            self.send_error(404)
        except Exception as e:
            self.send_json({'error': str(e)}, 400)


def main():
    port = int(os.environ.get('MODSTUDIO_PORT', '8765'))
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    print('MHRise 模型工坊: http://127.0.0.1:%d/' % port, flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
