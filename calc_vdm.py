"""
calc_vdm.py — component-level visual dynamics methodology (VDI-CAR-HQC decomposition and design guidance)
===========================================================================================================
Extends calc_vdi.py from a "measurement tool" into a "design methodology":

    grouped line-art -> component VDI decomposition -> constraint mapping -> predicted gain -> recommendations

Difference from calc_vdi.py:
  - calc_vdi.py  outputs whole-product VDI / CAR / HQC only (diagnostic)
  - calc_vdm.py  additionally outputs per-component straight-line share, VDI contribution,
                 modifiability, and predicted gain, ranked into redesign recommendations

Prerequisite: the SVG line-art must group paths by component using <g id="component_name">.
Example:
    <g id="leg"> <line .../> <line .../> </g>
    <g id="side_panel"> <path .../> </g>

Usage:
    python calc_vdm.py line_art.svg -c config/dvse_z.json
    python calc_vdm.py line_art.svg -c config/dvse_z.json -v

config file format (JSON):
    {
      "product": "DVSE-Z",
      "groups": {
        "leg":        {"label": "Leg",          "constraint": "semi_flexible", "slant_min": 8,  "slant_max": 15},
        "side_panel": {"label": "Side panel",   "constraint": "free",          "slant_min": 5,  "slant_max": 12},
        "dust_cover": {"label": "Dust cover",   "constraint": "free",          "slant_min": 3,  "slant_max": 8},
        "discharge":  {"label": "Discharge",    "constraint": "rigid"},
        "motor":      {"label": "Motor housing","constraint": "exhausted"}
      }
    }
    constraint values:
      rigid          = functional interface, cannot be modified
      free           = purely aesthetic, modifiable across slant_min~slant_max
      semi_flexible  = modifiable under engineering limits
      exhausted      = already has sufficient slant lines

Dependencies:
    pip install numpy svgpathtools
"""

import sys
import os
import json
import glob
import xml.etree.ElementTree as ET

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
from svgpathtools import parse_path, Line, CubicBezier, QuadraticBezier, Arc, Path
from svgpathtools.parser import parse_transform

# 复用 calc_vdi.py 的底层几何函数（同一目录）
import calc_vdi as _c


# ──────────────────────────────────────────────
# SVG 分组解析
# ──────────────────────────────────────────────

def _shape_to_path(elem):
    """把单个 SVG 形状元素转成 svgpathtools.Path，返回 (Path, transform_str)"""
    tag = elem.tag.split('}')[-1]  # 去掉命名空间前缀
    tf = elem.get('transform', '')

    if tag == 'path':
        d = elem.get('d', '')
        if not d:
            return None
        try:
            p = parse_path(d)
        except Exception:
            return None
        return (p, tf)

    if tag == 'line':
        try:
            x1, y1 = float(elem.get('x1')), float(elem.get('y1'))
            x2, y2 = float(elem.get('x2')), float(elem.get('y2'))
        except (TypeError, ValueError):
            return None
        return (Path(Line(complex(x1, y1), complex(x2, y2))), tf)

    if tag == 'rect':
        try:
            x, y = float(elem.get('x')), float(elem.get('y'))
            w, h = float(elem.get('width')), float(elem.get('height'))
        except (TypeError, ValueError):
            return None
        segs = [Line(complex(x, y), complex(x + w, y)),
                Line(complex(x + w, y), complex(x + w, y + h)),
                Line(complex(x + w, y + h), complex(x, y + h)),
                Line(complex(x, y + h), complex(x, y))]
        return (Path(*segs), tf)

    if tag == 'circle':
        try:
            cx, cy = float(elem.get('cx')), float(elem.get('cy'))
            r = float(elem.get('r'))
        except (TypeError, ValueError):
            return None
        # 两个半圆弧合成圆
        p = Path(Arc(complex(cx - r, cy), complex(cx + r, cy), complex(r, r), 0, False, True),
                 Arc(complex(cx + r, cy), complex(cx - r, cy), complex(r, r), 0, False, True))
        return (p, tf)

    if tag == 'ellipse':
        try:
            cx, cy = float(elem.get('cx')), float(elem.get('cy'))
            rx, ry = float(elem.get('rx')), float(elem.get('ry'))
        except (TypeError, ValueError):
            return None
        p = Path(Arc(complex(cx - rx, cy), complex(cx + rx, cy), complex(rx, ry), 0, False, True),
                 Arc(complex(cx + rx, cy), complex(cx - rx, cy), complex(rx, ry), 0, False, True))
        return (p, tf)

    if tag in ('polyline', 'polygon'):
        pts_str = elem.get('points', '')
        if not pts_str:
            return None
        try:
            nums = [float(v) for v in pts_str.replace(',', ' ').split()]
        except ValueError:
            return None
        if len(nums) < 4:
            return None
        segs = []
        for i in range(0, len(nums) - 2, 2):
            segs.append(Line(complex(nums[i], nums[i + 1]),
                             complex(nums[i + 2], nums[i + 3])))
        if tag == 'polygon':
            segs.append(Line(complex(nums[-2], nums[-1]),
                             complex(nums[0], nums[1])))
        return (Path(*segs), tf)

    return None


def _apply_transform(p, tf_str):
    """对 Path 应用 transform 字符串（rotate/translate/scale/matrix）"""
    if not tf_str:
        return p
    try:
        m = parse_transform(tf_str)
        return p.transform(m)
    except Exception:
        return p


def parse_groups(svg_path):
    """解析 SVG，返回 {group_id: [Path, ...]}
    未放进任何 <g> 的路径归入 '__unlabeled__' 组。
    """
    try:
        tree = ET.parse(svg_path)
        root = tree.getroot()
    except Exception as e:
        print(f"  [Error] failed to parse SVG: {e}")
        return None

    groups = {}
    unlabeled = []

    def walk(elem, current_gid):
        tag = elem.tag.split('}')[-1]
        if tag == 'g':
            gid = elem.get('id') or elem.get('data-name') or current_gid
            # 递归遍历组内元素，组内路径归入该组
            for child in elem:
                walk(child, gid)
        elif tag in ('path', 'line', 'rect', 'circle', 'ellipse', 'polyline', 'polygon'):
            res = _shape_to_path(elem)
            if res is None:
                return
            p, tf = res
            p = _apply_transform(p, tf)
            if current_gid:
                groups.setdefault(current_gid, []).append(p)
            else:
                unlabeled.append(p)
        # 其他元素（如 defs、style、title）忽略

    for child in root:
        walk(child, None)

    if unlabeled:
        groups['__unlabeled__'] = unlabeled
    return groups


# ──────────────────────────────────────────────
# 部件分解 + 约束映射 + 预测
# ──────────────────────────────────────────────

def _component_stats(paths):
    """对一组 Path 做 classify，返回 (直线列表, 曲线列表, 直线总长, 斜线总长)"""
    lines, curves = _c.classify(paths)
    L_total = sum(s['length'] for s in lines)
    L_slant = sum(s['length'] for s in lines if 5 <= s['angle'] <= 85)
    # 可改直线 = 非斜线（水平/垂直），即角度 <5 或 >85
    L_mod = sum(s['length'] for s in lines if not (5 <= s['angle'] <= 85))
    return lines, curves, L_total, L_slant, L_mod


def decompose(svg_path, config):
    """核心：按部件分解 VDI，输出诊断 + 建议"""
    groups = parse_groups(svg_path)
    if groups is None:
        return None

    cfg_groups = config.get('groups', {})
    product = config.get('product', os.path.basename(svg_path))

    # 全产品总量
    total_straight = 0.0
    total_slant = 0.0
    all_lines = []
    all_curves = []
    per_comp = {}

    for gid, paths in groups.items():
        lines, curves, L_tot, L_sl, L_mod = _component_stats(paths)
        all_lines.extend(lines)
        all_curves.extend(curves)
        total_straight += L_tot
        total_slant += L_sl
        per_comp[gid] = {
            'paths': len(paths),
            'L_straight': L_tot,
            'L_slant': L_sl,
            'L_mod': L_mod,       # 可改直线长（非斜线）
            'curves': curves,
        }

    if total_straight <= 0:
        print("  [Error] no straight-line segments detected")
        return None

    VDI_total = total_slant / total_straight
    CAR_total = _c.compute_CAR(all_curves)
    HQC_total = _c.compute_HQC(all_curves)

    return {
        'product': product,
        'VDI': VDI_total,
        'CAR': CAR_total,
        'HQC': HQC_total,
        'total_straight': total_straight,
        'total_slant': total_slant,
        'per_comp': per_comp,
        'cfg': cfg_groups,
    }


def predict_improvements(result):
    """对每个可改部件，预测 VDI 增量"""
    total_straight = result['total_straight']
    per_comp = result['per_comp']
    cfg = result['cfg']

    preds = []
    for gid, comp in per_comp.items():
        gcfg = cfg.get(gid)
        if not gcfg:
            continue
        constraint = gcfg.get('constraint', 'free')
        if constraint in ('rigid', 'exhausted'):
            continue
        slant_min = gcfg.get('slant_min', 5)
        slant_max = gcfg.get('slant_max', 15)
        # 目标角度取可改范围中值
        target_angle = (slant_min + slant_max) / 2
        L_mod = comp['L_mod']
        # 预测 VDI 增量 = 可改直线长 / 全产品直线长（所有可改直线都改为斜线的上限）
        delta = L_mod / total_straight
        label = gcfg.get('label', gid)
        preds.append({
            'gid': gid,
            'label': label,
            'constraint': constraint,
            'target_angle': target_angle,
            'L_mod': L_mod,
            'delta': delta,
        })

    # 按 VDI 增量降序
    preds.sort(key=lambda x: -x['delta'])
    return preds


# ──────────────────────────────────────────────
# 输出
# ──────────────────────────────────────────────

CONSTRAINT_EN = {
    'rigid': 'rigid (fixed)',
    'free': 'free',
    'semi_flexible': 'semi-flex',
    'exhausted': 'exhausted',
}


def print_report(result, preds):
    per_comp = result['per_comp']
    cfg = result['cfg']
    total_straight = result['total_straight']

    print(f"Product: {result['product']}")
    print(f"Whole product  VDI={result['VDI']:.4f}  CAR={result['CAR']:.4f}  HQC={result['HQC']:.4f}")
    print()

    # Component decomposition table
    print("Component decomposition (by SVG <g> groups):")
    print(f"{'Component':12s} {'Label':8s} {'Straight':>9s} {'Slant':>8s} "
          f"{'CompVDI':>8s} {'VDI_contrib':>12s} {'Constraint':>14s}")
    print("-" * 78)
    for gid in sorted(per_comp.keys()):
        comp = per_comp[gid]
        gcfg = cfg.get(gid, {})
        label = gcfg.get('label', gid)
        constraint = gcfg.get('constraint', 'free')
        comp_vdi = comp['L_slant'] / comp['L_straight'] if comp['L_straight'] > 0 else 0.0
        contrib = comp['L_slant'] / total_straight
        ctxt = CONSTRAINT_EN.get(constraint, constraint)
        if constraint in ('free', 'semi_flexible'):
            ctxt += f"({gcfg.get('slant_min', '?')}°-{gcfg.get('slant_max', '?')}°)"
        print(f"{gid:12s} {label:8s} {comp['L_straight']:9.1f} {comp['L_slant']:8.1f} "
              f"{comp_vdi:8.3f} {contrib:12.3f} {ctxt:>14s}")
    print()

    # Predicted improvements + recommendations
    print("Predicted improvements (modifiable components, upper-bound estimate):")
    if not preds:
        print("  (no modifiable components: all rigid or exhausted)")
    else:
        print(f"{'Component':12s} {'Label':8s} {'Angle':>6s} {'Modifiable':>11s} {'VDI_gain':>10s}")
        print("-" * 58)
        for p in preds:
            print(f"{p['gid']:12s} {p['label']:8s} {p['target_angle']:6.1f} "
                  f"{p['L_mod']:11.1f} {p['delta']:+10.3f}")
        print()
        print("Recommended modifications (ranked by VDI gain):")
        cur = result['VDI']
        for i, p in enumerate(preds, 1):
            new_vdi = cur + p['delta']
            print(f"  {i}. {p['label']} re-angle to {p['target_angle']:.0f}° "
                  f"({p['L_mod']:.1f}px modifiable) → VDI +{p['delta']:.3f} → new VDI ≈ {new_vdi:.3f}")
        # Combined upper-bound estimate across all modifiable components
        total_delta = sum(p['delta'] for p in preds)
        print(f"  Combined (all {len(preds)} modifiable components, upper bound): "
              f"VDI +{total_delta:.3f} → new VDI ≈ {cur + total_delta:.3f}")


def load_config(cfg_path):
    if not os.path.exists(cfg_path):
        print(f"  [Error] config file not found: {cfg_path}")
        return None
    try:
        with open(cfg_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"  [Error] failed to parse config: {e}")
        return None


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    argv = sys.argv[1:]
    svg_files = []
    cfg_path = None
    verbose = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ('-v', '--verbose'):
            verbose = True
        elif a in ('-c', '--config'):
            if i + 1 < len(argv):
                cfg_path = argv[i + 1]
                i += 1  # 跳过 config 值
        elif a.startswith('--config='):
            cfg_path = a.split('=', 1)[1]
        elif not a.startswith('-'):
            svg_files.append(a)
        i += 1

    # 展开通配符
    expanded_files = []
    for a in svg_files:
        e = glob.glob(a)
        if e:
            expanded_files.extend(e)
        else:
            expanded_files.append(a)

    config = load_config(cfg_path) if cfg_path else None
    if config is None:
        # Without config, only component decomposition; no constraint mapping or prediction
        config = {'product': '', 'groups': {}}
        print("(no -c config provided; component decomposition only, without constraint mapping or prediction)")
        print()

    for f in expanded_files:
        if not os.path.exists(f):
            print(f"{f}: [file not found]")
            continue
        result = decompose(f, config)
        if result is None:
            continue
        preds = predict_improvements(result)
        print_report(result, preds)
        if verbose:
            print()
        print()
