"""Minimal stdlib-only PDF reader: objects, object streams, page lists.
Used by parse_fy23.py (poppler -bbox is not available on this machine: only xpdf 4.00)."""
import re, zlib

WS = b' \t\r\n\x0c\x00'


class Name(str):
    pass


class Ref:
    def __init__(s, n):
        s.n = n

    def __repr__(s):
        return 'R%d' % s.n


class Op(str):
    pass


_NAME = re.compile(rb'/([^\s()<>\[\]{}/%]*)')
_REG = re.compile(rb'[^\s()<>\[\]{}/%]+')
_NUM = re.compile(rb'[+-]?(\d+\.?\d*|\.\d+)')


def tokenize(b, pos=0):
    n = len(b)
    while True:
        while pos < n and b[pos] in WS:
            pos += 1
        if pos >= n:
            return
        c = b[pos:pos + 1]
        if c == b'%':
            while pos < n and b[pos] not in b'\r\n':
                pos += 1
            continue
        if c == b'/':
            m = _NAME.match(b, pos)
            nm = re.sub(rb'#([0-9A-Fa-f]{2})', lambda x: bytes([int(x.group(1), 16)]), m.group(1))
            yield Name(nm.decode('latin1'))
            pos = m.end()
            continue
        if c == b'(':
            depth = 1
            pos += 1
            out = bytearray()
            mp = {ord('n'): 10, ord('r'): 13, ord('t'): 9, ord('b'): 8, ord('f'): 12, 40: 40, 41: 41, 92: 92}
            while pos < n and depth:
                ch = b[pos]
                if ch == 92:
                    pos += 1
                    e = b[pos]
                    if e in mp:
                        out.append(mp[e])
                        pos += 1
                    elif 48 <= e <= 55:
                        m = re.match(rb'[0-7]{1,3}', b[pos:pos + 3])
                        out.append(int(m.group(0), 8) & 255)
                        pos += len(m.group(0))
                    elif e in (10, 13):
                        pos += 1
                        if e == 13 and pos < n and b[pos] == 10:
                            pos += 1
                    else:
                        out.append(e)
                        pos += 1
                    continue
                if ch == 40:
                    depth += 1
                elif ch == 41:
                    depth -= 1
                    if depth == 0:
                        pos += 1
                        break
                out.append(ch)
                pos += 1
            yield bytes(out)
            continue
        if c == b'<':
            if b[pos:pos + 2] == b'<<':
                yield Op('<<')
                pos += 2
                continue
            e = b.index(b'>', pos)
            h = re.sub(rb'\s', b'', b[pos + 1:e])
            if len(h) % 2:
                h += b'0'
            yield bytes.fromhex(h.decode())
            pos = e + 1
            continue
        if c == b'>':
            if b[pos:pos + 2] == b'>>':
                yield Op('>>')
                pos += 2
                continue
            pos += 1
            continue
        if c in b'[]':
            yield Op(c.decode())
            pos += 1
            continue
        if c in b'{}':
            pos += 1
            continue
        m = _REG.match(b, pos)
        t = m.group(0)
        pos = m.end()
        if _NUM.fullmatch(t):
            yield (float(t) if b'.' in t else int(t))
        else:
            yield Op(t.decode('latin1'))


def parse_values(toks):
    toks = list(toks)
    i = 0

    def val():
        nonlocal i
        t = toks[i]
        i += 1
        if isinstance(t, Op):
            if t == '<<':
                d = {}
                while not (isinstance(toks[i], Op) and toks[i] == '>>'):
                    k = toks[i]
                    i += 1
                    d[str(k)] = val()
                i += 1
                return d
            if t == '[':
                l = []
                while not (isinstance(toks[i], Op) and toks[i] == ']'):
                    l.append(val())
                i += 1
                return l
            if t in ('true', 'false'):
                return t == 'true'
            if t == 'null':
                return None
            return t
        if (isinstance(t, int) and i + 1 < len(toks) and isinstance(toks[i], int)
                and isinstance(toks[i + 1], Op) and toks[i + 1] == 'R'):
            r = Ref(t)
            i += 2
            return r
        return t

    out = []
    while i < len(toks):
        out.append(val())
    return out


class PDF:
    def __init__(self, path):
        self.d = open(path, 'rb').read()
        self.objs = {}
        self.streams = {}
        self._scan()

    def _scan(self):
        d = self.d
        starts = [(int(m.group(1)), m.end()) for m in re.finditer(rb'(?<![\d])(\d+) (\d+) obj\b', d)]
        for num, start in starts:
            sm = re.compile(rb'stream\r?\n').search(d, start)
            em = re.compile(rb'endobj').search(d, start)
            if sm and em and sm.start() < em.start():
                val = parse_values(tokenize(d[start:sm.start()]))[0]
                ln = val.get('Length') if isinstance(val, dict) else None
                s0 = sm.end()
                if isinstance(ln, int) and d[s0 + ln:s0 + ln + 20].lstrip(WS).startswith(b'endstream'):
                    raw = d[s0:s0 + ln]
                else:
                    raw = d[s0:d.index(b'endstream', s0)]
                self.objs[num] = val
                self.streams[num] = raw
            elif em:
                try:
                    vals = parse_values(tokenize(d[start:em.start()]))
                    self.objs[num] = vals[0] if vals else None
                except Exception:
                    pass
        for num in list(self.objs):
            o = self.objs[num]
            if isinstance(o, dict) and o.get('Type') == 'ObjStm' and num in self.streams:
                data = self.stream(num)
                nobj, first = o['N'], o['First']
                hdr = list(tokenize(data[:first]))
                for k in range(nobj):
                    on, off = hdr[2 * k], hdr[2 * k + 1]
                    end = hdr[2 * k + 3] if k + 1 < nobj else len(data) - first
                    try:
                        self.objs[on] = parse_values(tokenize(data[first + off:first + end]))[0]
                    except Exception:
                        pass

    def resolve(self, v):
        while isinstance(v, Ref):
            v = self.objs.get(v.n)
        return v

    def stream(self, num):
        raw = self.streams[num]
        f = self.resolve(self.objs[num].get('Filter'))
        if f is None:
            return raw
        for x in (f if isinstance(f, list) else [f]):
            if x == 'FlateDecode':
                raw = zlib.decompress(raw)
            else:
                raise ValueError('unsupported filter ' + str(x))
        return raw

    def pages(self):
        root = None
        for n, o in self.objs.items():
            if isinstance(o, dict) and o.get('Type') == 'Catalog':
                root = o
        out = []

        def walk(node, inh):
            node = self.resolve(node)
            inh = dict(inh)
            for k in ('Resources', 'MediaBox'):
                if k in node:
                    inh[k] = node[k]
            if node.get('Type') == 'Pages':
                for k in node['Kids']:
                    walk(k, inh)
            else:
                p = dict(inh)
                p.update(node)
                out.append(p)

        walk(root['Pages'], {})
        return out
