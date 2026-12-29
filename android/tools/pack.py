"""从零打一个原生 APK：自己生成二进制 AndroidManifest.xml、复用/改写资源表、塞入 dex/资源/图标。

APK 内容：
  AndroidManifest.xml   本脚本生成（AXML）
  classes.dex           d8 产物
  resources.arsc        图标资源表（包名已改成 com.mhrs.pakhelper）
  res/mipmap-*/ic_launcher.png
  assets/{pc,ns}.idx  路径索引
  assets/{pc,ns}.paths.z
"""
from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JAVA = os.environ.get("JAVA") or shutil.which("java") or "/usr/lib/jvm/java-21-openjdk-arm64/bin/java"
KEYTOOL = os.environ.get("KEYTOOL") or shutil.which("keytool") or "/usr/lib/jvm/java-21-openjdk-arm64/bin/keytool"

PKG = "com.mhrs.modstudio"
LABEL = "MHRise模型工坊"
ICON_ID = 0x7f010000

ANDROID_NS = "http://schemas.android.com/apk/res/android"

# android.R.attr 里的资源 id
ATTR = {
    "label": 0x01010001,
    "icon": 0x01010002,
    "name": 0x01010003,
    "exported": 0x01010010,
    "minSdkVersion": 0x0101020c,
    "versionCode": 0x0101021b,
    "versionName": 0x0101021c,
    "targetSdkVersion": 0x01010270,
    "allowBackup": 0x01010280,
    "largeHeap": 0x0101035a,
}

TYPE_REF, TYPE_STRING, TYPE_INT, TYPE_BOOL = 0x01, 0x03, 0x10, 0x12


class Pool:
    def __init__(self):
        self.items = []
        self.index = {}

    def i(self, s):
        if s not in self.index:
            self.index[s] = len(self.items)
            self.items.append(s)
        return self.index[s]

    def encode(self):
        # 用 UTF-16（和系统 aapt 产物一致，最稳）
        data = bytearray()
        offs = []
        for s in self.items:
            offs.append(len(data))
            u = s.encode("utf-16le")
            n = len(u) // 2
            data += struct.pack("<H", n) + u + b"\0\0"
            while len(data) % 4:
                data.append(0)
        header = 28 + 4 * len(self.items)
        pad = (-(header + len(data))) % 4
        total = header + len(data) + pad
        out = bytearray()
        out += struct.pack("<HHI", 0x0001, 28, total)
        out += struct.pack("<IIIII", len(self.items), 0, 0, header, 0)
        out += struct.pack("<%dI" % len(offs), *offs)
        out += data + b"\0" * pad
        return bytes(out)


def build_manifest(attrs_order, elements) -> bytes:
    """attrs_order: 先放进字符串池的属性名（保证前 N 个索引就是资源表顺序）。"""
    pool = Pool()
    for a in attrs_order:
        pool.i(a)
    pool.i(ANDROID_NS)
    pool.i("android")
    resmap = [ATTR.get(a, 0) for a in attrs_order]

    body = bytearray()

    def start(name, attrs, line=1):
        nonlocal body
        payload = bytearray()
        payload += struct.pack("<HHI", 0x0102, 16, 16 + 20 + 20 * len(attrs))
        payload += struct.pack("<II", line, 0xFFFFFFFF)
        payload += struct.pack("<iiHHHHHH", -1, pool.i(name), 20, 20, len(attrs), 0, 0, 0)
        for (ns, key, vtype, value) in attrs:
            raw = value if vtype == TYPE_STRING else -1
            payload += struct.pack("<iii", ns, pool.i(key), raw)
            payload += struct.pack("<HBBI", 8, 0, vtype, value)
        body += payload

    def end(name, line=1):
        nonlocal body
        body += struct.pack("<HHI", 0x0103, 16, 24)
        body += struct.pack("<II", line, 0xFFFFFFFF)
        body += struct.pack("<ii", -1, pool.i(name))

    def attr(name, vtype, value, ns=True):
        return (pool.i(ANDROID_NS) if ns else -1, name, vtype, value)

    def s_attr(name, text, ns=True):
        return attr(name, TYPE_STRING, pool.i(text), ns)

    # <manifest>
    start("manifest", [s_attr("package", PKG, ns=False),
                       attr("versionCode", TYPE_INT, 60),
                       attr("versionName", TYPE_STRING, pool.i("v3.5.0"))])
    # 命名空间节点
    ns_chunk = struct.pack("<HHI", 0x0100, 16, 24) + struct.pack("<II", 1, 0xFFFFFFFF) \
        + struct.pack("<ii", pool.i("android"), pool.i(ANDROID_NS))
    start("uses-sdk", [attr("minSdkVersion", TYPE_INT, 21),
                       attr("targetSdkVersion", TYPE_INT, 27)])
    end("uses-sdk")
    start("uses-permission", [s_attr("name", "android.permission.INTERNET")])
    end("uses-permission")
    start("application", [attr("label", TYPE_STRING, pool.i(LABEL)),
                          attr("icon", TYPE_REF, ICON_ID),
                          attr("allowBackup", TYPE_BOOL, 0),
                          attr("largeHeap", TYPE_BOOL, 0xFFFFFFFF)])
    start("activity", [attr("name", TYPE_STRING, pool.i("com.mhrs.modstudio.MainActivity")),
                       attr("exported", TYPE_BOOL, 0xFFFFFFFF),
                       attr("label", TYPE_STRING, pool.i(LABEL))])
    start("intent-filter", [])
    start("action", [attr("name", TYPE_STRING, pool.i("android.intent.action.MAIN"))])
    end("action")
    start("category", [attr("name", TYPE_STRING,
                            pool.i("android.intent.category.LAUNCHER"))])
    end("category")
    end("intent-filter")
    end("activity")
    end("application")
    end("manifest")

    pool_bytes = pool.encode()
    resmap_chunk = struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(resmap)) \
        + struct.pack("<%dI" % len(resmap), *resmap)
    ns_end = struct.pack("<HHI", 0x0101, 16, 24) + struct.pack("<II", 1, 0xFFFFFFFF) \
        + struct.pack("<ii", pool.i("android"), pool.i(ANDROID_NS))
    total = 8 + len(pool_bytes) + len(resmap_chunk) + len(ns_chunk) + len(body) + len(ns_end)
    head = struct.pack("<HHI", 0x0003, 8, total)
    return head + pool_bytes + resmap_chunk + ns_chunk + body + ns_end


def patch_arsc(data: bytes, pkg: str) -> bytes:
    buf = bytearray(data)
    _, hs, _ = struct.unpack_from("<HHI", buf, 0)
    pos = hs
    while pos < len(buf):
        ct, chs, csz = struct.unpack_from("<HHI", buf, pos)
        if csz <= 0:
            break
        if ct == 0x0200:
            raw = pkg.encode("utf-16le")
            buf[pos + 12:pos + 12 + 256] = raw + b"\0" * (256 - len(raw))
        pos += csz
    return bytes(buf)


def icons(src_jpg):
    from PIL import Image
    sizes = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    im = Image.open(src_jpg).convert("RGB")
    w, h = im.size
    s = min(w, h)
    im = im.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    out = {}
    import io
    for d, px in sizes.items():
        b = io.BytesIO()
        im.resize((px, px), Image.LANCZOS).save(b, format="PNG", optimize=True)
        out["res/mipmap-%s-v4/ic_launcher.png" % d] = b.getvalue()
    return out


def build(out_apk):
    work = tempfile.mkdtemp(prefix="mhrsapp_")
    try:
        # 1) 编译 + dex
        javac = os.environ.get("JAVAC") or shutil.which("javac") or "/usr/lib/jvm/java-21-openjdk-arm64/bin/javac"
        subprocess.run([javac, "-nowarn", "-encoding", "UTF-8", "-d",
                        os.path.join(work, "stub")] +
                       [os.path.join(dp, f) for dp, _, fn in os.walk(os.path.join(HERE, "stub"))
                        for f in fn if f.endswith(".java")], check=True, capture_output=True)
        app = os.path.join(work, "app")
        os.makedirs(app)
        subprocess.run([javac, "-nowarn", "-source", "8", "-target", "8", "-encoding", "UTF-8",
                        "-cp", os.path.join(work, "stub"), "-d", app] +
                       [os.path.join(dp, f)
                        for dp, _, fn in os.walk(os.path.join(HERE, "src"))
                        for f in fn if f.endswith(".java")], check=True, capture_output=True)
        dexdir = os.path.join(work, "dex")
        os.makedirs(dexdir)
        classes = [os.path.join(dp, f) for dp, _, fn in os.walk(app)
                   for f in fn if f.endswith(".class")]
        subprocess.run([JAVA, "-cp", os.path.join(HERE, "tools", "r8.jar"),
                        "com.android.tools.r8.D8", "--release", "--min-api", "21",
                        "--lib", os.path.join(work, "stub"), "--output", dexdir] + classes,
                       check=True, capture_output=True)
        dex = open(os.path.join(dexdir, "classes.dex"), "rb").read()

        # 2) 清单 / 资源表 / 图标 / 资源
        manifest = build_manifest(
            ["versionCode", "versionName", "package", "minSdkVersion", "targetSdkVersion",
             "label", "icon", "allowBackup", "largeHeap", "name", "exported"], None)
        arsc = patch_arsc(open(os.path.join(HERE, "res", "base.arsc"), "rb").read(), PKG)
        ic = icons(os.path.join(HERE, "..", "static", "icon-512.png"))

        with zipfile.ZipFile(out_apk, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            # Android 11+ 强制要求 resources.arsc 不压缩（AndroidManifest.xml 同样），
            # 否则安装时报「安装包与系统不兼容 / 解析失败」
            for name, data in (("AndroidManifest.xml", manifest),
                               ("resources.arsc", arsc),
                               ("classes.dex", dex)):
                info = zipfile.ZipInfo(name, date_time=(2024, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_STORED
                z.writestr(info, data)
            for k, v in ic.items():
                z.writestr(k, v)
            z.writestr("assets/boot.html",
                       open(os.path.join(HERE, "assets", "boot.html"), "rb").read())
            static_dir = os.path.join(HERE, "..", "static")
            for dp, dn, fn in os.walk(static_dir):
                for f in sorted(fn):
                    full = os.path.join(dp, f)
                    rel = os.path.relpath(full, static_dir).replace(os.sep, "/")
                    z.writestr("assets/www/" + rel, open(full, "rb").read())
            zipinfo = zipfile.ZipInfo("assets/pyroot.zip",
                                      date_time=(2024, 1, 1, 0, 0, 0))
            zipinfo.compress_type = zipfile.ZIP_STORED
            z.writestr(zipinfo,
                       open(os.path.join(HERE, "assets", "pyroot.zip"), "rb").read())
        print("打包完成（未签名）：%s %.1f MB" % (out_apk, os.path.getsize(out_apk) / 1048576))
        return True
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/MHRS-Mod-Helper-native.apk"
    build(out)
