"""Repeatable parser: Denon FY17 AV receiver RS-232C/IP command chart (PDF) -> JSONL.
Stdlib only. Run: python -I -X utf8 parse_fy17.py --pdf X.pdf --out fy17.jsonl [--meta meta.json]"""
import re, zlib, json

GAP = 0.8
REPL = chr(0xFFFD)


def load(path):
    d = open(path, 'rb').read()
    objs = {}
    for m in re.finditer(rb'(?<![\d])(\d+) 0 obj(.*?)endobj', d, re.S):
        objs[int(m.group(1))] = m.group(2)
    return objs


def stream(objs, n):
    b = objs[n]
    i = b.index(b'stream')
    s = b[i + 6:].lstrip(b'\r\n')
    s = s[:s.rindex(b'endstream')]
    return zlib.decompress(s) if b'FlateDecode' in b[:i] else s


def parse_tounicode(txt):
    txt = txt.decode('latin1')
    m = {}
    for blk in re.findall(r'beginbfchar(.*?)endbfchar', txt, re.S):
        for a, b in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', blk):
            m[int(a, 16)] = bytes.fromhex(b).decode('utf-16-be')
    for blk in re.findall(r'beginbfrange(.*?)endbfrange', txt, re.S):
        for a, b, c in re.findall(r'<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>', blk):
            a, b, c = int(a, 16), int(b, 16), int(c, 16)
            for k in range(a, b + 1):
                m[k] = chr(c + k - a)
    return m


def parse_widths(b):
    nums = [float(x) for x in re.findall(rb'[-\d.]+', b.split(b'[', 1)[1])]
    w = {}
    for i in range(0, len(nums) - 2, 3):
        for c in range(int(nums[i]), int(nums[i + 1]) + 1):
            w[c] = nums[i + 2]
    return w


TOK = re.compile(rb"\[(?:[^\]]*)\]|<[0-9A-Fa-f]*>|/[^\s/\[\]<>()]+|\([^)]*\)|[-+]?\d*\.?\d+|[A-Za-z*']+")
ARR = re.compile(rb'<([0-9A-Fa-f]*)>|(-?[0-9.]+)')


def font_table(objs, resid):
    res = objs[resid]
    fonts = {}
    for name, n in re.findall(rb'/(F\d+) (\d+) 0 R', res):
        fo = objs[int(n)]
        tu = int(re.search(rb'/ToUnicode (\d+) 0 R', fo).group(1))
        wn = int(re.search(rb'/W (\d+) 0 R', fo).group(1))
        fonts[name.decode()] = (parse_tounicode(stream(objs, tu)), parse_widths(objs[wn]))
    return fonts


def page_order(objs):
    kids = re.search(rb'/Kids \[([^\]]*)\]', objs[2]).group(1)
    return [int(x) for x in re.findall(rb'(\d+) 0 R', kids)]


def extract(path):
    objs = load(path)
    out = []
    for pn in page_order(objs):
        po = objs[pn]
        cont = [int(x) for x in re.findall(rb'(\d+) 0 R', re.search(rb'/Contents \[([^\]]*)\]', po).group(1))]
        resid = int(re.search(rb'/Resources (\d+) 0 R', po).group(1))
        fonts = font_table(objs, resid)
        data = b'\n'.join(stream(objs, c) for c in cont)
        runs, rects = [], []
        st = []
        font = None
        size = 0.0
        tm = (0.0, 0.0)
        rgb = (0.0, 0.0, 0.0)
        pts = []
        subs = []
        saved = []
        for t in TOK.findall(data):
            c0 = t[:1]
            if c0 in b'[<(/' or c0.isdigit() or c0 in b'-+.':
                st.append(t)
                continue
            op = t.decode()
            if op == 'q':
                saved.append(rgb)
            elif op == 'Q':
                rgb = saved.pop() if saved else rgb
            elif op == 'rg':
                rgb = tuple(float(x) for x in st[-3:])
            elif op == 'Tf':
                font = st[-2][1:].decode()
                size = float(st[-1])
            elif op == 'Tm':
                tm = (float(st[-2]), float(st[-1]))
            elif op in ('m', 'l'):
                pts.append((float(st[-2]), float(st[-1])))
            elif op == 'h':
                if pts:
                    subs.append(pts)
                pts = []
            elif op in ('f', 'F', 'f*'):
                if pts:
                    subs.append(pts)
                for sp in subs:
                    xs = [p[0] for p in sp]
                    ys = [p[1] for p in sp]
                    rects.append(dict(x0=min(xs), x1=max(xs), y0=min(ys), y1=max(ys), rgb=rgb))
                pts = []
                subs = []
            elif op in ('n', 'S', 's', 'B'):
                pts = []
                subs = []
            elif op in ('TJ', 'Tj'):
                cmap, wd = fonts[font]
                segs = []
                txt = ''
                adv = 0.0
                sx = tm[0]
                for h, num in ARR.findall(st[-1]):
                    if h:
                        for i in range(0, len(h), 4):
                            c = int(h[i:i + 4], 16)
                            txt += cmap.get(c, REPL)
                            adv += wd.get(c, 500) * size / 1000
                    elif num:
                        k = -float(num) * size / 1000
                        if k > GAP:
                            if txt:
                                segs.append((sx, tm[0] + adv, txt))
                            txt = ''
                            adv += k
                            sx = tm[0] + adv
                        else:
                            adv += k
                if txt:
                    segs.append((sx, tm[0] + adv, txt))
                for a, b, t2 in segs:
                    runs.append(dict(x=a, y=tm[1], x1=b, size=size, font=font, text=t2))
            if op not in ('m', 'l'):
                st = []
        out.append(dict(page=len(out) + 1, runs=runs, rects=rects))
    return out




# ---------------------------------------------------------------------------
# Table geometry
# ---------------------------------------------------------------------------
import os, sys, collections, argparse

COLS = ['area', 'group', 'desc', 'cmd', 'param', 'ex', 'resp',
        'm1', 'm2', 'm3', 'm4', 'm5', 'm6', 'm7', 'm8', 'note']
MODEL_COLS = COLS[7:15]
# Vertical border x positions. Verified against the drawn vertical rules on every
# page (see verify_vlines); the PDF is one 16-column table, not side-by-side tables.
VX = [24.5, 52.8, 94.4, 216.2, 238.6, 281.0, 331.8, 399.2, 421.9, 444.6, 467.2,
      489.9, 513.0, 536.0, 559.0, 582.1, 715.2]
BASE = 1.2          # a text baseline minus BASE must fall inside the cell that owns it
BTOL = 0.35         # boundary clustering tolerance


def col_of(x):
    for i in range(16):
        if VX[i] - 0.6 <= x < VX[i + 1] - 0.6:
            return i
    return None


def hsegs(rects):
    """Horizontal border segments (solid strokes and dotted runs)."""
    segs = []
    dots = collections.defaultdict(list)
    for r in rects:
        if tuple(r['rgb']) != (0.0, 0.0, 0.0):
            continue
        w = r['x1'] - r['x0']
        h = r['y1'] - r['y0']
        if h < 0.5 and w > 1.1:
            segs.append((r['y0'], r['x0'], r['x1']))
        elif h < 0.5 and w <= 1.1:
            dots[round(r['y0'], 2)].append((r['x0'], r['x1']))
    for y, lst in dots.items():
        lst.sort()
        cur = list(lst[0])
        for a, b in lst[1:]:
            if a - cur[1] <= 0.7:
                cur[1] = max(cur[1], b)
            else:
                segs.append((y, cur[0], cur[1]))
                cur = [a, b]
        segs.append((y, cur[0], cur[1]))
    return segs


def vlines(rects):
    xs = collections.Counter()
    for r in rects:
        if tuple(r['rgb']) != (0.0, 0.0, 0.0):
            continue
        if (r['x1'] - r['x0']) < 0.5 and (r['y1'] - r['y0']) > 20:
            xs[round(r['x0'], 1)] += r['y1'] - r['y0']
    return xs


def cluster(vals, tol):
    vals = sorted(vals)
    out = []
    for v in vals:
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(c) / len(c) for c in out]


def join_line(segs):
    """Join segments of one visual line in x order."""
    segs = sorted(segs, key=lambda s: s['x'])
    out = ''
    px1 = None
    for s in segs:
        if px1 is not None and s['x'] - px1 > 0.5 and not out.endswith(' ') and not s['text'].startswith(' '):
            out += ' '
        out += s['text']
        px1 = s['x1']
    return out


def lines_of(segs, tol=0.9):
    """Group segments into visual lines (by baseline); return list of strings."""
    segs = sorted(segs, key=lambda s: (s['y'], s['x']))
    lines = []
    for s in segs:
        if lines and abs(s['y'] - lines[-1][0]) <= tol:
            lines[-1][1].append(s)
        else:
            lines.append([s['y'], [s]])
    return [join_line(l[1]) for l in lines]


class Page:
    def __init__(self, d):
        self.no = d['page']
        self.runs = d['runs']
        self.rects = d['rects']
        for r in self.runs:
            r['col'] = col_of(r['x'])
        hs = hsegs(self.rects)
        cx = [(VX[i] + VX[i + 1]) / 2 for i in range(16)]
        self.colb = []
        for c in range(16):
            ys = [y for (y, a, b) in hs if a - 0.3 <= cx[c] <= b + 0.3]
            self.colb.append(cluster(ys, BTOL))
        self.pink = [r for r in self.rects if tuple(round(v, 2) for v in r['rgb']) == (1.0, 0.6, 0.8)]

    def cell(self, c, y):
        """(lo, hi) of the cell in column c containing y."""
        ys = self.colb[c]
        lo, hi = None, None
        for b in ys:
            if b <= y:
                lo = b
            else:
                hi = b
                break
        return lo, hi

    def segs_in(self, c, lo, hi):
        out = []
        for r in self.runs:
            if r['col'] != c:
                continue
            yy = r['y'] - BASE
            if (lo is None or yy >= lo) and (hi is None or yy < hi):
                out.append(r)
        return out


def verify_vlines(pages):
    for p in pages:
        v = vlines(p.rects)
        xs = sorted(v)
        exp = VX
        ok = len(xs) == len(exp) and all(abs(a - b) < 0.2 for a, b in zip(xs, exp))
        if not ok:
            raise SystemExit('vertical rule mismatch on page %d: %s' % (p.no, xs))


# ---------------------------------------------------------------------------
def norm_ws(s):
    return ' '.join(s.split()) if s is not None else None


def entries_for(p, c, maxgap=6.0):
    """Chain consecutive lines of column c (same cell, baseline gap <= 6.0) into entries.
    Returns list of dict(y0=first-line baseline, text, cell=(cl))."""
    segs = [r for r in p.runs if r['col'] == c]
    segs.sort(key=lambda r: (r['y'], r['x']))
    lines = []
    for s in segs:
        if lines and abs(s['y'] - lines[-1]['y']) <= 0.9:
            lines[-1]['segs'].append(s)
        else:
            lines.append({'y': s['y'], 'segs': [s]})
    for l in lines:
        l['text'] = join_line(l['segs'])
        l['cell'] = p.cell(c, l['y'] - BASE)[0]
    ents = []
    for l in lines:
        if ents and ents[-1]['cell'] == l['cell'] and l['y'] - ents[-1]['ylast'] <= maxgap:
            ents[-1]['text'] += ' ' + l['text']
            ents[-1]['ylast'] = l['y']
        else:
            ents.append({'y0': l['y'], 'ylast': l['y'], 'text': l['text'], 'cell': l['cell']})
    return ents


def build(pdf):
    pages = [Page(d) for d in extract(pdf)]
    verify_vlines(pages)

    # ---- model columns from the header block on page 1 (geometry, not assumption)
    p1 = pages[0]
    HEADER_BOTTOM = None
    for y in p1.colb[7]:
        if 112.5 <= y <= 113.5:
            HEADER_BOTTOM = y
    assert HEADER_BOTTOM, 'header bottom rule not found'
    models = []
    for ci in range(7, 15):
        hs = [r for r in p1.runs if r['col'] == ci and 105.0 < r['y'] - BASE < HEADER_BOTTOM]
        hs.sort(key=lambda r: (r['y'], r['x']))
        models.append(''.join(r['text'] for r in hs).strip())

    # ---- footer start: 'Notes: Specifications subject to change'
    footer = None
    for p in pages:
        for r in p.runs:
            if r['col'] == 2 and r['text'].startswith('Notes: Specifications subject'):
                footer = (p.no, r['y'] - BASE)
    assert footer

    records = []
    unemitted = []
    outside = []            # text segments in the body that no band contains
    cur = {0: None, 1: None, 3: None}       # column -> dict(text, page, cell)
    last_title = None
    last_label = None
    for p in pages:
        top = HEADER_BOTTOM if p.no == 1 else min(p.colb[4] + p.colb[7])
        bset = []
        for c in [4, 5, 6] + list(range(7, 15)):
            bset += [y for y in p.colb[c] if y >= top - 0.2]
        bnds = cluster(bset, BTOL)
        if p.no == footer[0]:
            fb = max(b for b in bnds if b < footer[1])
            bnds = [b for b in bnds if b <= fb]
        bands = list(zip(bnds[:-1], bnds[1:]))
        ents = {0: entries_for(p, 0, 1000.0), 1: entries_for(p, 1), 3: entries_for(p, 3)}
        # description cells: ordered lines per cell
        dlines = {}
        for r in p.runs:
            if r['col'] == 2:
                dlines.setdefault(p.cell(2, r['y'] - BASE)[0], []).append(r)
        # text in the body region not inside any band (diagnostic)
        for r in p.runs:
            yy = r['y'] - BASE
            if yy < bnds[0] or yy >= bnds[-1]:
                if p.no == 1 and yy < HEADER_BOTTOM:
                    continue
                if p.no == footer[0] and yy >= bnds[-1]:
                    continue
                outside.append((p.no, round(r['y'], 1), r['col'], r['text']))
        for (lo, hi) in bands:
            mid = (lo + hi) / 2

            def band_segs(c):
                return [r for r in p.runs if r['col'] == c and lo <= r['y'] - BASE < hi]

            def cell_segs(c):
                cl, ch = p.cell(c, mid)
                return p.segs_in(c, cl, ch)

            # carried entries (area, group, command)
            for c in (0, 1, 3):
                started = [e for e in ents[c] if lo <= e['y0'] - BASE < hi]
                cl = p.cell(c, mid)[0]
                if started:
                    cur[c] = {'text': ' / '.join(e['text'] for e in started), 'page': p.no, 'cell': cl}
                elif cur[c] is not None:
                    same = (cur[c]['page'] == p.no and cur[c]['cell'] == cl)
                    cont = (cur[c]['page'] < p.no and cl is None)
                    if same or cont:
                        cur[c]['page'] = p.no
                        cur[c]['cell'] = cl
                    else:
                        cur[c] = None
            ex = band_segs(5)
            param = band_segs(4)
            resp = band_segs(6)
            lab = band_segs(2)
            if not (ex or param or resp or lab):
                if any(band_segs(c) for c in (0, 1, 3, 15) + tuple(range(7, 15))):
                    unemitted.append((p.no, round(lo, 1), round(hi, 1)))
                continue
            notes = []
            area = cur[0]['text'] if cur[0] else None
            group = cur[1]['text'] if cur[1] else None
            command = cur[3]['text'] if cur[3] else None
            if command is None:
                notes.append('uncertain:command cell blank in source')
            if area is None:
                notes.append('uncertain:area missing')
            if group is None:
                notes.append('uncertain:group missing')
            # description
            row_label = '\n'.join(lines_of(lab)) if lab else None
            dcl = p.cell(2, mid)[0]
            cell_lines = sorted(dlines.get(dcl, []), key=lambda r: (r['y'], r['x']))
            title_here = False
            if cell_lines and dcl is not None:
                first_y = cell_lines[0]['y']
                title_here = (dcl <= first_y - BASE < dcl + 4.7)
            if row_label:
                description = row_label
                if title_here and lab and abs(min(r['y'] for r in lab) - cell_lines[0]['y']) < 0.9:
                    last_title = row_label
                last_label = row_label
            else:
                above = [r for r in cell_lines if r['y'] - BASE < lo]
                if above:
                    ly = above[-1]['y']
                    description = lines_of([r for r in above if abs(r['y'] - ly) <= 0.9])[-1]
                elif last_title:
                    description = last_title
                    notes.append('uncertain:description inherited from earlier cell')
                elif last_label:
                    description = last_label
                    notes.append('uncertain:description inherited from earlier cell')
                else:
                    description = None
                    notes.append('uncertain:description missing')
            # availability: owning cell text
            avail = {}
            miss = []
            for mi, mname in enumerate(models):
                segs = cell_segs(7 + mi)
                t = ' '.join(lines_of(segs)) if segs else None
                avail[mname] = t
                if t is None:
                    miss.append(mname)
            if len(miss) == len(models):
                notes.append('uncertain:availability cells blank in source')
            elif miss:
                notes.append('uncertain:availability blank for ' + ','.join(miss))
            nsegs = cell_segs(15)
            nlist = []
            if nsegs:
                nlist = [' / '.join(lines_of(nsegs))]
            pk = []
            for r in p.pink:
                if lo <= (r['y0'] + r['y1']) / 2 < hi or (r['y0'] <= lo + 0.3 and r['y1'] >= hi - 0.3):
                    for c in range(16):
                        ov = min(VX[c + 1], r['x1']) - max(VX[c], r['x0'])
                        if ov > 0.6 * (VX[c + 1] - VX[c]):
                            pk.append(COLS[c] if (c < 7 or c == 15) else models[c - 7])
            if pk:
                notes.append('pink(new assigned code) cells: ' + ','.join(pk))
            cmd_ex = chr(10).join(lines_of(ex)) if ex else None
            if cmd_ex is not None and cmd_ex.strip() == '(example)':
                notes.append('uncertain:command example cell holds the label "(example)", not a command')
                cmd_ex = None
            records.append({
                'source': 'FY17',
                'ref': 'p%d y%d' % (p.no, round(lo * 10)),
                'area': area,
                'group': group,
                'description': description,
                'row_label': row_label,
                'command': command,
                'parameter': '\n'.join(lines_of(param)) if param else None,
                'command_example': cmd_ex,
                'response_example': '\n'.join(lines_of(resp)) if resp else None,
                'availability': avail,
                'notes': nlist + notes,
            })
    meta = {'models': models, 'header_bottom': HEADER_BOTTOM, 'footer': footer,
            'unemitted_bands': unemitted, 'outside_text': outside}
    return pages, records, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pdf', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--meta')
    a = ap.parse_args()
    pages, records, meta = build(a.pdf)
    with open(a.out, 'w', encoding='utf-8', newline='\n') as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    if a.meta:
        json.dump(meta, open(a.meta, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('records', len(records), 'models', meta['models'], 'unemitted bands', len(meta['unemitted_bands']),
          'outside text', len(meta['outside_text']))


if __name__ == '__main__':
    main()
