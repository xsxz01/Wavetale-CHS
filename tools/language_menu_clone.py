"""Add a real 14th language menu item by cloning a TextPage menu entry.

The game's language page is a static list of 13 ``MenuSelection`` objects in
``level3``; it does not build the list from the CSV header.  This module clones
one existing item (GameObject + RectTransform + CanvasRenderer + MenuSelection
+ TMP_Text label), appends it to the page's ``VerticalLayoutGroup`` and to
``MenuPage.menuItems``, and gives it the Chinese locale slot (16) and a Chinese
label.  The original 13 languages remain untouched.
"""
from __future__ import annotations

import struct
from typing import Dict, Optional

from UnityPy.classes.PPtr import PPtr
from UnityPy.files.ObjectReader import ObjectReader
from UnityPy.streams.EndianBinaryReader import EndianBinaryReader

import unity_common as uc


def _pptr(pid: int, assets_file) -> PPtr:
    return PPtr(m_FileID=0, m_PathID=pid, assetsfile=assets_file)


def _clone_reader(assets_file, src_obj, new_pid: int, data: bytes) -> ObjectReader:
    reader = EndianBinaryReader(data, assets_file.header.endian)
    obj = ObjectReader(
        assets_file,
        reader,
        new_pid,
        src_obj.type_id,
        src_obj.serialized_type,
        src_obj.class_id,
        src_obj.type,
        0,
        len(data),
        0,
        0,
        data=None,
    )
    assets_file.objects[new_pid] = obj
    return obj


def _next_ids(assets_file, count: int) -> list[int]:
    start = max(assets_file.objects.keys()) + 1
    while any((start + i) in assets_file.objects for i in range(count)):
        start += count
    return [start + i for i in range(count)]


def _find_component(assets_file, game_object, class_name: str):
    for pair in game_object.m_Component:
        obj = assets_file.objects.get(pair.component.m_PathID)
        if obj is not None and obj.type.name == class_name:
            return obj
    return None


def add_chinese_menu_item(
    env,
    script_map: Dict[int, str],
    language_slot: int = 16,
    label: str = "简体中文",
) -> Optional[dict]:
    """Clone a TextPage language item and return a small report."""
    menu_tree = uc.make_typetree("Assembly-CSharp.dll", "MenuSelection")
    items = []
    for obj in uc.find_monobehaviours(env, script_map, "MenuSelection"):
        try:
            data = uc.read_monobehaviour_typetree(obj, menu_tree)
        except uc.UnityCommonError:
            continue
        if int(data.get("_itemAction", -1)) != 22:
            continue
        if int(data.get("_parentPage", {}).get("m_PathID", 0)) != 59133:
            continue
        items.append((obj, data))

    if not items:
        return None

    assets_file = items[0][0].assets_file
    byid = assets_file.objects

    # Already contains a Chinese clone?
    for obj, data in items:
        if int(data.get("language", -1)) != language_slot:
            continue
        go = byid.get(int(data.get("m_GameObject", {}).get("m_PathID", 0)))
        if go is not None:
            try:
                if go.read().m_Name == "ZhCn":
                    return {"already": True, "menu_path_id": int(obj.path_id)}
            except Exception:
                pass

    # Prefer Danish as a short 5-byte label template, but any item works.
    template = next((x for x in items if int(x[1].get("language", -1)) == 23), items[-1])
    tmpl_menu, tmpl_data = template
    tmpl_go_id = int(tmpl_data["m_GameObject"]["m_PathID"])
    tmpl_go = byid[tmpl_go_id]
    go_data = tmpl_go.read()

    rt_obj = _find_component(assets_file, go_data, "RectTransform")
    cr_obj = _find_component(assets_file, go_data, "CanvasRenderer")
    label_obj = byid.get(int(tmpl_data["label"]["m_PathID"]))
    if rt_obj is None or cr_obj is None or label_obj is None:
        return None

    parent_id = int(rt_obj.read().m_Father.m_PathID)
    page_comp_id = int(tmpl_data["_parentPage"]["m_PathID"])
    page_obj = byid[page_comp_id]

    new_go_id, new_rt_id, new_cr_id, new_menu_id, new_label_id = _next_ids(assets_file, 5)

    # --- label (TMP_Text): clone raw data, patch m_GameObject and m_text ---
    label_raw = bytearray(label_obj.get_raw_data())
    struct.pack_into("<iq", label_raw, 0, 0, new_go_id)
    text_pos = 0x4C
    old_len = struct.unpack_from("<i", label_raw, text_pos - 4)[0]
    old_text = bytes(label_raw[text_pos : text_pos + old_len]).decode("utf-8", "replace")
    new_text = label.encode("utf-8")
    old_block_end = text_pos + ((old_len + 3) // 4) * 4
    new_raw = bytearray()
    new_raw += label_raw[: text_pos - 4]
    new_raw += struct.pack("<i", len(new_text))
    new_raw += new_text
    new_raw += b"\x00" * ((4 - len(new_text) % 4) % 4)
    new_raw += label_raw[old_block_end:]
    _clone_reader(assets_file, label_obj, new_label_id, bytes(new_raw))

    # --- GameObject ---
    new_go = _clone_reader(assets_file, tmpl_go, new_go_id, tmpl_go.get_raw_data())
    g = new_go.read()
    g.m_Name = "ZhCn"
    for pair, pid in zip(g.m_Component, [new_rt_id, new_cr_id, new_menu_id, new_label_id]):
        pair.component = _pptr(pid, assets_file)
    g.save()

    # --- CanvasRenderer ---
    cr = _clone_reader(assets_file, cr_obj, new_cr_id, cr_obj.get_raw_data())
    c = cr.read()
    c.m_GameObject = _pptr(new_go_id, assets_file)
    c.save()

    # --- RectTransform ---
    rt = _clone_reader(assets_file, rt_obj, new_rt_id, rt_obj.get_raw_data())
    r = rt.read()
    r.m_GameObject = _pptr(new_go_id, assets_file)
    r.m_Father = _pptr(parent_id, assets_file)
    r.m_Children = []
    r.m_AnchoredPosition = type(r.m_AnchoredPosition)(
        850.0, r.m_AnchoredPosition.y - 160.0
    )
    r.save()

    # --- MenuSelection ---
    menu = _clone_reader(assets_file, tmpl_menu, new_menu_id, tmpl_menu.get_raw_data())
    m = uc.read_monobehaviour_typetree(menu, menu_tree)
    m["m_GameObject"] = {"m_FileID": 0, "m_PathID": new_go_id}
    m["language"] = language_slot
    m["label"] = {"m_FileID": 0, "m_PathID": new_label_id}
    m["_parentPage"] = {"m_FileID": 0, "m_PathID": page_comp_id}
    uc.write_monobehaviour_typetree(menu, m, menu_tree)

    # --- parent transform children ---
    parent = byid[parent_id].read()
    parent.m_Children.append(_pptr(new_rt_id, assets_file))
    parent.save()

    # --- MenuPage.menuItems ---
    page_tree = uc.make_typetree("Assembly-CSharp.dll", "MenuPage")
    pdata = uc.read_monobehaviour_typetree(page_obj, page_tree)
    menu_items = list(pdata.get("menuItems") or [])
    menu_items.append({"m_FileID": 0, "m_PathID": new_menu_id})
    pdata["menuItems"] = menu_items
    uc.write_monobehaviour_typetree(page_obj, pdata, page_tree)

    return {
        "already": False,
        "template_menu": int(tmpl_menu.path_id),
        "template_label": old_text,
        "menu_path_id": new_menu_id,
        "gameobject_path_id": new_go_id,
        "recttransform_path_id": new_rt_id,
        "canvasrenderer_path_id": new_cr_id,
        "label_path_id": new_label_id,
        "menu_items": len(menu_items),
    }
