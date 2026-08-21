"""
calc_vdi.py — 视觉动力量化计算工具
====================================
读取 Illustrator 导出的 SVG 线稿，自动计算 VDI + CAR + HQC 三项指标。

用法：
    python calc_vdi.py 线稿.svg
    python calc_vdi.py 线稿.svg -v          # 详细输出
    python calc_vdi.py *.svg                # 批量处理所有 svg

依赖：
    pip install numpy svgpathtools

指标说明：
    VDI = Lslant / Ltotal_straight          # 视觉动力强度，[0,1]
    CAR = Σ(CAR_i × Larc_i) / Σ(Larc_i)    # 曲度比，[1,∞)
    HQC                                     # 二次曲率熵，[0,1]（Ujiie 2012）

参考文献：
    Ujiie et al. (2012) Entropy, 14(3), 533-557
    Lu, Hsiao & Wu (2021) Entropy, 23(6), 639
"""

import sys
import os
import glob

# Windows 终端编码修正
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')

import numpy as np
from svgpathtools import svg2paths, Line, CubicBezier, QuadraticBezier, Arc


# ──────────────────────────────────────────────
# 核心计算函数
# ──────────────────────────────────────────────

def _is_approx_straight(seg, tol=0.01):
    """判断一条贝塞尔曲线是否近似直线（控制点偏离弦长 < tol×弦长）"""
    pts = [seg.point(t) for t in [0, 1/3, 2/3, 1]]
    dx = pts[-1].real - pts[0].real
    dy = pts[-1].imag - pts[0].imag
    Lch = np.sqrt(dx**2 + dy**2)
    if Lch < 1:
        return True
    for p in pts[1:3]:
        d = abs((p.imag - pts[0].imag) * dx - (p.real - pts[0].real) * dy) / Lch
        if d / Lch > tol:
            return False
    return True


def classify(paths):
    """遍历 SVG 路径，分类为直线集和曲线集（自动剔除 0px 线段，自动矫正描为曲线的直线）"""
    lines = []   # 每个元素: {"length": float, "angle": float}
    curves = []  # 每个元素: {"length": float, "points": n×2 ndarray}
    for path in paths:
        for seg in path:
            L = seg.length()
            if L < 0.5:  # 剔除 0px 线段
                continue
            if isinstance(seg, Line):
                dx = seg.end.real - seg.start.real
                dy = seg.end.imag - seg.start.imag
                ang = abs(np.degrees(np.arctan2(dy, dx))) % 180
                if ang > 90:
                    ang = 180 - ang
                lines.append({"length": L, "angle": ang})
            elif isinstance(seg, (CubicBezier, QuadraticBezier, Arc)):
                # 检查是否实际上是直线（用户整条描线未区分）
                if _is_approx_straight(seg):
                    st, en = seg.start, seg.end
                    dx = en.real - st.real
                    dy = en.imag - st.imag
                    ang = abs(np.degrees(np.arctan2(dy, dx))) % 180
                    if ang > 90:
                        ang = 180 - ang
                    lines.append({"length": L, "angle": ang})
                else:
                    pts = np.array([[seg.point(t).real, seg.point(t).imag]
                                    for t in np.linspace(0, 1, 150)])
                    curves.append({"length": L, "points": pts})
    return lines, curves


def compute_VDI(lines):
    """视觉动力强度 = 斜线总长 / 全部直线总长"""
    if not lines:
        return 0.0
    total = sum(s["length"] for s in lines)
    slant = sum(s["length"] for s in lines if 5 <= s["angle"] <= 85)
    return slant / total if total > 0 else 0.0


def compute_CAR(curves):
    """曲度比 = 弧长加权平均 CAR = Σ(CAR_i × Larc_i) / Σ(Larc_i)
    对近似闭合曲线（起点≈终点），改用直径替换弦长。
    """
    if not curves:
        return 1.0
    total_w = 0.0
    total_car = 0.0
    for cs in curves:
        Larc = cs["length"]
        pts = cs["points"]
        Lch = np.linalg.norm(pts[-1] - pts[0])
        # 如果起点和终点几乎重合（闭合曲线），改用直径
        if Lch < Larc * 0.05:
            # 直径 = 轮廓上相距最远的两点
            dists = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=-1)
            Lch = np.max(dists)
        CAR_i = Larc / Lch if Lch > 0 else 1.0
        total_w += Larc
        total_car += CAR_i * Larc
    return total_car / total_w if total_w > 0 else 1.0


def _hqc_one(points, V=8):
    """单条曲线的二次曲率熵。Ujiie 2012, Eq.7"""
    if len(points) < 3:
        return 0.0
    # 采样点曲率
    dx = np.gradient(points[:, 0])
    dy = np.gradient(points[:, 1])
    ddx = np.gradient(dx)
    ddy = np.gradient(dy)
    curv = np.abs(dx * ddy - dy * ddx) / (dx**2 + dy**2 + 1e-8)**1.5
    s = np.std(curv)
    if s == 0:
        return 0.0
    # 标准化 → 截断 → 量化至 V 级符号
    c_norm = np.clip(curv / s, -1.5, 1.5)
    bins = np.linspace(-1.5, 1.5, V + 1)
    symbols = np.clip(np.digitize(c_norm, bins) - 1, 0, V - 1)
    # 马尔可夫转移矩阵
    trans = np.zeros((V, V))
    for t in range(len(symbols) - 1):
        trans[symbols[t], symbols[t + 1]] += 1.0
    row_sums = trans.sum(axis=1, keepdims=True)
    row_sums[row_sums == 0] = 1.0
    q_ij = trans / row_sums
    # 符号出现概率
    q_i = np.bincount(symbols, minlength=V).astype(float) / len(symbols)
    # 熵值
    H = 0.0
    for i in range(V):
        if q_i[i] == 0:
            continue
        for j in range(V):
            if q_ij[i, j] > 0:
                H += q_i[i] * q_ij[i, j] * np.log2(q_ij[i, j])
    return max(0.0, min(1.0, -H / np.log2(V)))


def compute_HQC(curves):
    """二次曲率熵 = 弧长加权平均"""
    if not curves:
        return 0.0
    total_w = 0.0
    total_h = 0.0
    for cs in curves:
        h = _hqc_one(cs["points"])
        total_w += cs["length"]
        total_h += h * cs["length"]
    return total_h / total_w if total_w > 0 else 0.0


# ──────────────────────────────────────────────
# 单文件处理
# ──────────────────────────────────────────────

def process_one(svg_path, verbose=False):
    """处理单个 SVG 文件，返回 (VDI, CAR, HQC, lines, curves)"""
    try:
        paths, attributes = svg2paths(svg_path)
    except Exception as e:
        print(f"  [Error] failed to read SVG: {e}")
        return None
    lines, curves = classify(paths)
    vdi = compute_VDI(lines)
    car = compute_CAR(curves)
    hqc = compute_HQC(curves)

    if verbose:
        print(f"  SVG paths        : {len(paths)}")
        print(f"  Line segments    : {len(lines)}")
        print(f"  Curve segments   : {len(curves)}")
        if lines:
            angles = [s["angle"] for s in lines]
            print(f"  Line angle range : {min(angles):.1f}° ~ {max(angles):.1f}°")
            n_slant = sum(1 for a in angles if 5 <= a <= 85)
            print(f"  Slant lines      : {n_slant} (angle in [5°, 85°])")
        if curves:
            lengths = [cs["length"] for cs in curves]
            print(f"  Curve length range: {min(lengths):.1f} ~ {max(lengths):.1f} px")

    return vdi, car, hqc, lines, curves


# ──────────────────────────────────────────────
# 入口
# ──────────────────────────────────────────────

def print_result(filename, vdi, car, hqc):
    """统一输出格式"""
    # 用相对路径显示，便于区分文件夹
    rel = filename.replace("\\", "/")
    name = rel.replace(".svg", "")
    print(f"{name:24s}  VDI={vdi:.4f}  CAR={car:.4f}  HQC={hqc:.4f}")


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    # 解析参数
    args = [a for a in sys.argv[1:] if not a.startswith('-')]
    verbose = '-v' in sys.argv or '--verbose' in sys.argv

    # 展开通配符
    raw_files = []
    for a in args:
        expanded = glob.glob(a)
        if expanded:
            raw_files.extend(expanded)
        else:
            raw_files.append(a)

    # 去重（绝对路径去重，保留第一次出现的路径格式）
    seen = set()
    files = []
    for f in raw_files:
        abspath = os.path.abspath(f).replace('\\', '/')
        if abspath not in seen:
            seen.add(abspath)
            files.append(f)

    # 处理
    print()
    print(f"{'File':24s}  {'VDI':>8s}  {'CAR':>8s}  {'HQC':>8s}")
    print("-" * 56)

    batch_mode = len(files) > 1
    for f in files:
        if not os.path.exists(f):
            print(f"{f:24s}  [file not found]")
            continue
        if verbose:
            print(f"\n[{f}]")
        result = process_one(f, verbose=verbose)
        if result:
            vdi, car, hqc = result[:3]
            print_result(f, vdi, car, hqc)
            if batch_mode and verbose:
                print()

    if batch_mode and not verbose:
        print()
    print()
