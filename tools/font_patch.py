#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wavetale 简体中文字体补丁

把 Noto Sans SC (OFL) 嵌入 sharedassets0.assets，新增一个 Dynamic TMP_FontAsset
并挂到所有 TMP_FontAsset 的 fallback 链上，使游戏内简体中文不再缺字。

只写以下文件：
  dist/gamefiles/sharedassets0.assets
  dist/font_report.json
（patch_tmp_settings() 仅在主构建显式调用时修改传入的 resources.assets。）

用法：
  python tools/font_patch.py
  python tools/font_patch.py --game "D:\\...\\Wavetale" --out dist/gamefiles
  python tools/font_patch.py --font tools/assets/fonts/NotoSansSC-Regular.otf

依赖：UnityPy==1.25.3；fontTools 可选（只用于读取度量与统计覆盖率）。
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import struct
import sys
import time

try:
    import UnityPy
    from UnityPy.files.ObjectReader import ObjectReader
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode
    from UnityPy.helpers.TypeTreeHelper import read_value, read_typetree, write_typetree
    from UnityPy.streams.EndianBinaryReader import EndianBinaryReader
    from UnityPy.streams.EndianBinaryWriter import EndianBinaryWriter
except ImportError as exc:  # pragma: no cover
    raise SystemExit("需要 UnityPy==1.25.3: pip install UnityPy==1.25.3") from exc

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(HERE)

DEFAULT_GAME = r"D:\Program Files (x86)\Steam\steamapps\common\Wavetale"
DEFAULT_FONT = os.path.join(HERE, "assets", "fonts", "NotoSansSC-Regular.otf")
DEFAULT_OUT = os.path.join(PROJECT_ROOT, "dist", "gamefiles")
REPORT_PATH = os.path.join(PROJECT_ROOT, "dist", "font_report.json")
LICENSE_PATH = os.path.join(HERE, "assets", "fonts", "LICENSE-OFL.txt")

# 新对象 pathID（避开游戏原有 < 200000 的 pathID）
TEX_PID = 8700001
MAT_PID = 8700002
SRC_FONT_PID = 8700003
TMP_FONT_PID = 8700004

FONT_ASSET_NAME = "NotoSansSC-Regular SDF"
SOURCE_FONT_NAME = "NotoSansSC-Regular"
ATLAS_SIZE = 1024
ATLAS_PADDING = 5
# GlyphRenderMode.SDFAA (无 hinting，CJK 更平滑)
ATLAS_RENDER_MODE = 4165
POINT_SIZE = 32

TMP_ASSET_PATHID = 1426  # TMP_FontAsset 的 MonoScript pathID
TEX_TEMPLATE_PID = 577    # LiberationSans SDF - Fallback 的可读 Alpha8 图集
MAT_TEMPLATE_PID = 93     # LiberationSans SDF Material
FONT_TEMPLATE_PID = 3311  # LiberationSans (内嵌 TTF 的 Font 资产)
TMP_TEMPLATE_PID = 8152   # LiberationSans SDF - Fallback (Dynamic)

ALIGN = 0x4000


# ----------------------------------------------------------------------------
# 最小 TypeTree 定义（Unity 2019.4 + TMP 2.1.x，用 dump.cs 字段顺序重建，
# 已在 22 个 TMP_FontAsset 上做过逐字节 round-trip 验证）
# ----------------------------------------------------------------------------
def _n(spec, level, out):
    typ, name, flag, children = spec
    out.append({
        "m_Level": level, "m_Type": typ, "m_Name": name,
        "m_ByteSize": 0, "m_Version": 0, "m_Children": [], "m_MetaFlag": flag,
    })
    for ch in (children or []):
        _n(ch, level + 1, out)


def _build(spec):
    nodes = []
    _n(spec, 0, nodes)
    return TypeTreeNode.from_list(nodes)


def L(typ, name, flag=0):
    return (typ, name, flag, None)


def S(typ, name, children, flag=0):
    return (typ, name, flag, children)


def Str(name):
    return L("string", name, 1)


def PPtr(target, name=""):
    # Unity 2019.4：m_FileID(int32) + m_PathID(int64)
    return S("PPtr<%s>" % target, name, [L("int", "m_FileID"), L("SInt64", "m_PathID")], 1)


def Vec(typ, name):
    if isinstance(typ, tuple):
        item = (typ[0], "data", typ[2], typ[3])
    elif callable(typ):
        try:
            item = typ()
        except TypeError:
            item = typ("data")
        item = (item[0], "data", item[2], item[3])
    else:
        item = L(typ, "data")
    return S("vector", name, [S("Array", "Array", [L("int", "size"), item])])


FACE_INFO = lambda name="m_FaceInfo": S("FaceInfo", name, [
    L("int", "m_FaceIndex"), Str("m_FamilyName"), Str("m_StyleName"),
    L("int", "m_PointSize"), L("float", "m_Scale"),
    L("float", "m_LineHeight"), L("float", "m_AscentLine"),
    L("float", "m_CapLine"), L("float", "m_MeanLine"),
    L("float", "m_Baseline"), L("float", "m_DescentLine"),
    L("float", "m_SuperscriptOffset"), L("float", "m_SuperscriptSize"),
    L("float", "m_SubscriptOffset"), L("float", "m_SubscriptSize"),
    L("float", "m_UnderlineOffset"), L("float", "m_UnderlineThickness"),
    L("float", "m_StrikethroughOffset"), L("float", "m_StrikethroughThickness"),
    L("float", "m_TabWidth"),
])


def GLYPH():
    m = S("GlyphMetrics", "m_Metrics", [
        L("float", "m_Width"), L("float", "m_Height"),
        L("float", "m_HorizontalBearingX"), L("float", "m_HorizontalBearingY"),
        L("float", "m_HorizontalAdvance"),
    ])
    r = S("GlyphRect", "m_GlyphRect", [
        L("int", "m_X"), L("int", "m_Y"), L("int", "m_Width"), L("int", "m_Height"),
    ])
    return S("Glyph", "data", [
        L("UInt32", "m_Index"), m, r, L("float", "m_Scale"), L("int", "m_AtlasIndex"),
    ])


TMP_CHARACTER = lambda: S("TMP_Character", "data", [
    L("int", "m_ElementType"), L("UInt32", "m_Unicode"),
    L("UInt32", "m_GlyphIndex"), L("float", "m_Scale"),
])

GLYPH_RECT = lambda name: S("GlyphRect", name, [
    L("int", "m_X"), L("int", "m_Y"), L("int", "m_Width"), L("int", "m_Height"),
])

FACE_INFO_LEGACY = lambda: S("FaceInfo_Legacy", "m_fontInfo", [
    Str("Name"), L("float", "PointSize"), L("float", "Scale"),
    L("int", "CharacterCount"), L("float", "LineHeight"), L("float", "Baseline"),
    L("float", "Ascender"), L("float", "CapHeight"), L("float", "Descender"),
    L("float", "CenterLine"), L("float", "SuperscriptOffset"),
    L("float", "SubscriptOffset"), L("float", "SubSize"), L("float", "Underline"),
    L("float", "UnderlineThickness"), L("float", "strikethrough"),
    L("float", "strikethroughThickness"), L("float", "TabWidth"),
    L("float", "Padding"), L("float", "AtlasWidth"), L("float", "AtlasHeight"),
])

GLYPH_VALUE_LEGACY = lambda name: S("GlyphValueRecord_Legacy", name, [
    L("float", "xPlacement"), L("float", "yPlacement"),
    L("float", "xAdvance"), L("float", "yAdvance"),
])

KERNING_PAIR = lambda: S("KerningPair", "data", [
    L("UInt32", "m_FirstGlyph"), GLYPH_VALUE_LEGACY("m_FirstGlyphAdjustments"),
    L("UInt32", "m_SecondGlyph"), GLYPH_VALUE_LEGACY("m_SecondGlyphAdjustments"),
    L("float", "xOffset"), L("bool", "m_IgnoreSpacingAdjustments", ALIGN),
])

TMP_VALUE_RECORD = lambda name: S("TMP_GlyphValueRecord", name, [
    L("float", "m_XPlacement"), L("float", "m_YPlacement"),
    L("float", "m_XAdvance"), L("float", "m_YAdvance"),
])

TMP_ADJUSTMENT = lambda name: S("TMP_GlyphAdjustmentRecord", name, [
    L("UInt32", "m_GlyphIndex"), TMP_VALUE_RECORD("m_GlyphValueRecord"),
])

TMP_PAIR = lambda: S("TMP_GlyphPairAdjustmentRecord", "data", [
    TMP_ADJUSTMENT("m_FirstAdjustmentRecord"),
    TMP_ADJUSTMENT("m_SecondAdjustmentRecord"),
    L("int", "m_FeatureLookupFlags"),
])

CREATION_SETTINGS = lambda: S("FontAssetCreationSettings", "m_CreationSettings", [
    Str("sourceFontFileName"), Str("sourceFontFileGUID"),
    L("int", "pointSizeSamplingMode"), L("int", "pointSize"),
    L("int", "padding"), L("int", "packingMode"),
    L("int", "atlasWidth"), L("int", "atlasHeight"),
    L("int", "characterSetSelectionMode"), Str("characterSequence"),
    Str("referencedFontAssetGUID"), Str("referencedTextAssetGUID"),
    L("int", "fontStyle"), L("float", "fontStyleModifier"),
    L("int", "renderMode"), L("bool", "includeFontFeatures", ALIGN),
])

FONT_WEIGHT_PAIR = lambda: S("TMP_FontWeightPair", "data", [
    PPtr("TMP_FontAsset"), PPtr("TMP_FontAsset"),
])


def font_tree():
    return _build(S("MonoBehaviour", "Base", [
        PPtr("GameObject", "m_GameObject"),
        L("UInt8", "m_Enabled", ALIGN),
        PPtr("MonoScript", "m_Script"),
        Str("m_Name"),
        L("int", "hashCode"),
        PPtr("Material", "material"),
        L("int", "materialHashCode"),
        Str("m_Version"),
        Str("m_SourceFontFileGUID"),
        PPtr("Font", "m_SourceFontFile"),
        L("int", "m_AtlasPopulationMode"),
        FACE_INFO(),
        Vec(GLYPH, "m_GlyphTable"),
        Vec(TMP_CHARACTER, "m_CharacterTable"),
        Vec(PPtr("Texture2D", "data"), "m_AtlasTextures"),
        L("int", "m_AtlasTextureIndex"),
        L("bool", "m_IsMultiAtlasTexturesEnabled", ALIGN),
        L("bool", "m_ClearDynamicDataOnBuild", ALIGN),
        Vec(GLYPH_RECT, "m_UsedGlyphRects"),
        Vec(GLYPH_RECT, "m_FreeGlyphRects"),
        FACE_INFO_LEGACY(),
        PPtr("Texture2D", "atlas"),
        L("int", "m_AtlasWidth"),
        L("int", "m_AtlasHeight"),
        L("int", "m_AtlasPadding"),
        L("int", "m_AtlasRenderMode"),
        Vec(lambda: S("TMP_Glyph", "data", [
            L("int", "id"), L("float", "x"), L("float", "y"),
            L("float", "width"), L("float", "height"),
            L("float", "xOffset"), L("float", "yOffset"),
            L("float", "xAdvance"), L("float", "scale"),
        ]), "m_glyphInfoList"),
        S("KerningTable", "m_KerningTable", [Vec(KERNING_PAIR, "kerningPairs")]),
        S("TMP_FontFeatureTable", "m_FontFeatureTable", [
            Vec(TMP_PAIR, "m_GlyphPairAdjustmentRecords"),
        ]),
        Vec(PPtr("TMP_FontAsset", "data"), "fallbackFontAssets"),
        Vec(PPtr("TMP_FontAsset", "data"), "m_FallbackFontAssetTable"),
        CREATION_SETTINGS(),
        Vec(FONT_WEIGHT_PAIR, "m_FontWeightTable"),
        Vec(FONT_WEIGHT_PAIR, "fontWeights"),
        L("float", "normalStyle"),
        L("float", "normalSpacingOffset"),
        L("float", "boldStyle"),
        L("float", "boldSpacing"),
        L("UInt8", "italicStyle", ALIGN),
        L("UInt8", "tabSize", ALIGN),
    ]))


TMP_SETTINGS_PREFIX = lambda: _build(S("MonoBehaviour", "Base", [
    PPtr("GameObject", "m_GameObject"),
    L("UInt8", "m_Enabled", ALIGN),
    PPtr("MonoScript", "m_Script"),
    Str("m_Name"),
    L("bool", "m_enableWordWrapping", ALIGN),
    L("bool", "m_enableKerning", ALIGN),
    L("bool", "m_enableExtraPadding", ALIGN),
    L("bool", "m_enableTintAllSprites", ALIGN),
    L("bool", "m_enableParseEscapeCharacters", ALIGN),
    L("bool", "m_EnableRaycastTarget", ALIGN),
    L("bool", "m_GetFontFeaturesAtRuntime", ALIGN),
    L("int", "m_missingGlyphCharacter"),
    L("bool", "m_warningsDisabled", ALIGN),
    PPtr("TMP_FontAsset", "m_defaultFontAsset"),
    Str("m_defaultFontAssetPath"),
    L("float", "m_defaultFontSize"),
    L("float", "m_defaultAutoSizeMinRatio"),
    L("float", "m_defaultAutoSizeMaxRatio"),
    S("Vector2f", "m_defaultTextMeshProTextContainerSize", [L("float", "x"), L("float", "y")]),
    S("Vector2f", "m_defaultTextMeshProUITextContainerSize", [L("float", "x"), L("float", "y")]),
    L("bool", "m_autoSizeTextContainer", ALIGN),
    L("bool", "m_IsTextObjectScaleStatic", ALIGN),
]))


# ----------------------------------------------------------------------------
# 工具函数
# ----------------------------------------------------------------------------
def read_dict(obj):
    return obj.read_typetree()


def make_reader(template: ObjectReader, new_pid: int, data: bytes = b"") -> ObjectReader:
    return ObjectReader(
        assets_file=template.assets_file, reader=template.reader, path_id=new_pid,
        type_id=template.type_id, serialized_type=template.serialized_type,
        class_id=template.class_id, type=template.type,
        byte_start=0, byte_size=len(data), is_destroyed=None, is_stripped=None, data=data,
    )


def add_object(env, template, new_pid, mutate, nodes=None):
    """克隆 template 的 typetree，mutate 后作为新对象写入 env。"""
    sf = template.assets_file
    d = copy.deepcopy(template.read_typetree())
    mutate(d)
    orr = make_reader(template, new_pid)
    orr.save_typetree(d, nodes=nodes)
    sf.objects[new_pid] = orr
    return orr, d


def font_bytes_metrics(font_path):
    """返回 (bytes, metrics dict)。有 fontTools 时读真实度量。"""
    data = open(font_path, "rb").read()
    magic = data[:4]
    if magic not in (b"OTTO", b"\x00\x01\x00\x00", b"true", b"ttcf"):
        raise ValueError("不是有效的 TTF/OTF 字体: %s" % magic)
    m = {
        "upem": 1000, "ascent": 1069, "descent": -293, "line_gap": 0,
        "cap_height": 714, "x_height": 519,
    }
    try:
        from fontTools.ttLib import TTFont
        f = TTFont(font_path, lazy=True)
        head = f["head"]
        hhea = f["hhea"]
        os2 = f["OS/2"]
        m.update({
            "upem": int(head.unitsPerEm),
            "ascent": int(hhea.ascent),
            "descent": int(hhea.descent),
            "line_gap": int(hhea.lineGap),
            "cap_height": int(getattr(os2, "sCapHeight", 0) or 0),
            "x_height": int(getattr(os2, "sxHeight", 0) or 0),
        })
        f.close()
    except Exception as exc:
        print("[font] fontTools 不可用，使用默认度量: %r" % (exc,))
    return data, m


def build_face_info(metrics, point_size, family, style):
    s = point_size / float(metrics["upem"])
    asc = metrics["ascent"] * s
    desc = metrics["descent"] * s
    gap = metrics["line_gap"] * s
    return {
        "m_FaceIndex": 0,
        "m_FamilyName": family,
        "m_StyleName": style,
        "m_PointSize": point_size,
        "m_Scale": 1.0,
        "m_LineHeight": (metrics["ascent"] - metrics["descent"] + metrics["line_gap"]) * s,
        "m_AscentLine": asc,
        "m_CapLine": (metrics["cap_height"] or metrics["ascent"] * 0.7) * s,
        "m_MeanLine": (metrics["x_height"] or metrics["ascent"] * 0.45) * s,
        "m_Baseline": 0.0,
        "m_DescentLine": desc,
        "m_SuperscriptOffset": asc,
        "m_SuperscriptSize": 0.5,
        "m_SubscriptOffset": desc,
        "m_SubscriptSize": 0.5,
        "m_UnderlineOffset": point_size * -0.15,
        "m_UnderlineThickness": point_size * 0.05,
        "m_StrikethroughOffset": point_size * 0.235,
        "m_StrikethroughThickness": point_size * 0.05,
        "m_TabWidth": point_size * 0.25,
    }


def get_font_asset_dicts(env):
    """按 pathID 读取所有 TMP_FontAsset（script pathID 1426）。"""
    tree = font_tree()
    result = {}
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            head = o.parse_monobehaviour_head()
        except Exception:
            continue
        if not head.m_Script or head.m_Script.m_PathID != TMP_ASSET_PATHID:
            continue
        data = o.get_raw_data()
        r = EndianBinaryReader(data, o.assets_file.header.endian)
        try:
            d = read_typetree(tree, r, True, len(data), True, o.assets_file)
        except Exception:
            continue
        result[o.path_id] = (o, d)
    return result


def coverage_stats(font_charsets, sample_chars):
    if not sample_chars:
        return None
    return sum(1 for c in sample_chars if any(c in cs for cs in font_charsets)) / float(len(sample_chars))


def load_zh_sample(project_root):
    """从 data/zhHans 抽样（若不存在返回空集）。"""
    import csv
    chars = set()
    base = os.path.join(project_root, "data", "zhHans")
    for fn in ("localization.csv", "achievements.csv"):
        p = os.path.join(base, fn)
        if not os.path.exists(p):
            continue
        try:
            with open(p, encoding="utf-8-sig", newline="") as fh:
                for row in csv.DictReader(fh):
                    v = row.get("zhHans") or ""
                    chars.update(ch for ch in v if "\u4e00" <= ch <= "\u9fff")
        except Exception:
            pass
    dd = os.path.join(base, "dialog")
    if os.path.isdir(dd):
        for fn in os.listdir(dd):
            if not fn.endswith(".yarn"):
                continue
            try:
                with open(os.path.join(dd, fn), encoding="utf-8") as fh:
                    for line in fh:
                        if "@" in line:
                            chars.update(ch for ch in line.split("@", 1)[1]
                                         if "\u4e00" <= ch <= "\u9fff")
            except Exception:
                pass
    return chars


def gb2312_level1():
    out = set()
    for hi in range(0xB0, 0xD8):
        for lo in range(0xA1, 0xFF):
            try:
                c = bytes([hi, lo]).decode("gb2312")
            except Exception:
                continue
            if "\u4e00" <= c <= "\u9fff":
                out.add(c)
    return out


# ----------------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------------
def patch_sharedassets(src_path, out_path, font_path, report):
    env = UnityPy.load(src_path)
    sf = env.file
    existing_ids = {o.path_id for o in env.objects}
    # 幂等：如果输入已经是本脚本的产物，先移除旧对象再重建
    for pid in (TEX_PID, MAT_PID, SRC_FONT_PID, TMP_FONT_PID):
        if pid in existing_ids:
            del sf.objects[pid]

    fbytes, metrics = font_bytes_metrics(font_path)
    guid = hashlib.md5(fbytes).hexdigest()
    print("[font] %s  %d bytes  upem=%d asc=%d desc=%d" %
          (os.path.basename(font_path), len(fbytes), metrics["upem"],
           metrics["ascent"], metrics["descent"]))

    tex_t = next(o for o in env.objects if o.path_id == TEX_TEMPLATE_PID)
    src_font_t = next(o for o in env.objects if o.path_id == FONT_TEMPLATE_PID)
    tmp_t = next(o for o in env.objects if o.path_id == TMP_TEMPLATE_PID)

    # 读取所有 TMP_FontAsset（改动前），用于选材质模板 + 统计覆盖率 + 挂 fallback
    fonts = get_font_asset_dicts(env)

    # 材质模板优先复用 NotoSansJP-Regular SDF 的材质：
    # 图集 1024/padding 5/renderMode 4165/_GradientScale 6/ScaleRatio 1.0 都匹配
    mat_template_pid = MAT_TEMPLATE_PID
    if 11621 in fonts:
        cand = fonts[11621][1].get("material", {}).get("m_PathID")
        if cand and any(o.path_id == cand for o in env.objects):
            mat_template_pid = cand
    mat_t = next(o for o in env.objects if o.path_id == mat_template_pid)

    # 1) 图集纹理：1024x1024 Alpha8，可读、内嵌空数据
    def mut_tex(d):
        d["m_Name"] = FONT_ASSET_NAME + " Atlas"
        d["m_Width"] = ATLAS_SIZE
        d["m_Height"] = ATLAS_SIZE
        d["m_CompleteImageSize"] = ATLAS_SIZE * ATLAS_SIZE
        d["image data"] = bytes(ATLAS_SIZE * ATLAS_SIZE)
        d["m_IsReadable"] = True
        d["m_TextureFormat"] = 1  # Alpha8
        d["m_MipCount"] = 1
        d["m_StreamData"] = {"offset": 0, "size": 0, "path": ""}
    add_object(env, tex_t, TEX_PID, mut_tex)

    # 2) 材质：复制 TMP SDF 材质，_MainTex 指向新图集
    def mut_mat(d):
        d["m_Name"] = FONT_ASSET_NAME + " Material"
        sp = d["m_SavedProperties"]
        texenvs = dict(sp["m_TexEnvs"])
        texenvs["_MainTex"]["m_Texture"] = {"m_FileID": 0, "m_PathID": TEX_PID}
        sp["m_TexEnvs"] = list(texenvs.items())
        floats = dict(sp["m_Floats"])
        floats["_TextureWidth"] = float(ATLAS_SIZE)
        floats["_TextureHeight"] = float(ATLAS_SIZE)
        sp["m_Floats"] = list(floats.items())
    add_object(env, mat_t, MAT_PID, mut_mat)

    # 3) Font 资产：内嵌 Noto Sans SC 字体数据
    def mut_font(d):
        d["m_Name"] = SOURCE_FONT_NAME
        d["m_FontData"] = list(fbytes)
        d["m_FontNames"] = ["Noto Sans SC"]
        s = POINT_SIZE / float(metrics["upem"])
        d["m_LineSpacing"] = (metrics["ascent"] - metrics["descent"] + metrics["line_gap"]) * s
        d["m_Ascent"] = metrics["ascent"] * s
        d["m_Descent"] = metrics["descent"] * s
        d["m_Texture"] = {"m_FileID": 0, "m_PathID": 0}
        d["m_CharacterRects"] = []
        d["m_KerningValues"] = []
        d["m_DefaultMaterial"] = {"m_FileID": 0, "m_PathID": 0}
    add_object(env, src_font_t, SRC_FONT_PID, mut_font)

    # 4) 动态 TMP_FontAsset
    tmp_d = copy.deepcopy(tmp_t.read_typetree(nodes=font_tree()))

    def mut_tmp(d):
        d["m_Name"] = FONT_ASSET_NAME
        d["m_Version"] = "1.1.0"
        d["hashCode"] = 0
        d["materialHashCode"] = 0
        d["material"] = {"m_FileID": 0, "m_PathID": MAT_PID}
        d["m_SourceFontFileGUID"] = guid
        d["m_SourceFontFile"] = {"m_FileID": 0, "m_PathID": SRC_FONT_PID}
        d["m_AtlasPopulationMode"] = 1  # Dynamic
        d["m_FaceInfo"] = build_face_info(metrics, POINT_SIZE, "Noto Sans SC", "Regular")
        d["m_GlyphTable"] = []
        d["m_CharacterTable"] = []
        d["m_AtlasTextures"] = [{"m_FileID": 0, "m_PathID": TEX_PID}]
        d["m_AtlasTextureIndex"] = 0
        d["m_IsMultiAtlasTexturesEnabled"] = True
        d["m_ClearDynamicDataOnBuild"] = False
        d["m_UsedGlyphRects"] = []
        d["m_FreeGlyphRects"] = [{"m_X": 0, "m_Y": 0,
                                  "m_Width": ATLAS_SIZE - 1, "m_Height": ATLAS_SIZE - 1}]
        fi = d["m_fontInfo"]
        fi["Name"] = "Noto Sans SC"
        fi["PointSize"] = float(POINT_SIZE)
        fi["CharacterCount"] = 0
        fi["LineHeight"] = d["m_FaceInfo"]["m_LineHeight"]
        fi["Ascender"] = d["m_FaceInfo"]["m_AscentLine"]
        fi["Descender"] = d["m_FaceInfo"]["m_DescentLine"]
        fi["CapHeight"] = d["m_FaceInfo"]["m_CapLine"]
        fi["Padding"] = float(ATLAS_PADDING)
        fi["AtlasWidth"] = float(ATLAS_SIZE)
        fi["AtlasHeight"] = float(ATLAS_SIZE)
        d["atlas"] = {"m_FileID": 0, "m_PathID": TEX_PID}
        d["m_AtlasWidth"] = ATLAS_SIZE
        d["m_AtlasHeight"] = ATLAS_SIZE
        d["m_AtlasPadding"] = ATLAS_PADDING
        d["m_AtlasRenderMode"] = ATLAS_RENDER_MODE
        d["m_glyphInfoList"] = []
        d["m_KerningTable"] = {"kerningPairs": []}
        d["m_FontFeatureTable"] = {"m_GlyphPairAdjustmentRecords": []}
        d["fallbackFontAssets"] = []
        d["m_FallbackFontAssetTable"] = []
        cs = d["m_CreationSettings"]
        cs["sourceFontFileName"] = os.path.basename(font_path)
        cs["sourceFontFileGUID"] = guid
        cs["pointSizeSamplingMode"] = 0
        cs["pointSize"] = POINT_SIZE
        cs["padding"] = ATLAS_PADDING
        cs["packingMode"] = 4
        cs["atlasWidth"] = ATLAS_SIZE
        cs["atlasHeight"] = ATLAS_SIZE
        cs["characterSetSelectionMode"] = 7
        cs["characterSequence"] = ""
        cs["referencedFontAssetGUID"] = ""
        cs["referencedTextAssetGUID"] = ""
        cs["fontStyle"] = 0
        cs["fontStyleModifier"] = 0.0
        cs["renderMode"] = ATLAS_RENDER_MODE
        cs["includeFontFeatures"] = True

    mut_tmp(tmp_d)
    orr = make_reader(tmp_t, TMP_FONT_PID)
    orr.save_typetree(tmp_d, nodes=font_tree())
    sf.objects[TMP_FONT_PID] = orr

    # 5) 统计原始 CJK 字体覆盖率（改动前）
    zh_chars = load_zh_sample(PROJECT_ROOT)
    gb1 = gb2312_level1()
    cjk_pids = [11618, 11619, 11620, 11621]
    sets = []
    for pid in cjk_pids:
        if pid in fonts:
            sets.append({chr(c["m_Unicode"]) for c in fonts[pid][1]["m_CharacterTable"]})
    before_text = coverage_stats(sets, zh_chars)
    before_gb = coverage_stats(sets, gb1)

    # 6) 把新字体挂到所有 TMP_FontAsset 的 fallback 链
    #    插入位置：在第一个 CJK 备用字体之前（保持拉丁表字体优先），否则追加。
    cjk_fallback_pids = {11618, 11619, 11620, 11621}
    patched = []
    for pid, (o, d) in sorted(fonts.items()):
        if pid == TMP_FONT_PID:
            continue
        lst = list(d["m_FallbackFontAssetTable"] or [])
        if any(e.get("m_PathID") == TMP_FONT_PID and e.get("m_FileID") == 0 for e in lst):
            continue
        entry = {"m_FileID": 0, "m_PathID": TMP_FONT_PID}
        insert_at = len(lst)
        for i, e in enumerate(lst):
            if e.get("m_FileID") == 0 and e.get("m_PathID") in cjk_fallback_pids:
                insert_at = i
                break
        lst.insert(insert_at, entry)
        d["m_FallbackFontAssetTable"] = lst
        data_out = o.save_typetree(d, nodes=font_tree())
        patched.append({"path_id": pid, "name": d["m_Name"], "at": insert_at,
                        "fallbacks": [e.get("m_PathID") for e in lst]})

    # 7) 保存（用 SerializedFile.save 取字节再写，避免 out_path==输入目录时自截断）
    os.makedirs(out_path, exist_ok=True)
    out_file = os.path.join(out_path, "sharedassets0.assets")
    blob = sf.save(packer="none")
    import tempfile
    tmp_path = out_file + ".tmp"
    with open(tmp_path, "wb") as fh:
        fh.write(blob)
    os.replace(tmp_path, out_file)
    print("[save] %s (%.1f MB)" % (out_file, os.path.getsize(out_file) / 1024.0 / 1024.0))

    # 新字体 cmap 覆盖率
    cmap_cov = {"zh_text_ratio": None, "gb2312_level1_ratio": None}
    try:
        from fontTools.ttLib import TTFont
        f = TTFont(font_path, lazy=True)
        cm = set(f.getBestCmap())
        f.close()
        if zh_chars:
            cmap_cov["zh_text_ratio"] = sum(1 for c in zh_chars if ord(c) in cm) / float(len(zh_chars))
        cmap_cov["gb2312_level1_ratio"] = sum(1 for c in gb1 if ord(c) in cm) / float(len(gb1))
        cmap_cov["cmap_size"] = len(cm)
    except Exception:
        pass

    report.update({
        "scheme": "A: 内嵌 Noto Sans SC + 新增 Dynamic TMP_FontAsset + 全局 fallback",
        "input": src_path,
        "output": out_file,
        "output_bytes": os.path.getsize(out_file),
        "font_file": font_path,
        "font_bytes": len(fbytes),
        "font_sha256": hashlib.sha256(fbytes).hexdigest(),
        "font_guid": guid,
        "source_font_path_id": SRC_FONT_PID,
        "tmp_font_path_id": TMP_FONT_PID,
        "texture_path_id": TEX_PID,
        "material_path_id": MAT_PID,
        "atlas": {"width": ATLAS_SIZE, "height": ATLAS_SIZE, "format": "Alpha8",
                  "padding": ATLAS_PADDING, "render_mode": ATLAS_RENDER_MODE,
                  "point_size": POINT_SIZE},
        "coverage_before": {
            "cjk_fonts": cjk_pids,
            "zh_text_chars": len(zh_chars),
            "zh_text_ratio": before_text,
            "gb2312_level1_ratio": before_gb,
        },
        "coverage_with_new_font": cmap_cov,
        "fallbacks_patched": patched,
        "fallback_count": len(patched),
    })
    return env, fonts


def patch_tmp_settings(resources_assets_path, tmp_font_path_id=TMP_FONT_PID):
    """把中文字体追加到 resources.assets 的 TMP_Settings.m_fallbackFontAssets。

    由主构建在 build_mod.py 生成 resources.assets 之后调用：
        from tools.font_patch import patch_tmp_settings
        patch_tmp_settings("dist/gamefiles/resources.assets")
    """
    env = UnityPy.load(resources_assets_path)
    tree = TMP_SETTINGS_PREFIX()
    target = None
    for o in env.objects:
        if o.type.name != "MonoBehaviour":
            continue
        try:
            head = o.parse_monobehaviour_head()
        except Exception:
            continue
        if head.m_Name == "TMP Settings":
            target = o
            break
    if target is None:
        raise RuntimeError("resources.assets 中找不到 TMP Settings")

    data = target.get_raw_data()
    endian = target.assets_file.header.endian
    r = EndianBinaryReader(data, endian)
    prefix = read_value(tree, r, _config(target))
    # 这里 r.Position 正好在 m_fallbackFontAssets 的 count 处
    pos = r.Position
    count = struct.unpack("<i" if endian == "<" else ">i", data[pos:pos + 4])[0]
    if count < 0 or count > 64:
        raise RuntimeError("TMP Settings fallback 列表长度异常: %d" % count)
    entries = []
    for i in range(count):
        off = pos + 4 + i * 12
        fid = struct.unpack("<i" if endian == "<" else ">i", data[off:off + 4])[0]
        pid = struct.unpack("<q" if endian == "<" else ">q", data[off + 4:off + 12])[0]
        entries.append((fid, pid))
    if any(pid == tmp_font_path_id for _fid, pid in entries):
        print("[tmp_settings] 已包含字体 %d，跳过" % tmp_font_path_id)
        return {"changed": False, "fallbacks": entries}

    file_id = prefix["m_defaultFontAsset"]["m_FileID"]
    new_entry = struct.pack(("<i" if endian == "<" else ">i"), file_id) + \
        struct.pack(("<q" if endian == "<" else ">q"), tmp_font_path_id)
    list_end = pos + 4 + count * 12
    new_data = data[:pos] + struct.pack(("<i" if endian == "<" else ">i"), count + 1) + \
        b"".join(struct.pack(("<i" if endian == "<" else ">i"), f) +
                 struct.pack(("<q" if endian == "<" else ">q"), p) for f, p in entries) + \
        new_entry + data[list_end:]
    target.set_raw_data(new_data)
    # 注意：不能直接 env.save(out_path=同目录)，那会在读取原始数据前截断输入文件
    blob = env.file.save(packer="none")
    with open(resources_assets_path, "wb") as fh:
        fh.write(blob)
    print("[tmp_settings] %s: fallback += (%d, %d)" % (resources_assets_path, file_id, tmp_font_path_id))
    return {"changed": True, "file_id": file_id, "path_id": tmp_font_path_id,
            "fallbacks": entries + [(file_id, tmp_font_path_id)]}


def _config(assets_file):
    from UnityPy.helpers.TypeTreeHelper import TypeTreeConfig
    return TypeTreeConfig(True, assets_file, False)


def verify_output(out_file, expect_tmp_pid=TMP_FONT_PID):
    env = UnityPy.load(out_file)
    tree = font_tree()
    result = {"ok": False, "problems": []}
    o = env.file.objects.get(expect_tmp_pid)
    if o is None:
        result["problems"].append("找不到新 TMP_FontAsset")
        return result
    d = o.read_typetree(nodes=tree)
    result["tmp_font"] = {
        "name": d["m_Name"], "mode": d["m_AtlasPopulationMode"],
        "source_font": d["m_SourceFontFile"], "fallbacks": d["m_FallbackFontAssetTable"],
        "atlas": d["m_AtlasTextures"],
    }
    if d["m_AtlasPopulationMode"] != 1:
        result["problems"].append("AtlasPopulationMode != Dynamic")
    sf = env.file.objects.get(d["m_SourceFontFile"]["m_PathID"])
    if sf is None:
        result["problems"].append("source Font 资产缺失")
    else:
        fd = sf.read_typetree()
        fdata = bytes(fd["m_FontData"])
        result["source_font"] = {"name": fd["m_Name"], "font_bytes": len(fdata),
                                 "magic": fdata[:4].hex()}
        if fdata[:4] not in (b"OTTO", b"\x00\x01\x00\x00"):
            result["problems"].append("Font m_FontData magic 非法")
    tex = env.file.objects.get(d["m_AtlasTextures"][0]["m_PathID"])
    if tex is None:
        result["problems"].append("atlas 纹理缺失")
    else:
        td = tex.read_typetree()
        result["texture"] = {"name": td["m_Name"], "size": [td["m_Width"], td["m_Height"]],
                             "format": td["m_TextureFormat"], "readable": td["m_IsReadable"],
                             "image_bytes": len(td["image data"])}
        if not td["m_IsReadable"]:
            result["problems"].append("atlas 纹理不可读（动态写入会失败）")
    # 统计 fallback 里包含新字体的 TMP 资产
    fonts = get_font_asset_dicts(env)
    using = [pid for pid, (_o, fd) in fonts.items()
             if any(e.get("m_PathID") == expect_tmp_pid and e.get("m_FileID") == 0
                    for e in (fd["m_FallbackFontAssetTable"] or []))]
    result["fonts_using_new_fallback"] = len(using)
    result["ok"] = not result["problems"]
    return result


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", default=os.environ.get("WAVETALE_GAME", DEFAULT_GAME))
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--font", default=DEFAULT_FONT)
    ap.add_argument("--src", default=None, help="输入 sharedassets0.assets（默认优先 dist 产物）")
    args = ap.parse_args(argv)

    if not os.path.exists(args.font):
        raise SystemExit("缺少字体文件: %s（可用 __ 下载 Noto Sans SC）" % args.font)

    src = args.src
    if src is None:
        candidate = os.path.join(args.out, "sharedassets0.assets")
        src = candidate if os.path.exists(candidate) else \
            os.path.join(args.game, "Wavetale_Data", "sharedassets0.assets")
    if not os.path.exists(src):
        raise SystemExit("找不到输入 sharedassets0.assets: %s" % src)

    # 输入==输出（重复运行）时先复制到临时文件，避免写回时文件仍被 mmap 占用
    out_candidate = os.path.abspath(os.path.join(args.out, "sharedassets0.assets"))
    tmp_src = None
    if os.path.abspath(src) == out_candidate:
        import shutil
        import tempfile
        fd, tmp_src = tempfile.mkstemp(suffix=".assets")
        os.close(fd)
        shutil.copy2(src, tmp_src)
        print("[font] 输入与输出相同，先复制到临时文件: %s" % tmp_src)
        src = tmp_src

    report = {
        "version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "game": args.game,
    }
    try:
        _env, _fonts = patch_sharedassets(src, args.out, args.font, report)
        out_file = os.path.join(args.out, "sharedassets0.assets")
        verify = verify_output(out_file)
    finally:
        if tmp_src and os.path.exists(tmp_src):
            try:
                os.remove(tmp_src)
            except OSError:
                pass

    report["verify"] = verify
    report["fallback_count"] = max(report.get("fallback_count", 0),
                                   verify.get("fonts_using_new_fallback", 0))
    report["fonts_reaching_new_font"] = verify.get("fonts_using_new_fallback", 0)
    report["residual_risks"] = [
        "TMP 动态图集在运行时按需生成中文字形；1024x1024 大约容纳 600+ 字，超出时依赖 TMP 2.1 的 multi-atlas 运行时新建纹理。",
        "日文/韩文文本仍优先使用各自原字体；仅当原字体缺字时才落到 Noto Sans SC。",
        "resources.assets 的 TMP_Settings.m_fallbackFontAssets 默认仍为空，主构建必须调用 patch_tmp_settings() 才能获得全局兜底；sharedassets0 内各字体的 fallback 链已独立生效。",
        "Font 资产内嵌约 8.3MB 字体数据，sharedassets0.assets 体积会增大到约 71MB。",
        "Noto Sans SC 为 OFL 1.1 授权，fonts/LICENSE-OFL.txt 必须随发行包附带。",
    ]
    os.makedirs(os.path.dirname(REPORT_PATH), exist_ok=True)
    with open(REPORT_PATH, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print("[report] %s  ok=%s" % (REPORT_PATH, verify["ok"]))
    if not verify["ok"]:
        print("[report] problems:", verify["problems"])
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
