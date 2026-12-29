"""RE Engine .tex 平台转换：PC（线性）<-> Switch（Tegra 块线性 swizzle）。

tex 头部（v28，PC 与 NS 同一 0x28 布局，MHRise / Sunbreak）：

    0x00 char[4] "TEX\\0"
    0x04 u32 version = 28
    0x08 u16 width
    0x0A u16 height
    0x0C u16 depth
    0x0E u16 counts     高 4 位 = mip 数，bit8..11 = image 数
    0x10 u32 format     DXGI 枚举
    0x14 i32 swizzle    0 = PC 线性，1 = Switch 块线性
    0x18 u32 cubemap    cube 计数 * 4
    0x1C 8 字节未知
    0x24 (NS) sy / flags
    0x28 之后是每 mip 一条 16 字节表项：

         u64 offset
         u32 a       PC: 行 pitch；NS: 实际字节数
         u32 b       数据长度（NS 记名义 swizzle 尺寸，尾部 0 被裁掉）

    转换时数据长度一律用「下一条的 offset 差」推出来，不依赖 a/b 的语义，
    这样不同工具产出的 tex 都能吃。

swizzle 部分移植自 MHR Port Tool 已验证的 PC->NS 实现（Tegra block-linear：
16 字节一个 packet、4 packet 一个 GOB 行、8 行一个 GOB），这里只是补上了逆向。
"""
from __future__ import annotations

import math
import struct

PACKET = 16
GOB_W = 4
GOB_H = 8

# DXGI 枚举 -> 每块字节数（4x4 的 BC 格式）
_BC_BYTES = {}
for _ids, _b in ((8, (70, 71, 72, 79, 80, 81)), (16, (73, 74, 75, 76, 77, 78, 82, 83, 84,
                                                   94, 95, 96, 97, 98, 99))):
    for _i in _b:
        _BC_BYTES[_i] = _ids

_BPP = {}
for _ids, _b in (((27, 28, 29, 30, 31, 32, 87, 88, 89, 90, 91, 92, 93, 23, 24, 25, 26, 33, 34,
                   35, 36, 37, 38, 40, 41, 42, 43, 39, 45, 44, 46, 20, 67, 68, 69), 4),
                 ((48, 49, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 85, 86), 2),
                 ((60, 61, 62, 63, 64, 65), 1),
                 ((9, 10, 11, 12, 13, 14, 15, 16, 17, 18), 8),
                 ((1, 2, 3, 4), 16),
                 ((5, 6, 7, 8), 12)):
    for _i in _ids:
        _BPP[_i] = _b

HEADER_SIZE = 0x28


class TexError(Exception):
    pass


def format_layout(fmt: int):
    """-> (块宽, 块高, 每块字节)。"""
    if fmt in _BC_BYTES:
        return 4, 4, _BC_BYTES[fmt]
    if fmt in _BPP:
        return 1, 1, _BPP[fmt]
    raise TexError("纹理格式 %d 暂不支持（ASTC 等平台专属格式）" % fmt)


def ru_div(x, y):
    return (x + y - 1) // y


def ulog2(x):
    return 0 if x <= 1 else int(math.ceil(math.log2(x)))


_INNER = [[(px // 2) * 256 + (y // 2) * 64 + (px % 2) * 32 + (y % 2) * 16
           for px in range(GOB_W)] for y in range(GOB_H)]


def swizzle_height_log(rows):
    return max(0, min(4, ulog2(rows) - 3))


def swizzle_mip(linear: bytes, wp: int, hp: int, sy: int) -> bytes:
    """线性 packet 行 -> Tegra 块线性。"""
    bh = 1 << sy
    rpb = GOB_H * bh
    hyper_w = ru_div(wp, GOB_W)
    hyper_h = ru_div(hp, rpb)
    blk = 512 * bh
    out = bytearray(hyper_w * hyper_h * blk)
    for y in range(hp):
        base_y = (y // rpb) * hyper_w * blk + ((y // GOB_H) % bh) * 512
        inner = _INNER[y % GOB_H]
        src = y * wp * PACKET
        for x in range(wp):
            o = base_y + (x // GOB_W) * blk + inner[x % GOB_W]
            s = src + x * PACKET
            out[o:o + PACKET] = linear[s:s + PACKET]
    return bytes(out)


def unswizzle_mip(sw: bytes, wp: int, hp: int, sy: int) -> bytes:
    """Tegra 块线性 -> 线性 packet 行（swizzle_mip 的逆）。"""
    bh = 1 << sy
    rpb = GOB_H * bh
    hyper_w = ru_div(wp, GOB_W)
    hyper_h = ru_div(hp, rpb)
    blk = 512 * bh
    need = hyper_w * hyper_h * blk
    if len(sw) < need:
        sw = sw + b"\0" * (need - len(sw))
    out = bytearray(wp * hp * PACKET)
    for y in range(hp):
        base_y = (y // rpb) * hyper_w * blk + ((y // GOB_H) % bh) * 512
        inner = _INNER[y % GOB_H]
        dst = y * wp * PACKET
        for x in range(wp):
            o = base_y + (x // GOB_W) * blk + inner[x % GOB_W]
            d = dst + x * PACKET
            out[d:d + PACKET] = sw[o:o + PACKET]
    return bytes(out)


class Tex:
    __slots__ = ("version", "width", "height", "depth", "mip_count", "image_count",
                 "format", "swizzle", "cubemap", "images", "sy")

    def __repr__(self):
        return "<Tex %dx%d fmt=%d mips=%d imgs=%d sw=%d>" % (
            self.width, self.height, self.format, self.mip_count, self.image_count, self.swizzle)


def parse_tex(buf: bytes) -> Tex:
    if len(buf) < HEADER_SIZE or buf[:4] != b"TEX\0":
        raise TexError("不是 .tex 文件")
    t = Tex()
    (t.version, t.width, t.height, t.depth, counts, t.format,
     t.swizzle, cube) = struct.unpack_from("<IHHHHIiI", buf, 4)
    if t.version != 28:
        raise TexError("tex 版本 %d 不支持（只处理 28）" % t.version)
    t.mip_count = counts >> 12
    t.image_count = (counts >> 8) & 0xF or 1
    t.cubemap = cube // 4
    t.sy = buf[0x20] if len(buf) > 0x20 else 0
    pos = HEADER_SIZE
    total = t.image_count * t.mip_count
    if pos + 16 * total > len(buf):
        raise TexError("mip 表越界")
    heads = [struct.unpack_from("<QII", buf, pos + 16 * i) for i in range(total)]
    # 数据长度用 offset 差推，末尾用文件长度
    offs = sorted(h[0] for h in heads)
    t.images = []
    for i in range(t.image_count):
        mips = []
        for m in range(t.mip_count):
            off, a, b = heads[i * t.mip_count + m]
            nxt = min([o for o in offs if o > off], default=len(buf))
            data = buf[off:nxt]
            w = max(1, t.width >> m)
            h = max(1, t.height >> m)
            bw, bh, bb = format_layout(t.format)
            row = ru_div(w, bw) * bb
            rows = ru_div(h, bh)
            exact = row * rows
            pitch = a if a >= row else row
            mips.append((data, pitch, exact, rows, row))
        t.images.append(mips)
    return t


def _to_packets(data: bytes, pitch: int, exact: int, rows: int, row: int,
                wp: int) -> bytes:
    """把一层的原始数据整成 wp*rows 个 16 字节 packet（线性）。"""
    if len(data) < exact:
        data = data + b"\0" * (exact - len(data))
    if pitch and pitch >= row and pitch != row and pitch * rows <= len(data) + row:
        data = b"".join(data[r * pitch:r * pitch + row] for r in range(rows))
    elif len(data) > exact:
        data = data[:exact]
    if row != wp * PACKET:
        data = b"".join(data[r * row:(r + 1) * row].ljust(wp * PACKET, b"\0")
                        for r in range(rows))
    return data


def tex_to_switch(buf: bytes, max_dim: int = 2048) -> bytes:
    """PC 线性 tex -> Switch 块线性 tex（会按需丢掉过大的 mip，避免 Switch 内存爆掉）。"""
    t = parse_tex(buf)
    if t.swizzle == 1:
        raise TexError("源纹理已经是 swizzle 过的（NS 版），不能再次转换")
    k = 0
    if max_dim and not t.cubemap:
        while max(t.width, t.height) >> k > max_dim and t.mip_count - k > 1:
            k += 1
    if k:
        t.width = max(1, t.width >> k)
        t.height = max(1, t.height >> k)
        t.mip_count -= k
        t.images = [mips[k:] for mips in t.images]
    bw, bh, bb = format_layout(t.format)
    wp0 = ru_div(ru_div(t.width, bw) * bb, PACKET)
    hp0 = ru_div(t.height, bh)
    sy0 = swizzle_height_log(hp0)
    base = HEADER_SIZE + 16 * t.image_count * t.mip_count
    heads, blobs = [], []
    for img in t.images:
        for m, (data, pitch, exact, rows, row) in enumerate(img):
            w, h = max(1, t.width >> m), max(1, t.height >> m)
            wp = ru_div(ru_div(w, bw) * bb, PACKET)
            hp = ru_div(h, bh)
            lin = _to_packets(data, pitch, exact, rows, row, wp)
            sw = swizzle_mip(lin, wp, hp, swizzle_height_log(hp))
            comp = sw.rstrip(b"\0")
            heads.append(struct.pack("<QII", base, len(comp), len(sw)))
            blobs.append(comp)
            base += len(comp)
    counts = (t.mip_count << 12) | t.image_count
    head = struct.pack("<4sIHHHHIiII", b"TEX\0", 28, t.width, t.height, t.depth, counts,
                       t.format, 1, t.cubemap * 4, 0)
    head += struct.pack("<BBHHH", sy0, 0, 0, 7, 1)
    return head + b"".join(heads) + b"".join(blobs)


def tex_to_pc(buf: bytes) -> bytes:
    """Switch 块线性 tex -> PC 线性 tex。"""
    t = parse_tex(buf)
    if t.swizzle != 1:
        raise TexError("源纹理没有 swizzle，已经是 PC 格式")
    bw, bh, bb = format_layout(t.format)
    base = HEADER_SIZE + 16 * t.image_count * t.mip_count
    heads, blobs = [], []
    for img in t.images:
        for m, (data, pitch, exact, rows, row) in enumerate(img):
            w, h = max(1, t.width >> m), max(1, t.height >> m)
            wp = ru_div(ru_div(w, bw) * bb, PACKET)
            hp = ru_div(h, bh)
            lin = unswizzle_mip(data, wp, hp, swizzle_height_log(hp))
            # 去掉 packet 补齐，回到紧凑行
            if row != wp * PACKET:
                lin = b"".join(lin[r * wp * PACKET:r * wp * PACKET + row] for r in range(rows))
            else:
                lin = lin[:row * rows]
            heads.append(struct.pack("<QII", base, row, len(lin)))
            blobs.append(lin)
            base += len(lin)
    counts = (t.mip_count << 12) | t.image_count
    head = struct.pack("<4sIHHHHIiII", b"TEX\0", 28, t.width, t.height, t.depth, counts,
                       t.format, 0, t.cubemap * 4, 0)
    head += b"\0" * 8
    return head + b"".join(heads) + b"".join(blobs)
