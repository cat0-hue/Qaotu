# -*- coding: utf-8 -*-
"""原生扫参：arith1 表达式 + 图元配方（primitive recipe）。

纯标准库，不 import Qiskit Metal / AEDT。导出端用它生成 opt-in 的
``variables`` / ``native_sweep`` 块；渲染端 ``out/build_hfss.py`` 保留一份
自包含副本，两边由 parity 测试逐点对照。

设计要点（图元配方，不按折线点逐点变量化）：

* 一个特征尽量用一个 AEDT 原生图元、一次调用画出来：
  直段 → ``rectangle``（一次 ``CreateRectangle``），90° 弯 → ``arc``
  （环形扇区，一次弧段 polyline），桥 → ``box`` / ``rectangle``，
  复杂静态多边形 → ``polyline``。
* 变量只挂在图元参数上（原点、尺寸、圆心、半径）；参数表达式数量与
  图元数同阶，不随圆弧离散点数增长。
* 表达式只允许 ``arith1`` 文法::

      expr   := term (("+"|"-") term)*
      term   := factor (("*"|"/") factor)*
      factor := number | variable | "(" expr ")" | "-" factor

  离线 AST 的数字按 µm 记；``to_aedt`` 给长度常数补 ``um``，乘除系数
  保持无量纲（例如 ``0.5 * arm_0 - 1000um``）。
* 表达式写在 ``native_sweep.recipes`` 的图元参数里；网表原有的数值字段
  不动，旧渲染端忽略该块时仍按数值锚点建静态模型。

块形状（节选）::

    "native_sweep": {
      "schema": 1,
      "axes": [{"param": "arm_0", "kind": "arm", "unit": 0, ...}],
      "recipes": [
        {"owner": "u0_res", "name": "trace_u0_res", "member": "u0_res",
         "frame": "local", "subtract": false,
         "primitives": [
           {"type": "rectangle", "name": "trace_u0_res_r0",
            "origin": ["arm_0 - 7467.123456", "-20"],
            "size": ["645.936913", "10"], "z": "0",
            "anchor": {"origin": [-7467.123456, -20],
                       "size": [645.936913, 10], "z": 0}},
           {"type": "arc", "name": "trace_u0_res_b1",
            "center": ["arm_0 - 7467.123456", "-40"],
            "inner": "20", "outer": "30",
            "start_deg": "90", "sweep_deg": "-90", "z": "0",
            "anchor": {"center": [-7467.123456, -40], "inner": 20, ...}},
         ]},
      ],
      "fingerprint": "sha256:...",
    }
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re

from .. import spec

SCHEMA = spec.NATIVE_SWEEP_SCHEMA
GRAMMAR = dict(spec.NATIVE_GRAMMAR)
AFFINE_TOL_UM = spec.NATIVE_AFFINE_TOL_UM
#: 多变量联合拟合的残差上限。二维样本里个别桥座会带 1e-5 µm 量级的
#: 浮点/网格噪声；1e-3 µm（1 nm）仍远小于 1.5 µm 倒角，且比单轴 1e-6
#: 更适合联合拟合。锚点本身由中心化求解保证严格落在网表值上。
MULTI_AFFINE_TOL_UM = 1e-3

AXIS_PARAM_RE = re.compile(r"^(arm|res_length)_(\d+)$")
#: 实验性耦合长度轴。变量名刻意用 ``cl_0`` 而不是 ``L_c``：合同禁止
#: official 变量叫 ``L_c``；``cl_0`` 只在显式 ``allow_lc=True`` 时接受。
LC_AXIS_RE = re.compile(r"^cl_(\d+)$")
COUPLING_NAME_RE = re.compile(
    r"(coupling|clength|\bcl\b|l_c(oup)?|coupling_length)", re.I)
#: 实验 L_c 轴允许移动、因此不能逐字节比对的不变量块。
LC_MOVING_INVARIANTS = ("features", "bridge_keepouts", "splice_keepouts")
LC_STATIC_INVARIANTS = tuple(k for k in
                             ("ports", "features", "chips", "bridge_keepouts",
                              "splice_keepouts", "merge_groups",
                              "fillet_classes", "merged_etches")
                             if k not in LC_MOVING_INVARIANTS)


def l_c_policy_error(param: str, axis: dict, allowed: bool) -> str | None:
    """``L_c``/耦合轴的统一门禁；非耦合轴返回 ``None``。

    ``build_block`` / ``validate`` / ``build_hfss.check_native`` 共用同一
    判定：默认拒绝；只有 ``NATIVE_L_C_ALLOWED`` 为真且轴上带
    ``l_c.allowed=true`` 与非空 ``l_c.validated_by`` 时才放行门禁。
    放行门禁不等于 v2.0 支持该轴——轴名/几何支持仍是独立的检查。
    """
    if not COUPLING_NAME_RE.search(param) or AXIS_PARAM_RE.match(param):
        return None
    if not allowed:
        return (f"{param}: L_c axis forbidden by default "
                "(NATIVE_L_C_ALLOWED=False)")
    cond = axis.get("l_c") if isinstance(axis, dict) else None
    if not isinstance(cond, dict) or cond.get("allowed") is not True:
        return f"{param}: L_c conditional axis requires l_c.allowed=true"
    if not str(cond.get("validated_by") or "").strip():
        return (f"{param}: L_c conditional axis requires non-empty "
                "l_c.validated_by")
    return None


def _l_c_allowed(block: dict) -> bool:
    """导出端判定：spec 开关与块内策略声明都必须为真。"""
    policy = block.get("policy") if isinstance(block, dict) else None
    return bool(spec.NATIVE_L_C_ALLOWED
                and isinstance(policy, dict)
                and policy.get("l_c_allowed") is True)

_TOKEN_RE = re.compile(
    r"\s*(?:(\d+(?:\.\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|([-+*/()]))")
_PREC = {"+": 1, "-": 1, "*": 2, "/": 2}

#: 这些不变量块在包络内必须逐字节相同（N12）。
INVARIANTS = (
    "ports", "features", "chips", "bridge_keepouts", "splice_keepouts",
    "merge_groups", "fillet_classes", "merged_etches",
)


class NativeError(ValueError):
    """原生扫参块 / 表达式 / 图元配方不合法。"""


# ---------------------------------------------------------------- 表达式
def _tokenize(expr: str) -> list[str]:
    if not isinstance(expr, str):
        raise NativeError(f"表达式必须是字符串，收到 {type(expr).__name__}")
    if not expr.strip():
        raise NativeError("表达式为空")
    if len(expr) > GRAMMAR["max_len"]:
        raise NativeError(
            f"表达式长度 {len(expr)} 超过 {GRAMMAR['max_len']}")
    toks: list[str] = []
    i, n = 0, len(expr)
    while i < n:
        m = _TOKEN_RE.match(expr, i)
        if not m or m.end() == i:
            raise NativeError(f"表达式含非法字符 {expr[i]!r}")
        toks.append(m.group(1) or m.group(2) or m.group(3))
        if len(toks) > GRAMMAR["max_tokens"]:
            raise NativeError(
                f"表达式 token 数超过 {GRAMMAR['max_tokens']}")
        i = m.end()
    return toks


class _Parser:
    def __init__(self, toks: list[str]):
        self.toks = toks
        self.i = 0

    def _peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _take(self):
        tok = self._peek()
        if tok is None:
            raise NativeError("表达式意外结束")
        self.i += 1
        return tok

    def parse(self):
        node = self._expr(0)
        if self.i != len(self.toks):
            raise NativeError(f"表达式多余 token {self.toks[self.i]!r}")
        return node

    def _depth(self, depth: int):
        if depth > GRAMMAR["max_depth"]:
            raise NativeError(f"表达式嵌套超过 {GRAMMAR['max_depth']} 层")

    def _expr(self, depth: int):
        self._depth(depth)
        node = self._term(depth + 1)
        while self._peek() in ("+", "-"):
            op = self._take()
            node = ("bin", op, node, self._term(depth + 1))
        return node

    def _term(self, depth: int):
        self._depth(depth)
        node = self._factor(depth + 1)
        while self._peek() in ("*", "/"):
            op = self._take()
            node = ("bin", op, node, self._factor(depth + 1))
        return node

    def _factor(self, depth: int):
        self._depth(depth)
        tok = self._take()
        if tok == "(":
            node = self._expr(depth + 1)
            if self._take() != ")":
                raise NativeError("括号不匹配")
            return node
        if tok == "-":
            return ("neg", self._factor(depth + 1))
        if tok == "+":
            return self._factor(depth + 1)
        if tok[0].isdigit():
            return ("num", float(tok))
        if tok[0].isalpha() or tok[0] == "_":
            return ("var", tok)
        raise NativeError(f"表达式非法 token {tok!r}")


def parse(expr: str):
    """解析并校验 ``arith1`` 表达式，返回不可变 AST。"""
    return _Parser(_tokenize(expr)).parse()


def _fmt_num(v: float) -> str:
    v = float(v)
    if not math.isfinite(v):
        raise NativeError("表达式数值不是有限值")
    if abs(v) < 5e-13:
        v = 0.0
    s = f"{v:.12f}".rstrip("0").rstrip(".")
    return s or "0"


def _render(node, parent: int = 0, side: str = "left",
            coeff: bool = False) -> str:
    """渲染 AST。``coeff=True`` 表示该位置是乘除系数，数字不加单位。"""
    tag = node[0]
    if tag == "num":
        return _fmt_num(node[1]) + ("" if coeff else "um")
    if tag == "var":
        return node[1]
    if tag == "neg":
        return "-" + _render(node[1], 3, "right", coeff)
    _, op, left, right = node
    p = _PREC[op]
    if op in ("+", "-"):
        ls = _render(left, p, "left", False)
        rs = _render(right, p, "right", False)
    elif op == "*":
        # 乘号两侧的裸数字都是无量纲系数；括号里的加减会重新按长度渲染。
        ls = _render(left, p, "left", True)
        rs = _render(right, p, "right", True)
    else:  # "/"
        ls = _render(left, p, "left", False)
        rs = _render(right, p, "right", True)
    if p < parent or (side == "right" and p == parent):
        return f"({ls} {op} {rs})"
    return f"{ls} {op} {rs}"


def to_aedt(expr: str) -> str:
    """归一化成 AEDT 可接受的表达式字符串；长度常数补 ``um``。

    ``coeff=False`` 处的数字是长度，例如 ``arm_0 + 1000`` →
    ``arm_0 + 1000um``；乘除位置的数字是系数，例如
    ``0.5 * arm_0 - 1000`` → ``0.5 * arm_0 - 1000um``。
    """
    return _render(parse(expr))


def _eval_node(node, variables: dict) -> float:
    tag = node[0]
    if tag == "num":
        return float(node[1])
    if tag == "var":
        name = node[1]
        if name not in variables:
            raise NativeError(f"表达式引用未声明变量 {name!r}")
        try:
            v = float(variables[name])
        except (TypeError, ValueError) as exc:
            raise NativeError(f"变量 {name!r} 不是数值") from exc
        if not math.isfinite(v):
            raise NativeError(f"变量 {name!r} 不是有限值")
        return v
    if tag == "neg":
        return -_eval_node(node[1], variables)
    _, op, left, right = node
    a = _eval_node(left, variables)
    b = _eval_node(right, variables)
    if op == "+":
        out = a + b
    elif op == "-":
        out = a - b
    elif op == "*":
        out = a * b
    else:
        if b == 0:
            raise NativeError("表达式除以零")
        out = a / b
    if not math.isfinite(out):
        raise NativeError("表达式求值不是有限值")
    return out


def eval(expr, variables: dict) -> float:  # noqa: A001 — 对外 API 名
    """按变量表求值（变量单位 µm）。"""
    if not isinstance(expr, str):
        return float(expr)
    return _eval_node(parse(expr), variables)


def expr_variables(expr: str) -> set[str]:
    """表达式引用的变量名集合。"""
    out: set[str] = set()

    def walk(node):
        if node[0] == "var":
            out.add(node[1])
        elif node[0] == "neg":
            walk(node[1])
        elif node[0] == "bin":
            walk(node[2])
            walk(node[3])

    walk(parse(expr))
    return out


# ---------------------------------------------------------------- 仿射拟合
def affine_fit(samples) -> dict:
    """``[(var, coord), ...]`` → ``{a, b, max_residual_um}``。

    要求 ``y = a + b·var``；残差超过 ``AFFINE_TOL_UM`` 的轴不能原生。
    """
    pts = [(float(x), float(y)) for x, y in samples]
    if len(pts) < 2:
        raise NativeError("仿射拟合至少需要 2 个样本")
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if max(xs) - min(xs) <= 1e-12:
        raise NativeError("仿射拟合的变量样本没有跨度")
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    den = sum((x - mx) ** 2 for x in xs)
    b = sum((x - mx) * (y - my) for x, y in pts) / den
    a = my - b * mx
    resid = max(abs(y - (a + b * x)) for x, y in pts)
    if resid > AFFINE_TOL_UM:
        raise NativeError(
            f"仿射残差 {resid:.3g} µm > {AFFINE_TOL_UM:g} µm")
    return {"a": a, "b": b, "max_residual_um": resid}


def _linear_expr(a: float, b: float, param: str) -> str | None:
    """把 ``a + b·param`` 写成 arith1 字符串；``b≈0`` 时返回 None。"""
    a, b = round(float(a), 12), round(float(b), 12)
    if b == 0:
        return None
    if a == 0:
        if b == 1:
            return param
        if b == -1:
            return f"-{param}"
        return f"{_fmt_num(b)} * {param}"
    if b == 1:
        return f"{_fmt_num(a)} + {param}"
    if b == -1:
        return f"{_fmt_num(a)} - {param}"
    if b < 0:
        return f"{_fmt_num(a)} - {_fmt_num(-b)} * {param}"
    return f"{_fmt_num(a)} + {_fmt_num(b)} * {param}"


def _linear_expr_multi(a: float, coeffs, params) -> str | None:
    """把 ``a + Σ b_k·param_k`` 写成 arith1 字符串。

    系数按 1e-12 取整后为 0 的项直接省略；全部系数为 0 时返回 None
    （与单变量版一致，调用方写常数）。
    """
    a = round(float(a), 12)
    terms = []
    for b, param in zip(coeffs, params):
        b = round(float(b), 12)
        if b != 0:
            terms.append((b, str(param)))
    if not terms:
        return None
    parts: list[str] = []
    if a != 0:
        parts.append(_fmt_num(a))
    for b, param in terms:
        mag = abs(b)
        body = param if mag == 1 else f"{_fmt_num(mag)} * {param}"
        if not parts:
            parts.append(body if b > 0 else f"-{body}")
        else:
            parts.append(("+ " if b > 0 else "- ") + body)
    return " ".join(parts)


def _gauss_solve(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """小规模线性方程组（部分主元高斯消去）。奇异时抛 NativeError。"""
    n = len(rhs)
    a = [list(row) + [float(rhs[i])] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) <= 1e-12:
            raise NativeError("样本无法唯一确定仿射系数（样本退化）")
        a[col], a[pivot] = a[pivot], a[col]
        pv = a[col][col]
        for j in range(col, n + 1):
            a[col][j] /= pv
        for r in range(n):
            if r == col:
                continue
            f = a[r][col]
            if f == 0:
                continue
            for j in range(col, n + 1):
                a[r][j] -= f * a[col][j]
    return [a[i][n] for i in range(n)]


def multi_fit(points, params, anchor_values=None) -> dict:
    """最小二乘拟合 ``y = a + Σ b_k·param_k``。

    ``points`` 是 ``[(values_dict, y), ...]``；``params`` 是变量名列表。
    给 ``anchor_values`` 时按锚点中心化求解，保证 ``cl=锚点、res=锚点``
    处表达式严格等于锚点值（避免残差摊到锚点上，图元锚点校验仍用 1 nm）。

    返回 ``{"a", "coeffs", "max_residual_um"}``；残差超过
    ``MULTI_AFFINE_TOL_UM`` 时抛 :class:`NativeError`。样本必须让每个变量
    都有独立跨度，否则矩阵奇异。
    """
    params = [str(p) for p in params]
    if len(params) < 2:
        raise NativeError("multi_fit 需要至少两个变量")
    rows = []
    ys = []
    for values, y in points:
        try:
            row = [float(values[p]) for p in params]
        except (KeyError, TypeError, ValueError) as exc:
            raise NativeError(f"样本缺变量值 {params}") from exc
        rows.append(row)
        ys.append(float(y))
    if len(rows) < len(params) + 1:
        raise NativeError(
            f"二维仿射至少需要 {len(params) + 1} 个样本，收到 {len(rows)}")
    if anchor_values is not None:
        try:
            xa = [float(anchor_values[p]) for p in params]
        except (KeyError, TypeError, ValueError) as exc:
            raise NativeError(f"缺锚点变量值 {params}") from exc
        dist = [sum((r[i] - xa[i]) ** 2 for i in range(len(params)))
                for r in rows]
        ia = min(range(len(rows)), key=lambda k: dist[k])
        if dist[ia] > 1e-8:
            raise NativeError("二维样本缺锚点（锚点取值必须有一个样本）")
        ya = ys[ia]
        design = [[r[i] - xa[i] for i in range(len(params))] for r in rows]
        target = [y - ya for y in ys]
        m = len(params)
        ata = [[sum(design[k][i] * design[k][j] for k in range(len(rows)))
                for j in range(m)] for i in range(m)]
        aty = [sum(design[k][i] * target[k] for k in range(len(rows)))
               for i in range(m)]
        beta = _gauss_solve(ata, aty)
        a = ya - sum(b * x for b, x in zip(beta, xa))
    else:
        design = [[1.0] + r for r in rows]
        m = len(params) + 1
        ata = [[sum(design[k][i] * design[k][j] for k in range(len(rows)))
                for j in range(m)] for i in range(m)]
        aty = [sum(design[k][i] * ys[k] for k in range(len(rows)))
               for i in range(m)]
        full = _gauss_solve(ata, aty)
        a, beta = full[0], full[1:]
        design = rows
    resid = 0.0
    for row, y in zip(rows, ys):
        pred = a + sum(b * x for b, x in zip(beta, row))
        resid = max(resid, abs(y - pred))
    if resid > MULTI_AFFINE_TOL_UM:
        raise NativeError(
            f"二维仿射残差 {resid:.3g} µm > {MULTI_AFFINE_TOL_UM:g} µm")
    return {"a": a, "coeffs": beta, "max_residual_um": resid}



# ---------------------------------------------------------------- 实验 L_c
def _anchor_frame_recipes(recipes: list[dict], delta_um: float) -> list[dict]:
    """把样本的实例局部配方换到锚点 CS。

    ``L_c`` 下实例 ``pos_x`` 移动 ``−Δcl/2``，耦合窗口右沿不动。渲染端仍
    用锚点实例位置建 ``CS_<inst>``（不依赖 AEDT 的变量坐标系）；因此样本
    局部 x 坐标要减去 ``Δcl/2``，由配方表达式吸收实例平移。只改位置类
    x 参数，矩形宽度、弧半径和所有 y 参数保持样本原值。
    """
    shift = -0.5 * float(delta_um)
    if abs(shift) <= 1e-15:
        return recipes
    out: list[dict] = []
    for rec in recipes:
        rec2 = copy.deepcopy(rec)
        if rec2.get("frame") == "local":
            for prim in rec2.get("primitives") or []:
                typ = prim.get("type")
                if typ == "rectangle":
                    prim["origin"][0] = float(prim["origin"][0]) + shift
                elif typ == "box":
                    prim["origin"][0] = float(prim["origin"][0]) + shift
                elif typ == "arc":
                    prim["center"][0] = float(prim["center"][0]) + shift
                elif typ == "polyline":
                    for point in prim.get("points") or []:
                        point[0] = float(point[0]) + shift
        out.append(rec2)
    return out


def _same_json(a, b) -> bool:
    return _canonical(a) == _canonical(b)


def _lc_feature_errors(anchor_feats: list, sample_feats: list, unit: int,
                       value: float, anchor: float, tol: float = 1e-5) -> list[str]:
    """实验 L_c：只允许目标单元 ``res_shorted_end_ground`` 的 x 随 −Δcl 移动。"""
    errs: list[str] = []
    if len(anchor_feats) != len(sample_feats):
        return [f"features 数量 {len(sample_feats)} != 锚点 {len(anchor_feats)}"]
    want_dx = -(float(value) - float(anchor))
    for i, (a, s) in enumerate(zip(anchor_feats, sample_feats)):
        if not isinstance(a, dict) or not isinstance(s, dict):
            errs.append(f"features[{i}] 不是对象")
            continue
        if (a.get("class"), a.get("owner"), a.get("chip")) != (
                s.get("class"), s.get("owner"), s.get("chip")):
            errs.append(f"features[{i}] 元数据变化")
            continue
        moving = (a.get("class") == "res_shorted_end_ground"
                  and a.get("owner") == f"u{unit}_res")
        if not moving:
            if not _same_json(a, s):
                errs.append(f"features[{i}] {a.get('class')} 不允许移动")
            continue
        try:
            ax, ay = (float(v) for v in a["xy"])
            sx, sy = (float(v) for v in s["xy"])
        except (KeyError, TypeError, ValueError):
            errs.append(f"features[{i}] xy 不是两个数")
            continue
        if abs(ay - sy) > tol:
            errs.append(f"features[{i}] y 变化 {ay:.6f} -> {sy:.6f}")
        if abs((sx - ax) - want_dx) > tol:
            errs.append(f"features[{i}] x 位移 {sx - ax:.6f} != {want_dx:+.6f}")
    return errs


def _lc_keepout_errors(anchor_kos: list, sample_kos: list, unit: int,
                       value: float, anchor: float, tol: float = 1e-5) -> list[str]:
    """实验 L_c：只允许目标单元 coupling 禁区的左沿和扩展区间左沿移动。"""
    errs: list[str] = []
    if len(anchor_kos) != len(sample_kos):
        return [f"禁区数量 {len(sample_kos)} != 锚点 {len(anchor_kos)}"]
    want_dx = -(float(value) - float(anchor))
    for i, (a, s) in enumerate(zip(anchor_kos, sample_kos)):
        if not isinstance(a, dict) or not isinstance(s, dict):
            errs.append(f"keepouts[{i}] 不是对象")
            continue
        moving = (a.get("kind") == "coupling"
                  and int(a.get("unit", -1)) == int(unit))
        if not moving:
            if not _same_json(a, s):
                errs.append(f"keepouts[{i}] {a.get('kind')} 不允许移动")
            continue
        for key, dx in (("x0_um", want_dx), ("x1_um", 0.0)):
            try:
                got = float(s[key]) - float(a[key])
            except (KeyError, TypeError, ValueError):
                errs.append(f"keepouts[{i}].{key} 不是数值")
                continue
            if abs(got - dx) > tol:
                errs.append(f"keepouts[{i}].{key} 位移 {got:.6f} != {dx:+.6f}")
        ar = a.get("x_range_expanded") or [0.0, 0.0]
        sr = s.get("x_range_expanded") or [0.0, 0.0]
        try:
            for j, dx in ((0, want_dx), (1, 0.0)):
                got = float(sr[j]) - float(ar[j])
                if abs(got - dx) > tol:
                    errs.append(
                        f"keepouts[{i}].x_range_expanded[{j}] 位移 "
                        f"{got:.6f} != {dx:+.6f}")
        except (IndexError, TypeError, ValueError):
            errs.append(f"keepouts[{i}].x_range_expanded 不是两个数")
    return errs


def _lc_invariant_errors(anchor_inv: dict, sample_inv: dict, unit: int,
                         value: float, anchor: float) -> list[str]:
    """实验 L_c 的不变量策略：静态块逐字节等，三个移动块只按预期移动。"""
    errs: list[str] = []
    for key in LC_STATIC_INVARIANTS:
        if not _same_json(sample_inv.get(key), anchor_inv.get(key)):
            errs.append(f"不变量 {key} 变化")
    errs.extend(_lc_feature_errors(anchor_inv.get("features") or [],
                                   sample_inv.get("features") or [],
                                   unit, value, anchor))
    for key in ("bridge_keepouts", "splice_keepouts"):
        errs.extend(_lc_keepout_errors(anchor_inv.get(key) or [],
                                       sample_inv.get(key) or [],
                                       unit, value, anchor))
    return errs


# ---------------------------------------------------------------- 图元配方
def _units(p, q) -> tuple[float, float]:
    dx, dy = q[0] - p[0], q[1] - p[1]
    L = math.hypot(dx, dy)
    if L <= 1e-12:
        raise NativeError(f"退化边 {p} → {q}")
    return dx / L, dy / L


def _centerline(inst: dict) -> list[tuple[float, float]]:
    """谐振器中心线折线（实例局部坐标）。与 cpw.resonator_centerline_points 同义。"""
    segs = inst.get("segments") or []
    cpl = next((s for s in segs if s.get("role") == "coupling"), None)
    if cpl is None:
        raise NativeError(f"{inst.get('name')}: 缺耦合段")
    arms = sorted((s for s in segs if s.get("role") == "arm"),
                  key=lambda s: int(s.get("index", 0)))
    pts = [(float(cpl["x0_local_um"]), float(cpl["y_local_um"])),
           (float(cpl["x1_local_um"]), float(cpl["y_local_um"]))]
    for a in arms:
        x0 = float(a["x0_local_um"])
        x1 = float(a["x1_local_um"])
        y = float(a["y_local_um"])
        if abs(pts[-1][0] - x0) > 1e-6:
            raise NativeError(
                f"{inst.get('name')}: {a.get('id')} 起点 x={x0} 与上一段 "
                f"x={pts[-1][0]} 不接")
        if abs(pts[-1][1] - y) > 1e-9:
            pts.append((x0, y))
        pts.append((x1, y))
    return pts


def _fillet(pts, i: int, R: float) -> dict:
    """第 i 个内部顶点的 90° 倒角：圆心、切线点、起始角、扫角。"""
    a, b, c = pts[i - 1], pts[i], pts[i + 1]
    u1, u2 = _units(a, b), _units(b, c)
    dot = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
    th = math.acos(dot)
    if abs(th - 0.5 * math.pi) > 1e-6:
        raise NativeError(f"图元配方只支持 90° 转弯，顶点 {i} 转角 {math.degrees(th):.3f}°")
    t = R * math.tan(0.5 * th)
    t1 = (b[0] - u1[0] * t, b[1] - u1[1] * t)
    t2 = (b[0] + u2[0] * t, b[1] + u2[1] * t)
    cr = u1[0] * u2[1] - u1[1] * u2[0]
    nl = (-u1[1], u1[0]) if cr > 0 else (u1[1], -u1[0])
    ctr = (t1[0] + nl[0] * R, t1[1] + nl[1] * R)
    a0 = math.atan2(t1[1] - ctr[1], t1[0] - ctr[0])
    a1 = math.atan2(t2[1] - ctr[1], t2[0] - ctr[0])
    sweep = a1 - a0
    if cr > 0:
        while sweep <= 0:
            sweep += 2.0 * math.pi
    else:
        while sweep >= 0:
            sweep -= 2.0 * math.pi
    return {"center": ctr, "t1": t1, "t2": t2, "start_deg": math.degrees(a0),
            "sweep_deg": math.degrees(sweep)}


def _straight_rect(p0, p1, half_width: float) -> dict:
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    if abs(dy) <= 1e-9:
        return {"type": "rectangle",
                "origin": [min(p0[0], p1[0]), p0[1] - half_width],
                "size": [abs(dx), 2.0 * half_width], "z": 0.0}
    if abs(dx) <= 1e-9:
        return {"type": "rectangle",
                "origin": [p0[0] - half_width, min(p0[1], p1[1])],
                "size": [2.0 * half_width, abs(dy)], "z": 0.0}
    raise NativeError(f"图元配方只支持正交直段，收到 {p0} → {p1}")


def _sector(ctr, inner: float, outer: float, start_deg: float,
            sweep_deg: float, z: float = 0.0) -> dict:
    return {"type": "arc", "center": [ctr[0], ctr[1]],
            "inner": inner, "outer": outer,
            "start_deg": start_deg, "sweep_deg": sweep_deg, "z": z}


def _resonator_prims(inst: dict, half_width: float, fillet: float,
                     prefix: str) -> list[dict]:
    """中心线 + 倒角 → 直段矩形 + 90° 弯环形扇区。"""
    pts = _centerline(inst)
    n = len(pts)
    prims: list[dict] = []
    for i in range(n - 1):
        p0, p1 = pts[i], pts[i + 1]
        u = _units(p0, p1)
        t0 = fillet if i > 0 else 0.0
        t1 = fillet if i + 1 < n - 1 else 0.0
        s = (p0[0] + u[0] * t0, p0[1] + u[1] * t0)
        e = (p1[0] - u[0] * t1, p1[1] - u[1] * t1)
        if math.hypot(e[0] - s[0], e[1] - s[1]) <= 1e-9:
            # 相邻两个 90° 倒角正好在边中点相接（如 50 µm 臂距、R=25）：
            # 直段长度为 0，由两端的环形扇区直接拼合，不画退化矩形。
            if i > 0 and i + 1 < n - 1:
                continue
            raise NativeError(f"{inst.get('name')}: 端边 {i} 退化为零长度")
        prim = _straight_rect(s, e, half_width)
        prim["name"] = f"{prefix}_r{i}"
        prims.append(prim)
    for i in range(1, n - 1):
        f = _fillet(pts, i, fillet)
        inner = fillet - half_width
        if inner <= 1e-9:
            raise NativeError(f"{inst.get('name')}: 倒角 {fillet} ≤ 半宽 {half_width}")
        prim = _sector(f["center"], inner, fillet + half_width,
                       f["start_deg"], f["sweep_deg"])
        prim["name"] = f"{prefix}_b{i}"
        prims.append(prim)
    return prims


def _quadrant_sector(center, radius: float, r1, r2) -> dict:
    """两条射线 r1→r2 之间、半径 0..radius 的四分之一圆扇区。"""
    start = math.degrees(math.atan2(r1[1], r1[0]))
    cr = r1[0] * r2[1] - r1[1] * r2[0]
    sweep = 90.0 if cr > 0 else -90.0
    return _sector(center, 0.0, radius, start, sweep)


def _cut_caps(inst: dict, half_width: float, gap: float,
              prefix: str) -> list[dict]:
    """缝端头：耦合起点的 1/4 圆 + 开路端的 1 个矩形 + 2 个 1/4 圆。

    与 cpw.resonator_segments(etch=True) 的起止端头一致：起点被总线金属
    下沿裁成四分之一圆，开路端是金属方头外扩 gap 的圆角封口。
    """
    pts = _centerline(inst)
    u0 = _units(pts[0], pts[1])
    n0 = (-u0[1], u0[0])
    start_center = (pts[0][0] + n0[0] * half_width,
                    pts[0][1] + n0[1] * half_width)
    cap0 = _quadrant_sector(start_center, gap, (-u0[0], -u0[1]), n0)
    cap0["name"] = f"{prefix}_c0"
    caps = [cap0]

    ul = _units(pts[-2], pts[-1])
    nl = (-ul[1], ul[0])
    end = pts[-1]
    # 开路端：沿最后一段方向外扩 gap 的中间矩形。
    if abs(ul[1]) <= 1e-9:
        x0 = min(end[0], end[0] + ul[0] * gap)
        mid = {"type": "rectangle",
               "origin": [x0, end[1] - half_width],
               "size": [gap, 2.0 * half_width], "z": 0.0}
    elif abs(ul[0]) <= 1e-9:
        y0 = min(end[1], end[1] + ul[1] * gap)
        mid = {"type": "rectangle",
               "origin": [end[0] - half_width, y0],
               "size": [2.0 * half_width, gap], "z": 0.0}
    else:
        raise NativeError("缝端头只支持正交走线")
    mid["name"] = f"{prefix}_c1"
    caps.append(mid)
    for k, sgn in enumerate((+1.0, -1.0), start=2):
        center = (end[0] + sgn * nl[0] * half_width,
                  end[1] + sgn * nl[1] * half_width)
        r2 = (sgn * nl[0], sgn * nl[1])
        cap = _quadrant_sector(center, gap, ul, r2)
        cap["name"] = f"{prefix}_c{k}"
        caps.append(cap)
    return caps


def _bridge_recipes(netlist: dict, unit: int) -> list[dict]:
    """臂桥：每段固定 n/size，位置 s0/y 变成图元参数表达式。"""
    br = netlist.get("bridges") or {}
    sizes = br.get("sizes") or {}
    chips = netlist.get("chips") or {}
    out: list[dict] = []
    for idx, sd in enumerate(br.get("seeds") or []):
        if not isinstance(sd, dict) or sd.get("unit") != unit:
            continue
        key = str(sd.get("size_key"))
        if key not in sizes:
            raise NativeError(f"桥种子 {idx}: bridges.sizes 缺 {key}")
        size = sizes[key]
        a, b, c, d, s, h = (float(size[k]) for k in ("a", "b", "c", "d", "s", "h"))
        chip = sd.get("chip", "C_chip")
        z = float((chips.get(chip) or {}).get("z_um", 0.0))
        seed = sd.get("seed") or {}
        xc = float(seed["s0_um"])
        yc = float(seed["y_um"])
        pitch = float(sd.get("pitch") or br.get("pitch_um") or 200.0)
        n = int(sd.get("n") or 0)
        if n <= 0:
            continue
        seg = str(sd.get("segment") or sd.get("group") or f"seed{idx}")
        m = re.match(r"res_run(\d+)_u(\d+)$", seg)
        run_edge = (2 * int(m.group(1)) + 2) if m else None
        prims = [
            {"type": "rectangle", "name": "plate",
             "origin": [xc - 0.5 * a, yc - 0.5 * b], "size": [a, b], "z": z + h},
            {"type": "box", "name": "post0", "material": "pec",
             "origin": [xc - 0.5 * d, yc - (0.5 * s + 0.5 * c) - 0.5 * c, z],
             "size": [d, c, h]},
            {"type": "box", "name": "post1", "material": "pec",
             "origin": [xc - 0.5 * d, yc + (0.5 * s + 0.5 * c) - 0.5 * c, z],
             "size": [d, c, h]},
        ]
        out.append({
            "owner": f"u{unit}_res",
            "name": f"AB_{seg}",
            "member": None,
            "chip": chip,
            "subtract": False,
            "frame": "global",
            "segment": seg,
            "run_edge": run_edge,
            "size_key": key,
            "duplicate": {"count": n, "vector": [pitch, 0.0, 0.0]},
            "primitives": prims,
        })
    return out


def recipes_for(netlist: dict, unit: int) -> list[dict]:
    """一个轴单元的原生图元配方（只覆盖随变量动的部分）。

    谐振器金属/缝的直段与 90° 弯、该单元的臂桥；PF、端口、Cbit/Flip/Moat、
    合并负片都是静态，不在这里重复声明。

    水平镜像的单元先把段配方镜像回规范朝向生成线+弧，再对每个图元做
    ``x -> -x``（rectangle/box 原点、arc 起角/扫角、polyline 点）；桥配方
    用的是已镜像的世界种子，不再翻转。
    """
    from .cpw import is_x_mirrored_segments, mirror_local_segments_x
    from .frame_transform import mirror_native_primitive

    inst = _arm_instance(netlist, unit)
    flip = is_x_mirrored_segments(inst.get("segments") or [])
    if flip:
        inst = dict(inst, segments=mirror_local_segments_x(inst.get("segments")))
    name = inst["name"]
    w = float(inst["trace_width_um"])
    g = float(inst["trace_gap_um"])
    fillet = float(inst["fillet_um"])
    chip = inst.get("chip", "C_chip")
    metal_prims = _resonator_prims(inst, 0.5 * w, fillet, f"trace_{name}")
    cut_prims = _resonator_prims(inst, 0.5 * w + g, fillet, f"cut_{name}")
    cut_prims += _cut_caps(inst, 0.5 * w, g, f"cut_{name}")
    if flip:
        metal_prims = [mirror_native_primitive(p) for p in metal_prims]
        cut_prims = [mirror_native_primitive(p) for p in cut_prims]
    metal = {
        "owner": name, "name": f"trace_{name}", "member": name,
        "chip": chip, "subtract": False, "frame": "local",
        "primitives": metal_prims,
    }
    cut = {
        "owner": name, "name": f"cut_{name}", "member": None,
        "chip": chip, "subtract": True, "frame": "local",
        "primitives": cut_prims,
    }
    return [metal, cut] + _bridge_recipes(netlist, unit)


def _prim_paths(prim: dict) -> list[tuple]:
    typ = prim.get("type")
    if typ == "rectangle":
        return [("origin", 0), ("origin", 1), ("size", 0), ("size", 1), ("z",)]
    if typ == "box":
        return [("origin", 0), ("origin", 1), ("origin", 2),
                ("size", 0), ("size", 1), ("size", 2)]
    if typ == "arc":
        return [("center", 0), ("center", 1), ("inner",), ("outer",),
                ("start_deg",), ("sweep_deg",), ("z",)]
    if typ == "polyline":
        out = [("z",)]
        for i in range(len(prim.get("points") or [])):
            out.extend([("points", i, 0), ("points", i, 1)])
        return out
    raise NativeError(f"未知图元类型 {typ!r}")


def _get_path(prim: dict, path: tuple):
    cur = prim
    for key in path:
        cur = cur[key]
    return cur


def _set_path(prim: dict, path: tuple, value):
    cur = prim
    for key in path[:-1]:
        cur = cur[key]
    cur[path[-1]] = value


def _anchor_of(prim: dict) -> dict:
    return prim.get("anchor") or {}


def _prim_anchor(prim: dict, path: tuple):
    cur = _anchor_of(prim)
    for key in path:
        cur = cur[key]
    return cur


def _structure(recipe: dict) -> tuple:
    """配方拓扑：owner/name/frame/subtract/duplicate/图元类型+名字。"""
    return (recipe.get("owner"), recipe.get("name"), recipe.get("frame"),
            bool(recipe.get("subtract")),
            json.dumps(recipe.get("duplicate"), sort_keys=True),
            tuple((p.get("type"), p.get("name")) for p in recipe["primitives"]))


# ---------------------------------------------------------------- 生成
def _sample_pairs(entries) -> list[tuple[float, dict]]:
    out = []
    for item in entries or []:
        if isinstance(item, dict):
            value = item.get("value_um")
            net = item.get("netlist")
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            value, net = item
        else:
            raise NativeError("样本必须是 (value_um, netlist) 或含 value_um/netlist 的对象")
        if not isinstance(net, dict):
            raise NativeError("样本缺网表")
        try:
            value = float(value)
        except (TypeError, ValueError) as exc:
            raise NativeError("样本 value_um 不是数值") from exc
        out.append((value, net))
    return out


def _canonical(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _digest(obj) -> str:
    return "sha256:" + hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()


def _invariants(netlist: dict) -> dict:
    splice = netlist.get("splice") or {}
    return {
        "ports": netlist.get("ports"),
        "features": netlist.get("features"),
        "chips": netlist.get("chips"),
        "bridge_keepouts": (netlist.get("bridges") or {}).get("keepouts"),
        "splice_keepouts": splice.get("keepouts"),
        "merge_groups": splice.get("merge_groups"),
        "fillet_classes": (splice.get("fillet") or {}).get("classes"),
        "merged_etches": netlist.get("merged_etches"),
    }


def fingerprint(block: dict) -> str:
    """``native_sweep`` 块指纹（不含 fingerprint 自身）。"""
    payload = {k: v for k, v in block.items() if k != "fingerprint"}
    return _digest(payload)


def _arm_instance(netlist: dict, unit: int) -> dict:
    wanted = f"u{unit}_res"
    for inst in netlist.get("instances") or []:
        if isinstance(inst, dict) and inst.get("name") == wanted:
            return inst
    raise NativeError(f"网表缺谐振器实例 {wanted}")


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _axis_meta(axis: dict, param: str, kind: str, values: list[float],
               anchor_inst: dict, errors: list[str]) -> dict | None:
    """校验一条轴的包络/锚点并返回 ``{anchor, lo, hi}``。

    ``values`` 是样本里该变量出现过的取值。锚点缺省：``arm`` 取网表臂长，
    ``cl`` / ``res_length`` 必须显式给 ``anchor_um``。
    """
    anchor_value = axis.get("anchor_um")
    if anchor_value is None:
        if kind == "arm":
            anchor_value = anchor_inst.get("arm_length_um")
        else:
            errors.append(f"轴 {param}: {kind} 轴必须给 anchor_um")
            return None
    try:
        anchor_value = float(anchor_value)
    except (TypeError, ValueError):
        errors.append(f"轴 {param}: anchor_um 不是数值")
        return None
    if not values:
        errors.append(f"轴 {param}: 没有样本")
        return None
    try:
        lo = float(axis["lo_um"]) if axis.get("lo_um") is not None else min(values)
        hi = float(axis["hi_um"]) if axis.get("hi_um") is not None else max(values)
    except (TypeError, ValueError):
        errors.append(f"轴 {param}: lo_um/hi_um 不是数值")
        return None
    if not lo < hi:
        errors.append(f"轴 {param}: 需要 lo < hi，收到 [{lo},{hi}]")
        return None
    if not (lo <= anchor_value <= hi):
        errors.append(f"轴 {param}: 锚点 {anchor_value} 不在 [{lo},{hi}]")
        return None
    tol = 1e-6
    if min(values) > lo + tol or max(values) > hi + tol:
        errors.append(f"轴 {param}: 样本未覆盖 [{lo},{hi}]")
        return None
    if not any(abs(v - anchor_value) <= tol for v in values):
        errors.append(f"轴 {param}: 样本未包含锚点 {anchor_value}")
        return None
    if kind == "arm":
        got = anchor_inst.get("arm_length_um")
        if _is_num(got) and abs(float(got) - anchor_value) > 1e-6:
            errors.append(
                f"轴 {param}: 锚点 {anchor_value} 与网表 arm_length_um={got} 不符")
            return None
    elif kind == "cl":
        got = anchor_inst.get("coupling_length_um")
        if _is_num(got) and abs(float(got) - anchor_value) > 1e-6:
            errors.append(
                f"轴 {param}: 锚点 {anchor_value} 与网表 "
                f"coupling_length_um={got} 不符")
            return None
    return {"anchor": anchor_value, "lo": lo, "hi": hi}


def _fit_group(anchor: dict, unit: int, params: list[str],
               sample_items: list[tuple[dict, dict]],
               kinds: dict[str, str],
               anchor_values: dict[str, float]):
    """对一组变量共同拟合配方。

    ``sample_items`` 是 ``[(values_dict, netlist), ...]``；单变量时沿用
    ``affine_fit``（逐字节输出不变），多变量时用 ``multi_fit``。返回
    ``(recipes, used, max_residual_um, errors)``。
    """
    errors: list[str] = []
    try:
        anchor_recipes = recipes_for(anchor, unit)
    except NativeError as exc:
        return [], set(), 0.0, [str(exc)]
    cl_param = next((p for p in params if kinds.get(p) == "cl"), None)
    cl_anchor = (float(anchor_values[cl_param])
                 if cl_param is not None else None)
    sample_recipes: list[tuple[dict, list[dict]]] = []
    for values, net in sample_items:
        try:
            recs = recipes_for(net, unit)
            if cl_param is not None:
                recs = _anchor_frame_recipes(
                    recs, float(values[cl_param]) - cl_anchor)
            sample_recipes.append((values, recs))
        except (NativeError, KeyError, TypeError, ValueError) as exc:
            errors.append(f"样本 {values}: {exc}")
            return [], set(), 0.0, errors

    anchor_shape = [_structure(r) for r in anchor_recipes]
    for values, recs in sample_recipes:
        if [_structure(r) for r in recs] != anchor_shape:
            errors.append(f"样本 {values}: 图元配方拓扑与锚点不同")
            return [], set(), 0.0, errors

    used: set[str] = set()
    max_res = 0.0
    recipes_out: list[dict] = []
    for ai, rec in enumerate(anchor_recipes):
        rec_out = {k: v for k, v in rec.items() if k != "primitives"}
        prims_out: list[dict] = []
        for pi, prim in enumerate(rec["primitives"]):
            prim_out = {k: v for k, v in prim.items() if k not in ("anchor",)}
            anchor_prim = copy.deepcopy(
                {k: v for k, v in prim.items() if k not in ("anchor",)})
            for path in _prim_paths(prim):
                ys = [_get_path(sr[ai]["primitives"][pi], path)
                      for _, sr in sample_recipes]
                if any(not _is_num(y) for y in ys):
                    errors.append(
                        f"图元 {prim.get('name')} {path} 不是数值")
                    return [], set(), 0.0, errors
                try:
                    if len(params) == 1:
                        p = params[0]
                        fit = affine_fit([(v[p], y)
                                          for (v, _), y in
                                          zip(sample_recipes, ys)])
                        expr = _linear_expr(fit["a"], fit["b"], p)
                        varying = abs(fit["b"]) > 1e-12
                    else:
                        fit = multi_fit([(v, y) for (v, _), y in
                                         zip(sample_recipes, ys)], params,
                                        anchor_values=anchor_values)
                        expr = _linear_expr_multi(
                            fit["a"], fit["coeffs"], params)
                        varying = any(abs(float(b)) > 1e-12
                                      for b in fit["coeffs"])
                except (NativeError, KeyError, TypeError, ValueError) as exc:
                    errors.append(
                        f"图元 {prim.get('name')} {path} {exc}")
                    return [], set(), 0.0, errors
                max_res = max(max_res, fit["max_residual_um"])
                if (prim.get("type") == "arc"
                        and path[-1] in ("start_deg", "sweep_deg")
                        and varying):
                    errors.append(
                        f"圆弧角度 {prim.get('name')} {path[-1]} 随轴变化")
                    return [], set(), 0.0, errors
                if expr is None:
                    expr = _fmt_num(float(ys[0]))
                elif len(params) == 1:
                    used.add(params[0])
                else:
                    for p, b in zip(params, fit["coeffs"]):
                        if abs(round(float(b), 12)) > 0:
                            used.add(p)
                _set_path(prim_out, path, expr)
            prim_out["anchor"] = anchor_prim
            prims_out.append(prim_out)
        rec_out["primitives"] = prims_out
        if cl_param is not None and rec_out.get("frame") == "local":
            # 实验 L_c：局部配方按锚点 CS 表达，实例位置变化折进 x 表达式。
            rec_out["frame_origin"] = "anchor"
        recipes_out.append(rec_out)
    return recipes_out, used, max_res, errors


def _multi_sample_items(raw) -> list[tuple[dict, dict]]:
    """规整二维样本：``[(values, netlist), ...]`` 或含 same 键的对象。"""
    out: list[tuple[dict, dict]] = []
    for item in raw or []:
        if isinstance(item, dict):
            values = item.get("values")
            net = item.get("netlist")
        elif isinstance(item, (tuple, list)) and len(item) == 2:
            values, net = item
        else:
            raise NativeError("二维样本必须是 (values, netlist) 或含 values/netlist")
        if not isinstance(values, dict) or not isinstance(net, dict):
            raise NativeError("二维样本缺 values 或 netlist")
        try:
            vals = {str(k): float(v) for k, v in values.items()}
        except (TypeError, ValueError) as exc:
            raise NativeError("二维样本 values 必须是数值") from exc
        out.append((vals, net))
    return out


def build_block(anchor: dict, samples: dict, axes: list[dict],
                bridge_count: int | None = None,
                bridge_edge_um: float | None = None,
                allow_lc: bool = False,
                multi_samples: dict | None = None) -> dict:
    """由锚点网表和包络样本生成 ``variables`` / ``native_sweep`` 图元配方。

    返回::

        {"variables": {...}, "native_sweep": {...}, "fingerprint": "sha256:..."}

    调用方再用 :func:`attach` 把两块写回网表。任何非线性残差、图元拓扑
    变化、不变量漂移或桥座数变化都会抛 :class:`NativeError`。

    ``allow_lc=False``（默认）拒绝 ``cl_i`` 实验轴，块里也不会出现
    ``experimental`` 标记；只有显式实验才传 ``allow_lc=True``。

    ``multi_samples`` 用于同一单元的多变量联合拟合，形如::

        {unit: {"params": ["cl_0", "res_length_0"],
                "samples": [({"cl_0": 190.0, "res_length_0": 4147.9},
                             netlist), ...]}}

    每单元至少 ``变量数 + 1`` 个样本（本实验用四角 + 锚点 + 中心），配方
    参数写成 ``a + b·cl_i + c·res_length_i``。单变量轴仍走
    ``samples[param]`` 路径，输出与旧版逐字节一致。
    """
    if not axes:
        raise NativeError("axes 不能为空")
    if not isinstance(samples, dict):
        raise NativeError("samples 必须是 {param: [(value, netlist), ...]}")

    official: dict = {}
    incidental: dict = {}
    block_axes: list[dict] = []
    recipes: list[dict] = []
    errors: list[str] = []
    seen_recipe_names: set[str] = set()
    anchor_inv = _invariants(anchor)
    edge = (spec.BRIDGE_EDGE_CLEAR_UM if bridge_edge_um is None
            else float(bridge_edge_um))
    unit_seats = 0

    # 先解析所有轴；实验 cl 轴允许任意单元（网表里存在即可）。
    parsed: list[dict] = []
    for axis in axes:
        param = str(axis.get("param") or "")
        policy_err = l_c_policy_error(param, axis, spec.NATIVE_L_C_ALLOWED)
        if policy_err:
            errors.append(policy_err)
            continue
        m = AXIS_PARAM_RE.match(param)
        lc = LC_AXIS_RE.match(param)
        if not m and not lc:
            if COUPLING_NAME_RE.search(param):
                errors.append(f"轴 {param!r} 是 L_c/耦合轴，v1 禁止原生")
            else:
                errors.append(f"轴名 {param!r} 必须形如 arm_i / res_length_i")
            continue
        if lc:
            if not allow_lc:
                errors.append(
                    f"轴 {param!r} 是实验性 L_c 轴，默认禁止（需要 allow_lc=True）")
                continue
            kind, unit_s = "cl", int(lc.group(1))
        else:
            kind, unit_s = m.group(1), int(m.group(2))
        unit = int(axis.get("unit", unit_s))
        if unit != unit_s:
            errors.append(f"轴 {param}: unit={unit} 与名字中的 {unit_s} 不一致")
            continue
        if axis.get("kind") not in (None, kind):
            errors.append(f"轴 {param}: kind={axis.get('kind')!r} 与名字不符")
            continue
        try:
            _arm_instance(anchor, unit)
        except NativeError as exc:
            errors.append(f"轴 {param}: {exc}")
            continue
        parsed.append({"param": param, "kind": kind, "unit": unit,
                       "axis": axis})

    by_unit: dict[int, list[dict]] = {}
    for item in parsed:
        by_unit.setdefault(item["unit"], []).append(item)

    # 二维样本：{unit: {"params": [...], "samples": [(values, netlist), ...]}}
    groups: dict[int, dict] = {}
    for raw_unit, grp in (multi_samples or {}).items():
        unit = int(raw_unit)
        items = by_unit.get(unit) or []
        try:
            params = [str(p) for p in (grp.get("params") or [])]
            sample_items = _multi_sample_items(grp.get("samples"))
        except (AttributeError, NativeError) as exc:
            errors.append(f"u{unit} 二维样本非法: {exc}")
            continue
        have = [it["param"] for it in items]
        if sorted(params) != sorted(have):
            errors.append(f"u{unit} 二维样本参数 {params} 与轴 {have} 不一致")
            continue
        groups[unit] = {"params": params, "samples": sample_items}
    for unit in groups:
        if unit not in by_unit:
            errors.append(f"u{unit} 有二维样本但没有对应轴")

    for unit, items in by_unit.items():
        anchor_inst = _arm_instance(anchor, unit)
        if unit in groups:
            grp = groups[unit]
            params = grp["params"]
            kinds = {it["param"]: it["kind"] for it in items}
            try:
                values_by_param = {
                    p: [v[p] for v, _ in grp["samples"]] for p in params}
            except KeyError as exc:
                errors.append(f"u{unit} 样本缺变量 {exc}")
                continue
            metas = {}
            for item in items:
                meta = _axis_meta(item["axis"], item["param"], item["kind"],
                                  values_by_param.get(item["param"]) or [],
                                  anchor_inst, errors)
                if meta is None:
                    break
                metas[item["param"]] = meta
            if len(metas) != len(items):
                continue
            anchor_values = {p: m["anchor"] for p, m in metas.items()}
            recs, used, max_res, ferrs = _fit_group(
                anchor, unit, params, grp["samples"], kinds, anchor_values)
            if ferrs:
                errors.extend(f"u{unit}: {e}" for e in ferrs)
                continue
            for p in params:
                if p not in used:
                    errors.append(f"轴 {p}: 死变量（没有任何图元参数随它变化）")
            if any(p not in used for p in params):
                continue
            for rec in recs:
                if rec.get("name") in seen_recipe_names:
                    errors.append(f"轴 {params[0]}: 配方名重复 {rec['name']}")
                seen_recipe_names.add(rec.get("name"))
            recipes.extend(recs)
            for rec in recs:
                dup = rec.get("duplicate") or {}
                if rec.get("frame") == "global":
                    unit_seats += int(dup.get("count") or 0)
            for item in items:
                p = item["param"]
                meta = metas[p]
                official[p] = {"value_um": round(meta["anchor"], 6),
                               "unit": "um"}
                values = sorted(set(values_by_param[p]))
                block_axes.append({
                    "param": p,
                    "kind": item["kind"],
                    "unit": unit,
                    "lo_um": round(meta["lo"], 6),
                    "hi_um": round(meta["hi"], 6),
                    "anchor_um": round(meta["anchor"], 6),
                    "samples": [round(v, 6) for v in values],
                    "affine_ok": True,
                    "affine_tol_um": MULTI_AFFINE_TOL_UM,
                    "max_residual_um": round(max_res, 9),
                })
            # 不变量：只放开目标单元的短接端/耦合禁区；其余逐字节相同。
            cl_param = next((p for p in params if kinds[p] == "cl"), None)
            inv_param = cl_param or params[0]
            for values, net in grp["samples"]:
                lc_errs = _lc_invariant_errors(
                    anchor_inv, _invariants(net), unit,
                    float(values[inv_param]),
                    anchor_values[inv_param])
                if lc_errs:
                    errors.extend(f"u{unit} 样本 {values}: {e}"
                                  for e in lc_errs)
                    break
            continue

        # ---------------- 单轴路径（与 v1 输出逐字节一致）
        for item in items:
            param, kind = item["param"], item["kind"]
            axis = item["axis"]
            try:
                pairs = _sample_pairs(samples.get(param))
            except NativeError as exc:
                errors.append(f"轴 {param}: {exc}")
                continue
            if len(pairs) < 3:
                errors.append(f"轴 {param}: 至少需要 3 个样本")
                continue
            values = [v for v, _ in pairs]
            meta = _axis_meta(axis, param, kind, values, anchor_inst, errors)
            if meta is None:
                continue
            anchor_value = meta["anchor"]
            sample_items = [({param: v}, net) for v, net in pairs]
            recs, used, max_res, ferrs = _fit_group(
                anchor, unit, [param], sample_items,
                {param: kind}, {param: anchor_value})
            if ferrs:
                errors.extend(f"轴 {param}: {e}" for e in ferrs)
                continue
            if param not in used:
                errors.append(f"轴 {param}: 死变量（没有任何图元参数随它变化）")
                continue
            for rec in recs:
                if rec.get("name") in seen_recipe_names:
                    errors.append(f"轴 {param}: 配方名重复 {rec['name']}")
                seen_recipe_names.add(rec.get("name"))
            recipes.extend(recs)
            for rec in recs:
                dup = rec.get("duplicate") or {}
                if rec.get("frame") == "global":
                    unit_seats += int(dup.get("count") or 0)

            # 不变量：默认逐字节相同（N12）；实验 L_c 只放开目标单元的三个
            # 移动块，并由 _lc_invariant_errors 逐项核对位移。
            for value, net in pairs:
                inv = _invariants(net)
                if kind == "cl":
                    lc_errs = _lc_invariant_errors(
                        anchor_inv, inv, unit, float(value), anchor_value)
                    if lc_errs:
                        errors.extend(f"轴 {param} 样本 {value}: {e}"
                                      for e in lc_errs)
                        break
                elif _canonical(inv) != _canonical(anchor_inv):
                    diff = [k for k in INVARIANTS
                            if _canonical(inv.get(k))
                            != _canonical(anchor_inv.get(k))]
                    errors.append(f"轴 {param} 样本 {value}: 不变量变化 {diff}")
                    break

            official[param] = {"value_um": round(anchor_value, 6),
                               "unit": "um"}
            block_axes.append({
                "param": param,
                "kind": kind,
                "unit": unit,
                "lo_um": round(meta["lo"], 6),
                "hi_um": round(meta["hi"], 6),
                "anchor_um": round(anchor_value, 6),
                "samples": [round(v, 6) for v in sorted(set(values))],
                "affine_ok": True,
                "affine_tol_um": AFFINE_TOL_UM,
                "max_residual_um": round(max_res, 9),
            })

    if errors:
        raise NativeError("；".join(errors[:8]))

    total_seats = sum(int(sd.get("n") or 0)
                      for sd in (anchor.get("bridges") or {}).get("seeds") or []
                      if isinstance(sd, dict))
    if bridge_count is not None and int(bridge_count) != total_seats:
        raise NativeError(
            f"bridge_count={bridge_count} 与锚点桥座总数 {total_seats} 不符")

    variables = {"official": official, "incidental": incidental}
    param_count, expr_count = _count_expressions(recipes)
    lc_units = sorted({a["unit"] for a in block_axes if a.get("kind") == "cl"})
    block = {
        "schema": SCHEMA,
        "grammar": GRAMMAR,
        "units": {"length": "um"},
        "axes": block_axes,
        "variables_digest": _digest(variables),
        "param_count": param_count,
        "expr_count": expr_count,
        "recipes": recipes,
        "seats": {"unit": unit_seats, "total": total_seats},
        "bridge_edge_um": round(edge, 6),
        "audit": {k: _digest(anchor_inv.get(k)) for k in INVARIANTS},
        "policy": {"l_c_allowed": bool(spec.NATIVE_L_C_ALLOWED)},
        "outside": "reexport",
    }
    if lc_units:
        # 实验标记：渲染端/校验端默认看到它就拒绝，只有显式实验开关放行。
        block["experimental"] = "lc"
        block["lc_units"] = lc_units
        block["moving_invariants"] = list(LC_MOVING_INVARIANTS)
        block["static_invariants"] = list(LC_STATIC_INVARIANTS)
        block["frame_origin"] = "anchor"
    block["fingerprint"] = fingerprint(block)
    return {"variables": variables, "native_sweep": block,
            "fingerprint": block["fingerprint"]}


def _count_expressions(recipes: list[dict]) -> tuple[int, int]:
    param_count = 0
    expr_count = 0
    for rec in recipes:
        for prim in rec.get("primitives") or []:
            try:
                paths = _prim_paths(prim)
            except NativeError:
                continue          # 已由 _check_primitive 报未知类型
            for path in paths:
                param_count += 1
                expr = _get_path(prim, path)
                if isinstance(expr, str):
                    try:
                        if expr_variables(expr):
                            expr_count += 1
                    except NativeError:
                        pass          # 已由 _check_primitive 报错
    return param_count, expr_count


def attach(netlist: dict, built: dict) -> dict:
    """把 ``build_block`` 结果写回网表：variables + native_sweep。"""
    netlist["variables"] = built["variables"]
    netlist["native_sweep"] = built["native_sweep"]
    return netlist


# ---------------------------------------------------------------- 校验
def _var_values(netlist: dict) -> tuple[dict, dict]:
    doc = netlist.get("variables") or {}
    if not isinstance(doc, dict):
        raise NativeError("variables 必须是对象")
    official = doc.get("official") or {}
    incidental = doc.get("incidental") or {}
    if not isinstance(official, dict) or not isinstance(incidental, dict):
        raise NativeError("variables.official/incidental 必须是对象")

    def flat(d):
        out = {}
        for k, v in d.items():
            if isinstance(v, dict):
                v = v.get("value_um")
            try:
                out[str(k)] = float(v)
            except (TypeError, ValueError) as exc:
                raise NativeError(f"变量 {k!r} 缺数值 value_um") from exc
        return out

    return flat(official), flat(incidental)


def _check_expr(expr, values: dict, declared: set[str],
                where: str, errors: list) -> set[str]:
    if not isinstance(expr, str):
        errors.append(f"{where}: 参数表达式必须是字符串")
        return set()
    used: set[str] = set()
    try:
        used = expr_variables(expr)
        free = used - declared
        if free:
            errors.append(f"{where}: 自由变量 {sorted(free)}")
            return used
        eval(expr, values)
    except NativeError as exc:
        errors.append(f"{where}: {exc}")
    return used


def _check_primitive(prim: dict, values: dict, declared: set[str],
                     where: str, errors: list) -> set[str]:
    used: set[str] = set()
    typ = prim.get("type")
    if typ not in ("rectangle", "box", "arc", "polyline"):
        errors.append(f"{where}: 未知图元类型 {typ!r}")
        return used
    paths = _prim_paths(prim)
    anchor = prim.get("anchor")
    if not isinstance(anchor, dict):
        errors.append(f"{where}: 缺 anchor 数值")
        return used
    for path in paths:
        expr = _get_path(prim, path)
        used |= _check_expr(expr, values, declared,
                            f"{where}.{'.'.join(map(str, path))}", errors)
        try:
            want = float(_prim_anchor(prim, path))
        except (KeyError, TypeError, ValueError):
            errors.append(f"{where}: anchor 缺 {path}")
            continue
        try:
            got = eval(expr, values)
        except NativeError:
            continue
        if abs(got - want) > AFFINE_TOL_UM:
            errors.append(
                f"{where}.{'.'.join(map(str, path))}: 锚点求值 {got:.9f} "
                f"≠ anchor {want:.9f}")
    if typ == "arc":
        for key in ("start_deg", "sweep_deg"):
            expr = prim.get(key)
            if isinstance(expr, str) and expr_variables(expr):
                errors.append(f"{where}: 圆弧角度 {key} 不得随变量变化")
    return used


def _find_metal_rect(recipes: list[dict], owner: str, run_edge) -> dict | None:
    if run_edge is None:
        return None
    trace = next((r for r in recipes
                  if r.get("owner") == owner and r.get("name") == f"trace_{owner}"),
                 None)
    if trace is None:
        return None
    name = f"trace_{owner}_r{run_edge}"
    return next((p for p in trace.get("primitives") or []
                 if p.get("name") == name), None)


def _bridge_size_errors(key, size) -> list[str]:
    """桥尺寸自洽：桥墩 d 在顶板 a 内、桥墩 s/2+c 在顶板 b 内。"""
    try:
        a = float(size["a"])
        b = float(size["b"])
        c = float(size["c"])
        d = float(size["d"])
        s = float(size["s"])
    except (KeyError, TypeError, ValueError):
        return [f"bridges.sizes 缺 {key} 的 a/b/c/d/s"]
    errs = []
    if min(a, b, c, d, s) <= 0:
        errs.append(f"桥型 {key}: a/b/c/d/s 必须为正")
    if a + 1e-6 < d:
        errs.append(f"桥型 {key}: 桥墩 d={d:g} 超过顶板 a={a:g}")
    if b + 1e-6 < s + 2.0 * c:
        errs.append(f"桥型 {key}: 顶板 b={b:g} 装不下桥墩 s={s:g}+2c={2.0 * c:g}")
    return errs


def _eval_points(values: dict, axis_ranges: dict,
                 groups: dict | None = None) -> list[tuple[str, dict]]:
    """桥 footprint 的检查点：单轴两端 + 同单元多轴的二维四角。"""
    points: list[tuple[str, dict]] = []
    for param, rng in axis_ranges.items():
        for value in (rng["lo_um"], rng["hi_um"]):
            vals = dict(values)
            vals[param] = value
            points.append((f"{param}={value:g}", vals))
    for unit, params in (groups or {}).items():
        params = [p for p in params if p in axis_ranges]
        if len(params) < 2:
            continue
        combos = [({}, [])]
        for p in params:
            rng = axis_ranges[p]
            combos = [(dict(c), lab + [(p, v)])
                      for c, lab in combos
                      for v in (rng["lo_um"], rng["hi_um"])]
        for combo, lab in combos:
            vals = dict(values)
            vals.update(combo)
            tag = ",".join(f"{p}={v:g}" for p, v in lab)
            points.append((f"u{unit}:{tag}", vals))
    return points


def _check_bridge_footprint(rec: dict, values: dict, netlist: dict,
                            recipes: list[dict], axis_ranges: dict,
                            edge: float, errors: list,
                            groups: dict | None = None):
    """包络两端 / 二维四角：座数不变，整座 footprint 仍在宿主直段内。"""
    dup = rec.get("duplicate") or {}
    n = int(dup.get("count") or 0)
    vec = dup.get("vector") or []
    if len(vec) != 3:
        errors.append(f"桥 {rec.get('name')}: duplicate.vector 须 3 个数")
        return
    rect = _find_metal_rect(recipes, rec.get("owner"), rec.get("run_edge"))
    if rect is None:
        errors.append(f"桥 {rec.get('name')}: 找不到宿主直段矩形")
        return
    size_key = str(rec.get("size_key"))
    sizes = ((netlist.get("bridges") or {}).get("sizes") or {}).get(size_key)
    if sizes is None:
        errors.append(f"桥 {rec.get('name')}: bridges.sizes 缺 {size_key}")
        return
    errors.extend(_bridge_size_errors(size_key, sizes))
    a = float(sizes.get("a") or 0.0)
    b = float(sizes.get("b") or 0.0)
    c = float(sizes.get("c") or 0.0)
    d = float(sizes.get("d") or 0.0)
    plate = rec["primitives"][0]
    boxes = [p for p in (rec.get("primitives") or [])
             if isinstance(p, dict) and p.get("type") == "box"]
    if len(boxes) != 2:
        errors.append(f"桥 {rec.get('name')}: footprint 需要 2 个桥墩 box，"
                      f"实际 {len(boxes)}")
        return
    owner = rec.get("owner") or ""
    inst = next((i for i in netlist.get("instances") or []
                 if isinstance(i, dict) and i.get("name") == owner), None)
    if inst is None:
        errors.append(f"桥 {rec.get('name')}: 找不到宿主 {owner!r}")
        return
    if abs(float(inst.get("orientation_deg") or 0.0)) > 1e-9:
        errors.append(f"桥 {rec.get('name')}: 原生 footprint 只支持 0° 实例")
        return
    ox0 = float(inst.get("pos_x_um") or 0.0)
    oy0 = float(inst.get("pos_y_um") or 0.0)
    for label, vals in _eval_points(values, axis_ranges, groups):
        try:
            ox = ox0 + eval(rect["origin"][0], vals)
            ow = eval(rect["size"][0], vals)
            oy = oy0 + eval(rect["origin"][1], vals)
            oh = eval(rect["size"][1], vals)
            px = eval(plate["origin"][0], vals)
            py = eval(plate["origin"][1], vals)
            pw = eval(plate["size"][0], vals)
            ph = eval(plate["size"][1], vals)
            pitch = eval(vec[0], vals) if isinstance(vec[0], str) else float(vec[0])
            post = [(eval(box["origin"][0], vals),
                     eval(box["origin"][1], vals),
                     eval(box["size"][0], vals),
                     eval(box["size"][1], vals)) for box in boxes]
        except (NameError, SyntaxError, TypeError, ZeroDivisionError) as exc:
            errors.append(f"桥 {rec.get('name')} @{label}: {exc}")
            continue
        if abs(pw - a) > 1e-6 or abs(ph - b) > 1e-6:
            errors.append(f"桥 {rec.get('name')} @{label}: 顶板尺寸 "
                          f"{pw:g}x{ph:g} 与 sizes a/b {a:g}x{b:g} 不符")
        for bx, by, bw, bh in post:
            if abs(bw - d) > 1e-6 or abs(bh - c) > 1e-6:
                errors.append(f"桥 {rec.get('name')} @{label}: 桥墩尺寸 "
                              f"{bw:g}x{bh:g} 与 sizes d/c {d:g}x{c:g} 不符")
        left, right = ox, ox + ow
        run_y = oy + 0.5 * oh
        plate_y0, plate_y1 = py, py + ph
        yc = py + 0.5 * ph
        if abs(yc - run_y) > 1e-6:
            errors.append(
                f"桥 {rec.get('name')} @{label}: y 不在宿主中心线 {run_y:.3f}")
        for bx, by, bw, bh in post:
            if by < plate_y0 - 1e-6 or by + bh > plate_y1 + 1e-6:
                errors.append(
                    f"桥 {rec.get('name')} @{label}: 桥墩超出顶板 b")
                break
        lower = min(post, key=lambda q: q[1])
        upper = max(post, key=lambda q: q[1])
        if lower[1] + lower[3] > run_y - 0.5 * oh + 1e-6:
            errors.append(
                f"桥 {rec.get('name')} @{label}: 下桥墩进入走线")
        if upper[1] < run_y + 0.5 * oh - 1e-6:
            errors.append(
                f"桥 {rec.get('name')} @{label}: 上桥墩进入走线")
        for k in range(n):
            x0 = px + k * pitch
            x1 = x0 + pw
            if x0 < left + edge - 1e-3:
                errors.append(
                    f"桥 {rec.get('name')} @{label}: 座 {x0:.2f} 左净距 < {edge:g}")
                break
            if x1 > right - edge + 1e-3:
                errors.append(
                    f"桥 {rec.get('name')} @{label}: 座 {x1:.2f} 右净距 < {edge:g}")
                break
            for bx, _by, bw, _bh in post:
                bx0 = bx + k * pitch
                if bx0 < left + edge - 1e-3 or bx0 + bw > right - edge + 1e-3:
                    errors.append(
                        f"桥 {rec.get('name')} @{label}: 桥墩 {bx0:.2f} 超出运行段")
                    break


def validate(block: dict, netlist: dict, allow_lc: bool = False) -> list[str]:
    """离线校验 ``native_sweep`` 块；空列表 = 通过。

    覆盖 schema、变量名、锚点一致、包络、图元表达式闭包、端口/特征不变量、
    桥座数与完整 footprint。旧网表没有该块时直接通过。

    ``allow_lc=False``（默认）遇到实验 L_c 块或 ``cl_i`` 轴一律拒绝；
    只有显式实验才传 ``allow_lc=True``，此时只核对静态不变量块。
    """
    if not block:
        return []
    errs: list[str] = []
    if not isinstance(block, dict):
        return ["native_sweep 必须是对象"]
    experimental = block.get("experimental")
    if experimental == "lc" and not allow_lc:
        return ["native_sweep: 实验性 cl 轴默认禁止"
                "（需要 allow_lc=True / --native-experimental-lc）"]
    if experimental not in (None, "lc"):
        errs.append(f"native_sweep.experimental={experimental!r} 不支持")
    if block.get("schema") != SCHEMA:
        errs.append(f"native_sweep.schema={block.get('schema')!r}，期望 {SCHEMA}")
    if block.get("grammar") != GRAMMAR:
        errs.append("native_sweep.grammar 与 spec.NATIVE_GRAMMAR 不一致")
    if (block.get("units") or {}).get("length") not in ("um", "µm"):
        errs.append("native_sweep.units.length 必须是 um")
    axes = block.get("axes")
    if not isinstance(axes, list) or not axes:
        errs.append("native_sweep.axes 不能为空")
        return errs
    recipes = block.get("recipes")
    if not isinstance(recipes, list) or not recipes:
        errs.append("native_sweep.recipes 不能为空")
        return errs
    has_lc = any(isinstance(ax, dict) and LC_AXIS_RE.match(str(ax.get("param") or ""))
                 for ax in axes)
    if has_lc and not allow_lc:
        return ["native_sweep: 实验性 cl 轴默认禁止"
                "（需要 allow_lc=True / --native-experimental-lc）"]
    if has_lc and experimental != "lc":
        errs.append("native_sweep: cl 轴缺少 experimental='lc' 标记")
    if experimental == "lc" and not has_lc:
        errs.append("native_sweep: experimental='lc' 但没有 cl 轴")

    try:
        official, incidental = _var_values(netlist)
    except NativeError as exc:
        return errs + [str(exc)]
    values = dict(incidental)
    values.update(official)
    declared = set(values)
    if block.get("variables_digest") != _digest(netlist.get("variables") or {}):
        errs.append("variables_digest 与网表 variables 不一致")
    want_fp = block.get("fingerprint")
    if want_fp is not None:
        got_fp = _digest({k: v for k, v in block.items() if k != "fingerprint"})
        if got_fp != want_fp:
            errs.append(f"native_sweep.fingerprint 与块内容不一致：{want_fp} != {got_fp}")

    seen: set[str] = set()
    axis_params: set[str] = set()
    axis_ranges: dict[str, dict] = {}
    axis_groups: dict[int, list[str]] = {}
    for ax in axes:
        if not isinstance(ax, dict):
            errs.append("axis 不是对象")
            continue
        param = str(ax.get("param") or "")
        policy_err = l_c_policy_error(param, ax, _l_c_allowed(block))
        if policy_err:
            errs.append(policy_err)
            continue
        m = AXIS_PARAM_RE.match(param)
        lc = LC_AXIS_RE.match(param)
        if not m and not lc:
            errs.append(f"轴名 {param!r} 非法")
            continue
        if lc:
            if not allow_lc:
                errs.append(f"轴 {param}: 实验性 cl 轴默认禁止")
                continue
            kind, unit = "cl", int(lc.group(1))
        else:
            kind, unit = m.group(1), int(m.group(2))
        if param in seen:
            errs.append(f"轴名重复 {param}")
        seen.add(param)
        axis_params.add(param)
        if ax.get("kind") != kind:
            errs.append(f"轴 {param}: kind 须为 {kind!r}")
        if int(ax.get("unit", -1)) != unit:
            errs.append(f"轴 {param}: unit 与名字不符")
        if param not in official:
            errs.append(f"轴 {param}: 未出现在 variables.official")
        try:
            lo, hi = float(ax["lo_um"]), float(ax["hi_um"])
            anchor = float(ax["anchor_um"])
        except (KeyError, TypeError, ValueError):
            errs.append(f"轴 {param}: 缺 lo_um/hi_um/anchor_um")
            continue
        if not lo <= anchor <= hi:
            errs.append(f"轴 {param}: 锚点不在包络内")
        samples = [float(v) for v in ax.get("samples") or []]
        if len(samples) < 3:
            errs.append(f"轴 {param}: 样本少于 3 个")
        elif not (min(samples) <= lo + 1e-6 and max(samples) >= hi - 1e-6):
            errs.append(f"轴 {param}: 样本未覆盖包络")
        elif not any(abs(v - anchor) <= 1e-6 for v in samples):
            errs.append(f"轴 {param}: 样本不含锚点")
        if ax.get("affine_ok") is not True:
            errs.append(f"轴 {param}: affine_ok 必须为 true")
        tol = float(ax.get("affine_tol_um", AFFINE_TOL_UM))
        if tol > MULTI_AFFINE_TOL_UM + 1e-12:
            errs.append(f"轴 {param}: affine_tol_um={tol:g} 超过 {MULTI_AFFINE_TOL_UM:g}")
        if float(ax.get("max_residual_um", 1e9)) > tol + 1e-12:
            errs.append(f"轴 {param}: 拟合残差超限")
        if kind == "cl":
            try:
                inst = _arm_instance(netlist, unit)
                got = inst.get("coupling_length_um")
                if _is_num(got) and abs(float(got) - anchor) > 1e-6:
                    errs.append(f"轴 {param}: 锚点与网表 coupling_length_um 不符")
                meta = netlist.get("meta") or {}
                n_units = int(meta.get("n_units") or meta.get("N") or 0)
                if n_units and unit >= n_units:
                    errs.append(f"轴 {param}: 单元 {unit} 越界（n_units={n_units}）")
            except NativeError as exc:
                errs.append(str(exc))
        if kind != "cl" and COUPLING_NAME_RE.search(param) \
                and not spec.NATIVE_L_C_ALLOWED:
            errs.append(f"轴 {param}: L_c 原生默认禁止")
        axis_ranges[param] = {"lo_um": lo, "hi_um": hi}
        axis_groups.setdefault(unit, []).append(param)

    # 端口/特征仍是数值（N15/N16）。
    for p in netlist.get("ports") or []:
        f = (p or {}).get("formula") or {}
        for key in ("x_end_um", "y_um", "width_um", "gap_um"):
            v = f.get(key)
            if _is_num(v) and math.isfinite(float(v)):
                continue
            errs.append(f"端口 {(p or {}).get('name')}: formula.{key} 须为数值")
        if "expr" in (p or {}):
            errs.append(f"端口 {(p or {}).get('name')}: 不允许端口表达式")
    for feat in netlist.get("features") or []:
        xy = (feat or {}).get("xy")
        if not (isinstance(xy, (list, tuple)) and len(xy) == 2
                and all(_is_num(v) and math.isfinite(float(v)) for v in xy)):
            errs.append(f"特征 {(feat or {}).get('class')}: xy 须为两个有限数值")
        if "expr" in (feat or {}):
            errs.append(f"特征 {(feat or {}).get('class')}: 不允许特征表达式")

    used: set[str] = set()
    for rec in recipes:
        if not isinstance(rec, dict):
            errs.append("recipe 不是对象")
            continue
        rname = rec.get("name") or "<unnamed>"
        owner = rec.get("owner")
        if rec.get("frame") not in ("local", "global"):
            errs.append(f"配方 {rname}: frame 须为 local/global")
        if rec.get("frame") == "local" and owner:
            try:
                _arm_instance(netlist, int(str(owner).split("_")[0][1:]))
            except (NativeError, ValueError):
                errs.append(f"配方 {rname}: owner {owner!r} 不在 instances")
        prims = rec.get("primitives")
        if not isinstance(prims, list) or not prims:
            errs.append(f"配方 {rname}: primitives 不能为空")
            continue
        for pi, prim in enumerate(prims):
            if not isinstance(prim, dict):
                errs.append(f"配方 {rname}: primitives[{pi}] 不是对象")
                continue
            used |= _check_primitive(prim, values, declared,
                                     f"{rname}.{prim.get('name', pi)}", errs)

    param_count, expr_count = _count_expressions(recipes)
    if int(block.get("param_count", -1)) != param_count:
        errs.append(f"param_count={block.get('param_count')} 与配方 {param_count} 不符")
    if int(block.get("expr_count", -1)) != expr_count:
        errs.append(f"expr_count={block.get('expr_count')} 与配方 {expr_count} 不符")
    dead = axis_params - used
    if dead:
        errs.append(f"死变量（未被任何图元参数引用）: {sorted(dead)}")

    # 桥配方：座数、位置绑定、宿主直段 footprint。
    seeds = (netlist.get("bridges") or {}).get("seeds") or []
    seats = 0
    bridge_recipes = [r for r in recipes if r.get("frame") == "global"]
    if bridge_recipes and not seeds:
        errs.append("bridges.seeds 为空，无法证明臂桥座覆盖")
    for rec in bridge_recipes:
        dup = rec.get("duplicate") or {}
        n = int(dup.get("count") or 0)
        if n <= 0:
            errs.append(f"桥 {rec.get('name')}: duplicate.count 必须为正")
            continue
        seats += n
        seg = str(rec.get("segment") or "")
        sd = next((s for s in seeds if isinstance(s, dict)
                   and str(s.get("segment")) == seg), None)
        if sd is None:
            errs.append(f"桥 {rec.get('name')}: 网表缺种子 {seg!r}")
            continue
        if int(sd.get("n") or 0) != n:
            errs.append(f"桥 {rec.get('name')}: n={n} 与网表 {sd.get('n')} 不符")
        plate = rec["primitives"][0] if rec.get("primitives") else {}
        try:
            sd_seed = sd.get("seed") or {}
            got_x = eval(plate["origin"][0], values) + 0.5 * float(plate["size"][0])
            got_y = eval(plate["origin"][1], values) + 0.5 * float(plate["size"][1])
            if abs(got_x - float(sd_seed["s0_um"])) > 1e-6:
                errs.append(f"桥 {rec.get('name')}: 锚点 x {got_x:.6f} ≠ s0 "
                            f"{sd_seed['s0_um']}")
            if abs(got_y - float(sd_seed["y_um"])) > 1e-6:
                errs.append(f"桥 {rec.get('name')}: 锚点 y {got_y:.6f} ≠ y "
                            f"{sd_seed['y_um']}")
        except (KeyError, TypeError, ValueError, NativeError) as exc:
            errs.append(f"桥 {rec.get('name')}: 锚点位置求值失败 {exc}")
        edge = float(block.get("bridge_edge_um")
                     or spec.BRIDGE_EDGE_CLEAR_UM)
        _check_bridge_footprint(rec, values, netlist, recipes, axis_ranges,
                                edge, errs, axis_groups)

    total_seats = sum(int(sd.get("n") or 0) for sd in seeds if isinstance(sd, dict))
    seat_block = block.get("seats") or {}
    if int(seat_block.get("total", -1)) != total_seats:
        errs.append(f"seats.total={seat_block.get('total')} 与网表 {total_seats} 不符")
    if seat_block.get("unit") is not None and int(seat_block["unit"]) != seats:
        errs.append(f"seats.unit={seat_block['unit']} 与桥配方 {seats} 不符")

    # 不变量审计：网表当前值与 block.audit 一致。实验 L_c 的移动块
    # （features / keepouts）不比对摘要，其余静态块仍逐字节核对。
    inv = _invariants(netlist)
    audit_keys = (LC_STATIC_INVARIANTS if experimental == "lc" else INVARIANTS)
    for key in audit_keys:
        want = (block.get("audit") or {}).get(key)
        if want is not None and want != _digest(inv.get(key)):
            errs.append(f"audit.{key} 与网表不变量不一致")
    if experimental == "lc":
        for rec in recipes:
            if rec.get("frame") == "local" and rec.get("frame_origin") != "anchor":
                errs.append(f"配方 {rec.get('name')}: 实验 cl 局部配方须 frame_origin=anchor")
    return errs


def contract_ok(netlist: dict, allow_lc: bool = False) -> list[str]:
    """方便渲染端/测试：校验网表里已有的 native_sweep（没有则通过）。"""
    return validate(netlist.get("native_sweep"), netlist, allow_lc=allow_lc)
