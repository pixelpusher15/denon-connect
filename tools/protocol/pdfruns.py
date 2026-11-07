"""Content-stream interpreter: text runs with glyph x positions, and filled rects.
Coordinates returned in top-down space of the page (y grows downward, in PDF points)."""
import re
import pdfmini
from pdfmini import Name, Op, Ref


def parse_cmap(data):
    txt = data.decode('latin1')
    m = {}
    for blk in re.findall(r'beginbfchar(.*?)endbfchar', txt, re.S):
        for a, b in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', blk):
            m[int(a, 16)] = bytes.fromhex(b).decode('utf-16-be', 'replace')
    for blk in re.findall(r'beginbfrange(.*?)endbfrange', txt, re.S):
        for a, b, rest in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]+>|\[[^\]]*\])', blk):
            a, b = int(a, 16), int(b, 16)
            if rest.startswith('['):
                for k, h in enumerate(re.findall(r'<([0-9A-Fa-f]+)>', rest)):
                    m[a + k] = bytes.fromhex(h).decode('utf-16-be', 'replace')
            else:
                c = int(rest[1:-1], 16)
                for k in range(a, b + 1):
                    m[k] = chr(c + k - a)
    return m


class Font:
    def __init__(self, pdf, ref):
        f = pdf.resolve(ref)
        self.two = f.get('Subtype') == 'Type0'
        self.cmap = {}
        tu = f.get('ToUnicode')
        if isinstance(tu, Ref):
            self.cmap = parse_cmap(pdf.stream(tu.n))
        self.w = {}
        self.dw = 1000
        if self.two:
            df = pdf.resolve(pdf.resolve(f['DescendantFonts'])[0])
            self.dw = df.get('DW', 1000)
            W = pdf.resolve(df.get('W', []))
            i = 0
            while i < len(W):
                a = W[i]
                nxt = pdf.resolve(W[i + 1])
                if isinstance(nxt, list):
                    for k, w in enumerate(nxt):
                        self.w[a + k] = w
                    i += 2
                else:
                    for k in range(a, nxt + 1):
                        self.w[k] = W[i + 2]
                    i += 3
        else:
            fc = f.get('FirstChar', 0)
            for k, w in enumerate(pdf.resolve(f.get('Widths', []))):
                self.w[fc + k] = w
            self.dw = 0

    def decode(self, s):
        """-> list of (char_text, width_1000)"""
        out = []
        if self.two:
            for i in range(0, len(s) - 1, 2):
                code = (s[i] << 8) | s[i + 1]
                ch = self.cmap.get(code)
                if ch is None:
                    # no ToUnicode entry: private-use placeholder (parser maps GID->ASCII, GID = char - 29, and flags it)
                    ch = chr(0xE000 + code) if 3 <= code <= 97 else '�'
                out.append((ch, self.w.get(code, self.dw), code))
        else:
            for b in s:
                ch = self.cmap.get(b)
                if ch is None:
                    ch = bytes([b]).decode('cp1252', 'replace')
                out.append((ch, self.w.get(b, self.dw), b))
        return out


def mmul(a, b):
    # a, b = (a,b,c,d,e,f); result = a x b (row vector convention)
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3],
            a[2] * b[0] + a[3] * b[2], a[2] * b[1] + a[3] * b[3],
            a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def page_content(pdf, page):
    c = pdf.resolve(page['Contents'])
    refs = c if isinstance(c, list) else [page['Contents']]
    return b'\n'.join(pdf.stream(r.n) for r in refs)


def interpret(pdf, page):
    res = pdf.resolve(page['Resources'])
    fonts = {k: Font(pdf, v) for k, v in pdf.resolve(res.get('Font', {})).items()}
    data = page_content(pdf, page)
    H = page['MediaBox'][3]
    runs = []   # each: dict(font,size,glyphs=[(ch,x0,x1)], y, color)
    rects = []
    toks = pdfmini.tokenize(data)
    stack = []
    ctm = (1, 0, 0, 1, 0, 0)
    gs = []
    tm = tlm = (1, 0, 0, 1, 0, 0)
    font = None; size = 1; tc = 0; tw = 0; tz = 1.0; tl = 0; ts = 0
    fill = (0, 0, 0)
    cur_path = []
    clip = None
    pend_clip = False
    operands = []

    def show(s):
        nonlocal tm
        if font is None:
            return
        gl = []
        for ch, w, code in font.decode(s):
            trm = mmul((size * tz, 0, 0, size, 0, ts), mmul(tm, ctm))
            x0 = trm[4]
            adv = (w / 1000.0 * size + tc + (tw if ch == ' ' else 0)) * tz
            gl.append((ch, x0, x0 + w / 1000.0 * trm[0], trm[5]))
            tm = mmul((1, 0, 0, 1, adv, 0), tm)
        if gl:
            runs.append(dict(font=fontname, size=abs(mmul((size, 0, 0, size, 0, 0), mmul(tm, ctm))[0]) if False else None,
                             glyphs=gl, y=H - gl[0][3], color=fill, clip=clip, fsize=size * abs(mmul(tm, ctm)[0])))

    fontname = None
    nest = []
    for t in toks:
        if isinstance(t, Op) and t in ('[', '<<'):
            nest.append([])
            continue
        if isinstance(t, Op) and t in (']', '>>'):
            done = nest.pop()
            (nest[-1] if nest else operands).append(done)
            continue
        if nest:
            nest[-1].append(t)
            continue
        if isinstance(t, Op) and t not in ('true', 'false', 'null'):
            op = str(t)
            a = operands
            if op == 'q':
                stack.append((ctm, fill, font, fontname, size, tc, tw, tz, tl, ts, clip))
            elif op == 'Q':
                if stack:
                    ctm, fill, font, fontname, size, tc, tw, tz, tl, ts, clip = stack.pop()
            elif op == 'cm':
                ctm = mmul(tuple(a[-6:]), ctm)
            elif op == 'BT':
                tm = tlm = (1, 0, 0, 1, 0, 0)
            elif op == 'Tf':
                fontname = str(a[-2]); font = fonts.get(fontname); size = a[-1]
            elif op == 'Tm':
                tm = tlm = tuple(a[-6:])
            elif op == 'Td':
                tlm = mmul((1, 0, 0, 1, a[-2], a[-1]), tlm); tm = tlm
            elif op == 'TD':
                tl = -a[-1]; tlm = mmul((1, 0, 0, 1, a[-2], a[-1]), tlm); tm = tlm
            elif op == 'T*':
                tlm = mmul((1, 0, 0, 1, 0, -tl), tlm); tm = tlm
            elif op == 'TL':
                tl = a[-1]
            elif op == 'Tc':
                tc = a[-1]
            elif op == 'Tw':
                tw = a[-1]
            elif op == 'Tz':
                tz = a[-1] / 100.0
            elif op == 'Ts':
                ts = a[-1]
            elif op == 'Tj':
                show(a[-1])
            elif op == "'":
                tlm = mmul((1, 0, 0, 1, 0, -tl), tlm); tm = tlm; show(a[-1])
            elif op == 'TJ':
                for it in a[-1]:
                    if isinstance(it, bytes):
                        show(it)
                    elif isinstance(it, (int, float)):
                        tm = mmul((1, 0, 0, 1, -it / 1000.0 * size * tz, 0), tm)
            elif op == 'rg':
                fill = tuple(a[-3:])
            elif op == 'g':
                fill = (a[-1],) * 3
            elif op == 're':
                cur_path.append(tuple(a[-4:]))
            elif op == 'W' or op == 'W*':
                pend_clip = True
            elif op in ('f', 'F', 'f*', 'B', 'B*'):
                for (x, y, w, h) in cur_path:
                    p = mmul((1, 0, 0, 1, x, y), ctm)
                    q = mmul((1, 0, 0, 1, x + w, y + h), ctm)
                    rects.append(dict(x0=min(p[4], q[4]), x1=max(p[4], q[4]),
                                      y0=H - max(p[5], q[5]), y1=H - min(p[5], q[5]), rgb=fill))
                cur_path = []
            elif op in ('n', 'S', 's', 'b', 'b*'):
                if pend_clip and cur_path:
                    x, y, w, h = cur_path[-1]
                    pp = mmul((1, 0, 0, 1, x, y), ctm); qq = mmul((1, 0, 0, 1, x + w, y + h), ctm)
                    nc = (min(pp[4], qq[4]), min(H - pp[5], H - qq[5]), max(pp[4], qq[4]), max(H - pp[5], H - qq[5]))
                    if clip:
                        nc = (max(nc[0], clip[0]), max(nc[1], clip[1]), min(nc[2], clip[2]), min(nc[3], clip[3]))
                    clip = nc
                pend_clip = False
                cur_path = []
            operands = []
        else:
            operands.append(t)
    return runs, rects
