"""MilkDrop preset player (.milk files from Winamp's MilkDrop 1.x / 2.x).

A preset is an INI-like text file: settings (`zoom=1.01`, `fDecay=0.98`, `nWaveMode=2`...) plus small programs in
MilkDrop's expression language that run every frame (`per_frame_N=`), for every point of the warp mesh
(`per_pixel_N=`), and for custom waves (`wavecode_K_...`, `wave_K_per_point_N=`) and shapes (`shapecode_K_...`,
`shape_K_per_frame_N=`). This module parses that, translates the expressions to numpy (so the per-pixel and
per-point code runs on whole arrays at once) and renders the result into the feedback buffer of `vizfx.Feedback`.

What is supported: the main warp (zoom, zoom exponent, rotation, centre, stretch, translation, the animated warp),
decay, the main waveform, custom waves and shapes, q1..q32, the audio variables. What is not: MilkDrop 2's pixel
shaders (warp_/comp_ blocks, HLSL), video echo, textures and blending between presets. Presets that rely on shaders
look different from Winamp; most classic presets look close."""
import math
import re

try:
    import numpy as np
except ImportError:                                    # the presets need numpy, like the other feedback effects
    np = None

# ======================================================================================= expression language
_FUNCS = {
    "sin": "_np.sin", "cos": "_np.cos", "tan": "_np.tan", "asin": "_asin", "acos": "_acos", "atan": "_np.arctan",
    "atan2": "_np.arctan2", "sqr": "_sqr", "sqrt": "_sqrt", "pow": "_pow", "exp": "_exp", "log": "_log",
    "log10": "_log10", "abs": "_np.abs", "min": "_np.minimum", "max": "_np.maximum", "sign": "_np.sign",
    "rand": "_rand", "int": "_int", "floor": "_np.floor", "ceil": "_np.ceil", "if": "_if", "above": "_above",
    "below": "_below", "equal": "_equal", "bnot": "_bnot", "band": "_band", "bor": "_bor", "sigmoid": "_sigmoid",
    "fmod": "_fmod", "invsqrt": "_invsqrt", "exec2": "_exec2", "exec3": "_exec3",
}
_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|"
                    r"(\+=|-=|\*=|/=|%=|==|!=|<=|>=|&&|\|\||[-+*/%^(),;=<>!&|?:]))")


class ExprError(ValueError):
    pass


def _tokens(src):
    pos, out = 0, []
    src = src.strip()
    while pos < len(src):
        m = _TOKEN.match(src, pos)
        if not m or m.end() == pos:
            if src[pos:].strip() == "":
                break
            raise ExprError(f"unexpected {src[pos:pos + 12]!r}")
        num, name, op = m.groups()
        out.append(("num", num) if num else ("name", name.lower()) if name else ("op", op))
        pos = m.end()
    return out


class _Parser:
    """Recursive descent over MilkDrop's expression grammar, emitting Python source on numpy-friendly helpers.
    Statements are `var = expr;` (also += -= *= /= %=) or bare expressions."""

    def __init__(self, toks):
        self.t, self.i = toks, 0

    def peek(self, k=0):
        return self.t[self.i + k] if self.i + k < len(self.t) else (None, None)

    def take(self, kind=None, val=None):
        tk = self.peek()
        if tk[0] is None or (kind and tk[0] != kind) or (val and tk[1] != val):
            raise ExprError(f"expected {val or kind}, got {tk[1]!r}")
        self.i += 1
        return tk

    def statements(self):
        out = []
        while self.peek()[0] is not None:
            if self.peek() == ("op", ";"):
                self.i += 1; continue
            out.append(self.statement())
            if self.peek()[0] is not None:
                self.take("op", ";")
        return out

    def statement(self):
        if self.peek()[0] == "name" and self.peek(1)[0] == "op" and self.peek(1)[1] in ("=", "+=", "-=", "*=", "/=", "%="):
            name = self.take("name")[1]; op = self.take("op")[1]
            rhs = self.expr()
            cur = f"V[{name!r}]"
            if op == "=":
                return f"V[{name!r}] = {rhs}"
            fn = {"+=": "({a} + {b})", "-=": "({a} - {b})", "*=": "({a} * {b})", "/=": "_div({a}, {b})",
                  "%=": "_mod({a}, {b})"}[op]
            return f"V[{name!r}] = " + fn.format(a=cur, b=rhs)
        return self.expr()

    def expr(self):
        c = self.logic_or()
        if self.peek() == ("op", "?"):
            self.i += 1; a = self.expr(); self.take("op", ":"); b = self.expr()
            return f"_if({c}, {a}, {b})"
        return c

    def logic_or(self):
        a = self.logic_and()
        while self.peek()[1] in ("|", "||") and self.peek()[0] == "op":
            op = self.take()[1]; b = self.logic_and()
            a = f"_bor({a}, {b})" if op == "|" else f"_lor({a}, {b})"
        return a

    def logic_and(self):
        a = self.compare()
        while self.peek()[1] in ("&", "&&") and self.peek()[0] == "op":
            op = self.take()[1]; b = self.compare()
            a = f"_band({a}, {b})" if op == "&" else f"_land({a}, {b})"
        return a

    def compare(self):
        a = self.additive()
        while self.peek()[0] == "op" and self.peek()[1] in ("==", "!=", "<", ">", "<=", ">="):
            op = self.take()[1]; b = self.additive()
            a = f"_cmp({a}, {b}, {op!r})"
        return a

    def additive(self):
        a = self.term()
        while self.peek()[0] == "op" and self.peek()[1] in ("+", "-"):
            op = self.take()[1]; b = self.term()
            a = f"({a} {op} {b})"
        return a

    def term(self):
        a = self.power()
        while self.peek()[0] == "op" and self.peek()[1] in ("*", "/", "%"):
            op = self.take()[1]; b = self.power()
            a = f"({a} * {b})" if op == "*" else f"_div({a}, {b})" if op == "/" else f"_mod({a}, {b})"
        return a

    def power(self):
        a = self.unary()
        if self.peek() == ("op", "^"):
            self.i += 1; b = self.power()
            return f"_pow({a}, {b})"
        return a

    def unary(self):
        if self.peek()[0] == "op" and self.peek()[1] in ("-", "+", "!"):
            op = self.take()[1]; a = self.unary()
            return f"(-{a})" if op == "-" else a if op == "+" else f"_bnot({a})"
        return self.atom()

    def atom(self):
        kind, val = self.take()
        if kind == "num":
            return repr(float(val))
        if kind == "op" and val == "(":
            e = self.expr()
            while self.peek() == ("op", ";"):                    # (a; b) evaluates to b
                self.i += 1; e = self.expr()
            self.take("op", ")"); return e
        if kind == "name":
            if self.peek() == ("op", "("):
                self.i += 1
                args = []
                if self.peek() != ("op", ")"):
                    args.append(self.expr())
                    while self.peek() == ("op", ","):
                        self.i += 1; args.append(self.expr())
                self.take("op", ")")
                fn = _FUNCS.get(val)
                if fn is None:
                    raise ExprError(f"unknown function {val}()")
                return f"{fn}({', '.join(args)})"
            if val == "pi":
                return repr(math.pi)
            if val == "e":
                return repr(math.e)
            return f"V[{val!r}]"
        raise ExprError(f"unexpected {val!r}")


def _statements(src):
    return _Parser(_tokens(src)).statements()


def compile_code(lines, lenient=False, dropped=None):
    """MilkDrop code (a list of lines) -> a Python function f(V) that runs it on the variables in V.

    lenient: like MilkDrop and projectM, cope with what real presets contain: a line that does not end in ";" is a
    statement of its own, and a statement that cannot be read is left out (its text is added to `dropped`) instead of
    losing the whole block."""
    lines = [re.sub(r"//.*$", "", ln) for ln in lines]          # comments (rare, but some presets have them)
    src = " ".join(lines)
    if not src.strip():
        return None
    try:
        stmts = _statements(src)
    except ExprError:
        if not lenient:
            raise
        try:
            stmts = _statements(";".join(lines))                 # lines missing their ";"
        except ExprError:
            stmts = []
            for part in ";".join(lines).split(";"):
                if not part.strip():
                    continue
                try:
                    stmts += _statements(part)
                except ExprError as e:
                    if dropped is not None:
                        dropped.append(f"{e} in {part.strip()[:40]!r}")
        if not stmts:
            return None
    body = "\n".join("    " + s for s in stmts) or "    pass"
    code = compile(f"def _f(V):\n{body}\n", "<milkdrop>", "exec")
    env = dict(_HELPERS)
    exec(code, env)                                             # noqa: S102 - source generated by our own parser
    return env["_f"]


# helpers the generated code calls; they work on floats and on numpy arrays alike
def _arr(x):
    return np.asarray(x, dtype=np.float64)


def _div(a, b):
    a, b = _arr(a), _arr(b)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(b == 0, 0.0, a / np.where(b == 0, 1.0, b))
    return r if r.ndim else float(r)


def _mod(a, b):
    a, b = _arr(a).astype(np.int64), _arr(b).astype(np.int64)
    r = np.where(b == 0, 0, np.fmod(a, np.where(b == 0, 1, b))).astype(np.float64)
    return r if r.ndim else float(r)


def _fmod(a, b):
    a, b = _arr(a), _arr(b)
    with np.errstate(divide="ignore", invalid="ignore"):
        r = np.where(b == 0, 0.0, np.fmod(a, np.where(b == 0, 1.0, b)))
    return r if r.ndim else float(r)


def _safe(fn):
    def f(*args):
        with np.errstate(all="ignore"):
            r = np.nan_to_num(fn(*[_arr(a) for a in args]), nan=0.0, posinf=0.0, neginf=0.0)
        return r if np.ndim(r) else float(r)
    return f


def _rand(n):
    n = _arr(n)
    r = np.floor(np.random.random(n.shape) * np.maximum(1, n))
    return r if r.ndim else float(r)


def _if(c, a, b):
    r = np.where(_arr(c) != 0, a, b)
    return r if np.ndim(r) else float(r)


def _b(x):
    r = _arr(x).astype(np.float64)
    return r if r.ndim else float(r)


def _cmp(a, b, op):
    a, b = _arr(a), _arr(b)
    r = {"==": np.abs(a - b) < 1e-5, "!=": np.abs(a - b) >= 1e-5, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[op]
    return _b(r)


def _ints(a, b):
    return _arr(a).astype(np.int64), _arr(b).astype(np.int64)


_HELPERS = {
    "_np": np, "_div": _div, "_mod": _mod, "_fmod": _fmod, "_rand": _rand, "_if": _if, "_cmp": _cmp,
    "_sqr": lambda x: _arr(x) * _arr(x) if np.ndim(x) else float(x) * float(x),
    "_sqrt": _safe(lambda x: np.sqrt(np.abs(x))), "_pow": _safe(np.power), "_exp": _safe(np.exp),
    "_log": _safe(np.log), "_log10": _safe(np.log10), "_asin": _safe(np.arcsin), "_acos": _safe(np.arccos),
    "_invsqrt": _safe(lambda x: 1.0 / np.sqrt(np.abs(x))), "_sigmoid": _safe(lambda x, c: 1.0 / (1.0 + np.exp(-x * c))),
    "_int": _safe(np.trunc),
    "_above": lambda a, b: _b(_arr(a) > _arr(b)), "_below": lambda a, b: _b(_arr(a) < _arr(b)),
    "_equal": lambda a, b: _b(np.abs(_arr(a) - _arr(b)) < 1e-5), "_bnot": lambda a: _b(_arr(a) == 0),
    "_band": lambda a, b: _b((_arr(a) != 0) & (_arr(b) != 0)), "_bor": lambda a, b: _b((_arr(a) != 0) | (_arr(b) != 0)),
    "_land": lambda a, b: _b((_arr(a) != 0) & (_arr(b) != 0)), "_lor": lambda a, b: _b((_arr(a) != 0) | (_arr(b) != 0)),
    "_exec2": lambda a, b: b, "_exec3": lambda a, b, c: c,
}


class Vars(dict):
    """The variables of a running preset: names nobody set read as 0, like in MilkDrop."""

    def __missing__(self, key):
        return 0.0


# ======================================================================================= preset file
# file setting -> variable name used by the code (most are the same, lower-cased)
_ALIASES = {"fdecay": "decay", "fzoomexponent": "zoomexp", "fwavealpha": "wave_a", "fwavescale": "wave_scale",
            "fwavesmoothing": "wave_smoothing", "fwaveparam": "wave_mystery", "nwavemode": "wave_mode",
            "fwarpanimspeed": "warpanimspeed", "fwarpscale": "warpscale", "fgammaadj": "gamma",
            "badditivewaves": "additivewave", "bwavedots": "wave_dots", "bwavethick": "wave_thick",
            "bmaximizewavecolor": "wave_brighten", "bmodwavealphabyvolume": "modwavealphabyvolume",
            "fmodwavealphastart": "modwavealphastart", "fmodwavealphaend": "modwavealphaend",
            "fshader": "fshader", "fvideoechoalpha": "echo_alpha", "fvideoechozoom": "echo_zoom",
            "binvert": "invert", "bbrighten": "brighten", "bdarken": "darken", "bsolarize": "solarize"}
DEFAULTS = {"zoom": 1.0, "zoomexp": 1.0, "rot": 0.0, "warp": 1.0, "cx": 0.5, "cy": 0.5, "dx": 0.0, "dy": 0.0,
            "sx": 1.0, "sy": 1.0, "decay": 0.98, "wave_r": 1.0, "wave_g": 1.0, "wave_b": 1.0, "wave_a": 0.8,
            "wave_x": 0.5, "wave_y": 0.5, "wave_mode": 0.0, "wave_scale": 1.0, "wave_mystery": 0.0,
            "warpanimspeed": 1.0, "warpscale": 1.0, "gamma": 1.0, "additivewave": 0.0, "wave_dots": 0.0,
            "wave_thick": 0.0, "wave_brighten": 0.0, "modwavealphabyvolume": 0.0, "btexwrap": 1.0,
            "ob_size": 0.0, "ob_r": 0.0, "ob_g": 0.0, "ob_b": 0.0, "ob_a": 0.0,
            "ib_size": 0.0, "ib_r": 0.0, "ib_g": 0.0, "ib_b": 0.0, "ib_a": 0.0}


class Preset:
    def __init__(self, text, name="preset"):
        self.name = name
        self.values: dict = dict(DEFAULTS)
        self.code: dict[str, list[str]] = {}                  # "per_frame", "per_pixel", "per_frame_init" -> lines
        self.waves: dict[int, dict] = {}                       # k -> {"vals": {...}, "per_frame": [], "per_point": [], ...}
        self.shapes: dict[int, dict] = {}
        self.has_shaders = False
        self._parse(text)
        self.errors: list[str] = []
        self.fn = {k: self._compile(v, k) for k, v in self.code.items()}
        for kind, group in (("wave", self.waves), ("shape", self.shapes)):
            for k, g in group.items():
                g["fn"] = {part: self._compile(g.get(part, []), f"{kind} {k} {part}")
                           for part in ("init", "per_frame", "per_point")}

    @property
    def usable(self):
        """Anything to show: code that compiled, custom waves or shapes, or settings of its own."""
        return (any(f is not None for f in self.fn.values()) or bool(self.waves) or bool(self.shapes)
                or any(self.values.get(k) != v for k, v in DEFAULTS.items()) or len(self.values) > len(DEFAULTS))

    def _compile(self, lines, where):
        dropped: list = []
        try:
            fn = compile_code(lines, lenient=True, dropped=dropped)
        except (ExprError, SyntaxError) as e:
            self.errors.append(f"{where}: {e}")
            return None
        self.errors += [f"{where}: {d}" for d in dropped]
        return fn

    def _parse(self, text):
        multi: dict[str, list[tuple[int, str]]] = {}
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("[") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip().lower(); val = val.strip()
            m = re.fullmatch(r"(per_frame_init|per_frame|per_pixel)_(\d+)", key)
            if m:
                multi.setdefault(m.group(1), []).append((int(m.group(2)), val)); continue
            m = re.fullmatch(r"(wave|shape)_(\d+)_(init|per_frame|per_point)(\d+)", key)
            if m:
                group = self.waves if m.group(1) == "wave" else self.shapes
                group.setdefault(int(m.group(2)), {"vals": {}}).setdefault("_" + m.group(3), []).append((int(m.group(4)), val))
                continue
            m = re.fullmatch(r"(wavecode|shapecode)_(\d+)_(\w+)", key)
            if m:
                group = self.waves if m.group(1) == "wavecode" else self.shapes
                group.setdefault(int(m.group(2)), {"vals": {}})["vals"][m.group(3).lower()] = _num(val)
                continue
            if re.fullmatch(r"(warp|comp)_\d+", key):
                self.has_shaders = True; continue               # MilkDrop 2 pixel shaders: not supported
            num = _num(val)
            if num is not None:
                self.values[_ALIASES.get(key, key)] = num
        for k, lines in multi.items():
            self.code[k] = [v for _, v in sorted(lines)]
        for group in (self.waves, self.shapes):
            for g in group.values():
                for part in ("init", "per_frame", "per_point"):
                    if "_" + part in g:
                        g[part] = [v for _, v in sorted(g.pop("_" + part))]


def _num(s):
    try:
        return float(s)
    except ValueError:
        return None


def load(path):
    with open(path, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    import os
    return Preset(text, os.path.splitext(os.path.basename(path))[0])


# ======================================================================================= renderer
class Player:
    """Runs one preset frame by frame into a vizfx.Feedback buffer."""
    MESH = (32, 24)                                            # warp mesh: per-pixel code runs on these points

    def __init__(self, preset: Preset):
        self.p = preset
        self.frame = 0
        self.q = [0.0] * 32
        self.carry: dict = {}
        self._grid = None
        self.att = [1.0, 1.0, 1.0]
        self._avg = [0.3, 0.3, 0.3]
        self.wave_state = {k: Vars() for k in preset.waves}
        self.shape_state = {k: Vars() for k in preset.shapes}
        V = Vars(preset.values)
        if preset.fn.get("per_frame_init"):
            self._run(preset.fn["per_frame_init"], V)
        self.carry = {k: v for k, v in V.items() if k not in preset.values}   # the preset's own variables live on
        for k, g in preset.waves.items():
            self.wave_state[k] = Vars(g["vals"]); self._run(g["fn"]["init"], self.wave_state[k])
        for k, g in preset.shapes.items():
            self.shape_state[k] = Vars(g["vals"]); self._run(g["fn"]["init"], self.shape_state[k])

    @staticmethod
    def _run(fn, V):
        if fn is not None:
            with np.errstate(all="ignore"):
                fn(V)

    def _audio_vars(self, a):
        """MilkDrop's bass / mid / treb hover around 1.0 for "normal" loudness: each band against its own average."""
        out = []
        for i, v in enumerate((a.bass, a.mid, a.treb)):
            self._avg[i] += (v - self._avg[i]) * 0.02
            rel = v / max(0.02, self._avg[i])
            self.att[i] += (rel - self.att[i]) * 0.2
            out.append(rel)
        return out

    def _mesh(self, fb):
        gw, gh = self.MESH
        if self._grid is None or self._grid[0] != (fb.w, fb.h):
            xs = np.linspace(-1.0, 1.0, gw + 1); ys = np.linspace(-1.0, 1.0, gh + 1)
            X, Y = np.meshgrid(xs, ys)                         # (gh+1, gw+1), Y = -1 at the top
            aspect = fb.w / fb.h
            rad = np.sqrt((X * aspect) ** 2 + Y ** 2) / math.sqrt(aspect * aspect + 1) * math.sqrt(2) * 0.7071
            ang = np.arctan2(-Y, X)
            # bilinear weights to spread the mesh over the buffer's pixels
            u = np.linspace(0, gw, fb.w); v = np.linspace(0, gh, fb.h)
            u0 = np.minimum(np.floor(u).astype(int), gw - 1); v0 = np.minimum(np.floor(v).astype(int), gh - 1)
            self._grid = ((fb.w, fb.h), X, Y, rad, ang, aspect, u0, u - u0, v0, v - v0)
        return self._grid

    def render(self, fb, a, t):
        p = self.p
        bass, mid, treb = self._audio_vars(a)
        V = Vars(p.values)
        V.update(self.carry)
        V.update(time=t, fps=1.0 / max(0.005, a.dt), frame=float(self.frame), progress=0.5,
                 bass=bass, mid=mid, treb=treb, bass_att=self.att[0], mid_att=self.att[1], treb_att=self.att[2],
                 meshx=float(self.MESH[0]), meshy=float(self.MESH[1]), aspectx=1.0, aspecty=fb.h / fb.w)
        for i, qv in enumerate(self.q):
            V.setdefault(f"q{i + 1}", qv)
        self._run(p.fn.get("per_frame"), V)
        self.q = [_f(V[f"q{i + 1}"]) for i in range(32)]
        self.carry = {k: v for k, v in V.items() if k not in p.values and k not in _BUILTIN}
        self._warp(fb, V)
        self._draw(fb, V, a)
        self._borders(fb, V)
        self._gamma = _f(V["gamma"]) or 1.0
        self.frame += 1

    def _borders(self, fb, V):
        """MilkDrop's outer and inner borders: frames painted into the picture every frame (many classic presets
        feed their colours into the feedback this way)."""
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QColor, QPainter
        p = None
        inset = 0.0
        for pre in ("ob", "ib"):
            size, alpha = _f(V[pre + "_size"]), _c01(V[pre + "_a"])
            if size <= 0 or alpha <= 0.001:
                inset += max(0.0, size) * min(fb.w, fb.h); continue
            p = p or QPainter(fb.image)
            t = max(1.0, size * min(fb.w, fb.h))
            c = QColor(int(_c01(V[pre + "_r"]) * 255), int(_c01(V[pre + "_g"]) * 255), int(_c01(V[pre + "_b"]) * 255), int(alpha * 255))
            x0, y0, w, h = inset, inset, fb.w - 2 * inset, fb.h - 2 * inset
            for r in (QRectF(x0, y0, w, t), QRectF(x0, y0 + h - t, w, t), QRectF(x0, y0, t, h), QRectF(x0 + w - t, y0, t, h)):
                p.fillRect(r, c)
            inset += t
        if p is not None:
            p.end()

    def display(self, fb):
        """What to show for this frame: the picture with the preset's gamma (brightness) applied. The gamma only
        affects what is shown, never the picture that feeds the next frame."""
        g = getattr(self, "_gamma", 1.0)
        if abs(g - 1.0) < 0.02:
            return fb.image
        from PyQt6.QtGui import QImage
        if getattr(self, "_disp", None) is None or self._disp.size() != fb.image.size():
            self._disp = QImage(fb.w, fb.h, QImage.Format.Format_RGB32)
            ptr = self._disp.bits(); ptr.setsize(self._disp.sizeInBytes())
            self._disp_buf = np.frombuffer(ptr, np.uint8).reshape(fb.h, self._disp.bytesPerLine() // 4, 4)[:, :fb.w]
            self._lut_g = None
        if self._lut_g is None or self._lut_g[0] != g:
            self._lut_g = (g, np.clip(np.arange(256) * g, 0, 255).astype(np.uint8))
        self._disp_buf[..., :3] = self._lut_g[1][fb.buf[..., :3]]
        self._disp_buf[..., 3] = 255
        return self._disp

    # ---- the warp: every pixel takes its colour from where the mesh says, bilinear sampling, then decay
    def _warp(self, fb, V):
        gw, gh = self.MESH
        (_, X, Y, rad, ang, aspect, u0, fu, v0, fv) = self._mesh(fb)
        P = Vars(V)
        P.update(x=X * 0.5 + 0.5, y=Y * 0.5 + 0.5, rad=rad, ang=ang)
        if self.p.fn.get("per_pixel"):
            self._run(self.p.fn["per_pixel"], P)
        shape = X.shape
        g = lambda k: np.broadcast_to(np.asarray(P[k], dtype=np.float64), shape)
        zoom, zexp, rot, warp = g("zoom"), g("zoomexp"), g("rot"), g("warp")
        cx, cy, dx, dy, sx, sy = g("cx"), g("cy"), g("dx"), g("dy"), g("sx"), g("sy")
        t = float(V["time"]); wt = t * float(V["warpanimspeed"] or 1.0); wsi = 1.0 / (float(V["warpscale"]) or 1.0)
        f0 = 11.68 + 4.0 * math.cos(wt * 1.413 + 10); f1 = 8.77 + 3.0 * math.cos(wt * 1.113 + 7)
        f2 = 10.54 + 3.0 * math.cos(wt * 1.233 + 3); f3 = 11.49 + 4.0 * math.cos(wt * 0.933 + 5)
        with np.errstate(all="ignore"):
            z2 = np.power(np.maximum(zoom, 1e-3), np.power(np.maximum(zexp, 1e-3), rad * 2.0 - 1.0))
            zi = 1.0 / np.where(z2 == 0, 1.0, z2)
            u = X * 0.5 * zi + 0.5
            v = Y * 0.5 * zi + 0.5
            u = (u - cx) / np.where(sx == 0, 1, sx) + cx
            v = (v - cy) / np.where(sy == 0, 1, sy) + cy
            u = u + warp * 0.0035 * np.sin(wt * 0.333 + wsi * (X * f0 - Y * f3))
            v = v + warp * 0.0035 * np.cos(wt * 0.375 - wsi * (X * f2 + Y * f1))
            u = u + warp * 0.0035 * np.cos(wt * 0.753 - wsi * (X * f1 - Y * f2))
            v = v + warp * 0.0035 * np.sin(wt * 0.825 + wsi * (X * f0 + Y * f3))
            c, s = np.cos(rot), np.sin(rot)
            u2, v2 = u - cx, v - cy
            u = u2 * c - v2 * s + cx - dx
            v = u2 * s + v2 * c + cy - dy
        u = np.nan_to_num(u, nan=0.5); v = np.nan_to_num(v, nan=0.5)
        # mesh -> pixels (bilinear), then source pixel coordinates
        def up(m):
            top = m[v0][:, u0] * (1 - fu) + m[v0][:, u0 + 1] * fu
            bot = m[v0 + 1][:, u0] * (1 - fu) + m[v0 + 1][:, u0 + 1] * fu
            return top * (1 - fv)[:, None] + bot * fv[:, None]
        U = up(u) * (fb.w - 1); Vv = up(v) * (fb.h - 1)
        if _f(V["btexwrap"]):                                   # off one edge, back in on the other
            U = np.mod(U, fb.w - 1); Vv = np.mod(Vv, fb.h - 1)
        x0 = np.clip(np.floor(U).astype(np.int32), 0, fb.w - 2); y0 = np.clip(np.floor(Vv).astype(np.int32), 0, fb.h - 2)
        ax = np.clip(U - x0, 0, 1)[..., None]; ay = np.clip(Vv - y0, 0, 1)[..., None]
        src = fb.buf[..., :3].astype(np.float32)
        p00 = src[y0, x0]; p10 = src[y0, x0 + 1]; p01 = src[y0 + 1, x0]; p11 = src[y0 + 1, x0 + 1]
        out = (p00 * (1 - ax) + p10 * ax) * (1 - ay) + (p01 * (1 - ax) + p11 * ax) * ay
        decay = float(np.clip(np.mean(P["decay"]) if np.ndim(P["decay"]) else P["decay"], 0.0, 1.0))
        out *= decay
        fb.buf[..., :3] = np.clip(out, 0, 255).astype(np.uint8)
        fb.buf[..., 3] = 255

    # ---- waves and shapes on top
    def _draw(self, fb, V, a):
        from PyQt6.QtCore import QPointF, Qt
        from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF, QRadialGradient, QBrush
        w, h = fb.w, fb.h
        p = QPainter(fb.image); p.setRenderHint(QPainter.RenderHint.Antialiasing)

        def col(r, g, b, al):
            return QColor(int(_c01(r) * 255), int(_c01(g) * 255), int(_c01(b) * 255), int(_c01(al) * 255))
        # shapes (drawn first, like MilkDrop draws them under the waves)
        for k, g in sorted(self.p.shapes.items()):
            S = self.shape_state[k]
            if not float(S["enabled"]):
                continue
            for i in range(32):
                S[f"q{i + 1}"] = self.q[i]
            S.update(time=V["time"], bass=V["bass"], mid=V["mid"], treb=V["treb"], bass_att=V["bass_att"],
                     mid_att=V["mid_att"], treb_att=V["treb_att"], frame=V["frame"])
            for key, dflt in (("x", 0.5), ("y", 0.5), ("rad", 0.1), ("ang", 0.0), ("sides", 4), ("r", 1), ("g", 0), ("b", 0),
                              ("a", 1), ("r2", 0), ("g2", 1), ("b2", 0), ("a2", 0), ("border_a", 0.1), ("border_r", 1),
                              ("border_g", 1), ("border_b", 1)):
                if key not in S:
                    S[key] = g["vals"].get(key, dflt)
            self._run(g["fn"]["per_frame"], S)
            sides = max(3, min(100, int(_f(S["sides"]))))
            cx_, cy_ = _f(S["x"]) * w, (1 - _f(S["y"])) * h
            R = _f(S["rad"]) * min(w, h) * 0.7
            ang = _f(S["ang"])
            pts = QPolygonF([QPointF(cx_ + math.cos(ang + j / sides * 6.2832 + math.pi / 4) * R * w / min(w, h),
                                     cy_ + math.sin(ang + j / sides * 6.2832 + math.pi / 4) * R) for j in range(sides)])
            grad = QRadialGradient(cx_, cy_, max(1.0, R))
            grad.setColorAt(0, col(S["r"], S["g"], S["b"], S["a"])); grad.setColorAt(1, col(S["r2"], S["g2"], S["b2"], S["a2"]))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus if _f(S["additive"])
                                 else QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(col(S["border_r"], S["border_g"], S["border_b"], S["border_a"]), 2 if _f(S["thickoutline"]) else 1))
            p.setBrush(QBrush(grad)); p.drawPolygon(pts)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        # custom waves
        for k, g in sorted(self.p.waves.items()):
            W = self.wave_state[k]
            if not float(W["enabled"]):
                continue
            for i in range(32):
                W[f"q{i + 1}"] = self.q[i]
            W.update(time=V["time"], bass=V["bass"], mid=V["mid"], treb=V["treb"], bass_att=V["bass_att"],
                     mid_att=V["mid_att"], treb_att=V["treb_att"], frame=V["frame"])
            for key, dflt in (("r", 1), ("g", 1), ("b", 1), ("a", 1)):
                if key not in W:
                    W[key] = g["vals"].get(key, dflt)
            self._run(g["fn"]["per_frame"], W)
            n = max(2, min(512, int(_f(g["vals"].get("samples", 512)))))
            if _f(g["vals"].get("bspectrum", 0)):
                vals = np.interp(np.linspace(0, len(a.bars) - 1, n), np.arange(len(a.bars)), a.bars)
            else:
                vals = np.asarray(a.wave(n)) * 0.5
            sc = _f(g["vals"].get("scaling", 1.0))
            P = Vars(W)
            P.update(sample=np.linspace(0, 1, n), value1=vals * sc, value2=np.roll(vals, n // 7) * sc,
                     x=np.full(n, 0.5), y=np.full(n, 0.5))
            self._run(g["fn"]["per_point"], P)
            xs = np.broadcast_to(np.asarray(P["x"], float), (n,)); ys = np.broadcast_to(np.asarray(P["y"], float), (n,))
            c = col(np.mean(P["r"]), np.mean(P["g"]), np.mean(P["b"]), np.mean(P["a"]))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus if _f(g["vals"].get("badditive", 0))
                                 else QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(c, 2 if _f(g["vals"].get("bdrawthick", 0)) else 1))
            pts = QPolygonF([QPointF(float(x) * w, (1 - float(y)) * h) for x, y in zip(xs, ys)])
            if _f(g["vals"].get("busedots", 0)):
                for pt in pts:
                    p.drawPoint(pt)
            else:
                p.drawPolyline(pts)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        # the main waveform
        alpha = _f(V["wave_a"])
        if alpha > 0.001:
            mode = int(_f(V["wave_mode"])) % 8
            n = 128
            wv = np.asarray(a.wave(n)) * 0.5 * _f(V["wave_scale"])
            wx, wy = _f(V["wave_x"]) * w, (1 - _f(V["wave_y"])) * h
            if mode in (0, 1, 6):                               # a circle (mode 1: a spiral) around the wave centre
                ang = np.linspace(0, 2 * math.pi, n)
                r = min(w, h) * (0.25 + 0.15 * wv) * (1 + (0.3 * np.linspace(0, 1, n) if mode == 1 else 0))
                pts = QPolygonF([QPointF(wx + math.cos(t_) * r_, wy + math.sin(t_) * r_) for t_, r_ in zip(ang, r)])
            else:                                               # a line across the screen
                pts = QPolygonF([QPointF(i / (n - 1) * w, wy + v_ * h * 0.4) for i, v_ in enumerate(wv)])
            c = col(V["wave_r"], V["wave_g"], V["wave_b"], alpha)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus if _f(V["additivewave"])
                                 else QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(c, 2.5 if _f(V["wave_thick"]) else 1.5)); p.setBrush(Qt.BrushStyle.NoBrush)
            if _f(V["wave_dots"]):
                for pt in pts:
                    p.drawPoint(pt)
            elif mode in (0, 1, 6):
                p.drawPolygon(pts)
            else:
                p.drawPolyline(pts)
        p.end()


_BUILTIN = {"time", "fps", "frame", "progress", "bass", "mid", "treb", "bass_att", "mid_att", "treb_att", "meshx",
            "meshy", "aspectx", "aspecty"}


def _f(x):
    try:
        v = float(np.mean(x)) if np.ndim(x) else float(x)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) else 0.0


def _c01(x):
    return max(0.0, min(1.0, _f(x)))
