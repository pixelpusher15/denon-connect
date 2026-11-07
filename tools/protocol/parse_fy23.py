"""Parse Denon FY23 (CY2022) AVR protocol command table (pages 5-10 of fy23.pdf) into JSONL.

Run:  python -I parse_fy23.py            (paths default to docs/specs/)
Needs only the stdlib + sibling modules pdfmini.py / pdfruns.py (own minimal PDF reader, because
this machine only has xpdf 4.00 pdftotext, which has no -bbox).

Method
  * words/glyphs with x,y from the content streams; cell borders from the thin black filled rects.
  * grid columns are fixed (verified against vertical borders on every table page).
  * rows = bands between horizontal borders that span the Parameter..Notes columns.
  * Function/COMMAND/description cells are merged cells -> value comes from the border-delimited span
    that contains the row (not from the drifting text y).
  * Model availability merged over several rows is propagated and flagged in notes.
"""
import sys, os, re, json, collections
sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import pdfmini, pdfruns

ROOT = os.path.dirname(os.path.dirname(HERE))
PDF = os.path.join(ROOT, 'docs', 'specs', 'denon-fy23-protocol.pdf')
OUT = os.path.join(ROOT, 'docs', 'specs', 'extracted', 'fy23.jsonl')
DBG = os.path.join(ROOT, 'docs', 'specs', 'extracted', 'fy23_debug.json')

COLS = [('area', 23.0, 45.0), ('group', 45.0, 77.5), ('desc', 77.5, 172.4), ('cmd', 172.4, 189.8),
        ('param', 189.8, 222.8), ('ex', 222.8, 262.6), ('resp', 262.6, 325.4),
        ('M1', 325.4, 343.1), ('M2', 343.1, 360.7), ('M3', 360.7, 378.4), ('M4', 378.4, 403.1),
        ('M5', 403.1, 418.4), ('notes', 418.4, 522.2)]
CINFO = {n: (a, b) for n, a, b in COLS}
MODELS = {'M1': 'AVR-A1H', 'M2': 'AVR-X4800H', 'M3': 'AVR-X3800H', 'M4': 'AVR-X2800H', 'M5': 'AVR-S970H'}
LEFT = ['area', 'group', 'desc', 'cmd']
PINK = (1, 0.6, 0.8)
TABLE_PAGES = [5, 6, 7, 8, 9, 10]
YSHIFT = 0.25   # text baselines of non-model columns sit up to ~0.1 below their bottom border


def col_of(x):
    for n, a, b in COLS:
        if a <= x < b:
            return n
    return None


PUA = re.compile('[-]')


def clean(t):
    return PUA.sub(lambda m: chr(ord(m.group(0)) - 0xE000 + 29), t.replace('　', ' ')).strip()


def segments(runs):
    """Glyphs in stream order -> text segments. Break on line change, backwards jump, big gap, or when a new run
    begins in a different grid column with a visible gap (touching neighbouring cells)."""
    out = []
    cur = None
    for r in runs:
        first = True
        for ch, x0, x1, yb in r['glyphs']:
            y = r['y']
            brk = False
            if cur is None:
                brk = True
            elif abs(cur['y'] - y) > 0.3:
                brk = True
            elif first:
                gap = x0 - cur['x1']
                if gap < -3.0 or gap > 2.4:
                    brk = True
                elif gap > 0.3 and col_of(x0) != col_of(cur['x0']):
                    brk = True
            if brk:
                if cur:
                    out.append(cur)
                cur = dict(y=y, x0=x0, x1=x1, text=ch, clip=r.get('clip'))
            else:
                cur['text'] += ch
                cur['x1'] = max(cur['x1'], x1)
            first = False
    if cur:
        out.append(cur)
    return out


def thin_h(rects):
    return [r for r in rects if r['rgb'] == (0, 0, 0) and r['y1'] - r['y0'] < 0.6 and r['x1'] - r['x0'] > 2]


def hlines(rects, x0, x1, minfrac):
    H = collections.defaultdict(list)
    for r in thin_h(rects):
        H[round((r['y0'] + r['y1']) / 2, 1)].append((r['x0'], r['x1']))
    out = []
    for y, iv in sorted(H.items()):
        iv.sort()
        cov = 0
        cur = None
        for a, b in iv:
            a = max(a, x0); b = min(b, x1)
            if b <= a:
                continue
            if cur and a <= cur[1] + 0.6:
                cur[1] = max(cur[1], b)
            else:
                if cur:
                    cov += cur[1] - cur[0]
                cur = [a, b]
        if cur:
            cov += cur[1] - cur[0]
        if cov / (x1 - x0) >= minfrac:
            out.append(y)
    return out


def dedupe(ys, tol=0.35):
    out = []
    for y in sorted(ys):
        if out and y - out[-1] < tol:
            continue
        out.append(y)
    return out


def span_index(lines, y):
    """index of span (lines[i], lines[i+1]] containing y; -1 if outside"""
    for i in range(len(lines) - 1):
        if lines[i] < y <= lines[i + 1]:
            return i
    return -1


def join_lines(segs, sep=' / '):
    """segs: list of (y, x0, text) -> lines clustered by y (tol 1.2), joined."""
    segs = sorted(segs, key=lambda s: (s[0], s[1]))
    lines = []
    for y, x0, t in segs:
        if lines and abs(lines[-1][0] - y) <= 1.2:
            lines[-1][1].append((x0, t))
        else:
            lines.append([y, [(x0, t)]])
    res = []
    for y, parts in lines:
        parts.sort()
        res.append((y, clean(''.join(p[1] for p in parts))))
    return res


def process_page(pdf, pn, page):
    runs, rects = pdfruns.interpret(pdf, page)
    segs = segments(runs)
    for s in segs:
        s['col'] = col_of(s['x0'])
        s['ye'] = s['y'] if (s['col'] or '').startswith('M') else s['y'] - YSHIFT
    H = thin_h(rects)
    V = [r for r in rects if r['rgb'] == (0, 0, 0) and r['x1'] - r['x0'] < 0.6 and r['y1'] - r['y0'] > 3]
    # vertical borders sanity check
    vx = collections.defaultdict(float)
    for r in V:
        vx[round((r['x0'] + r['x1']) / 2, 1)] += r['y1'] - r['y0']
    grid_x = sorted(x for x, l in vx.items() if l > 60)
    expect = sorted({a for _, a, _ in COLS} | {522.2})
    assert all(any(abs(g - e) < 0.3 for g in grid_x) for e in expect), (pn, grid_x)
    top = 107.5 if pn == 5 else min(r['y0'] for r in V if r['y1'] - r['y0'] > 20)
    bottom = max(r['y1'] for r in V if r['y1'] - r['y0'] > 20)
    if pn == 5:
        top = [y for y in hlines(rects, 190, 522, 0.3) if abs(y - 107.5) < 0.5][0]
    # rows
    rl = [y for y in hlines(rects, 190, 522, 0.3) if top - 0.3 <= y <= bottom + 0.3]
    rl = dedupe(rl + [top, bottom])
    bands = list(zip(rl, rl[1:]))
    # left-column spans
    spans = {}
    for c in LEFT + ['M1', 'M2', 'M3', 'M4', 'M5']:
        a, b = CINFO[c]
        ls = [y for y in hlines(rects, a, b, 0.8) if top - 0.3 <= y <= bottom + 0.3]
        spans[c] = dedupe(ls + [top, bottom])
    table_segs = [s for s in segs if s['col'] and top - 0.3 < s['ye'] <= bottom + 0.1]
    below = [s for s in segs if s['ye'] > bottom + 0.1 and s['y'] < 1100]
    outside = [s for s in segs if s['col'] is None and top < s['y'] <= bottom]
    # pink / grey highlight rects
    hl = [r for r in rects if r['rgb'] != (0, 0, 0) and r['rgb'] != (1, 1, 1) and r['x1'] - r['x0'] > 2
          and (r['rgb'] == PINK or r['rgb'][0] == r['rgb'][1] == r['rgb'][2] or r['rgb'] == (0.8, 1, 0.8))]
    # cell texts
    lt = collections.defaultdict(list)
    lcell = collections.defaultdict(dict)   # col -> clipkey -> cell
    cells = collections.defaultdict(lambda: collections.defaultdict(list))   # band idx -> col -> [(y,x0,text)]
    spantxt = collections.defaultdict(lambda: collections.defaultdict(list))  # col -> span idx -> [...]
    for s in table_segs:
        c = s['col']
        item = (s['ye'], s['x0'], s['text'])
        if c in spans:
            i = span_index(spans[c], s['ye'])
            if i >= 0:
                spantxt[c][i].append(item)
        if c in LEFT:
            yb = s['ye']
            cl = s.get('clip')
            if cl and (cl[3] - cl[1]) <= 12:
                yb = (cl[1] + cl[3]) / 2
            bi = span_index(rl, yb)
            if bi >= 0:
                lt[c].append((bi, s['ye'], s['x0'], s['text']))
        if c == 'desc':
            yb = s['ye']
            cl = s.get('clip')
            if cl and (cl[3] - cl[1]) <= 12:
                yb = (cl[1] + cl[3]) / 2
            i = span_index(rl, yb)
            if i >= 0:
                cells[i]['desc'].append((s['ye'], s['x0'], s['text']))
        if c not in LEFT:
            yb = s['ye']
            cl = s.get('clip')
            if cl and (cl[3] - cl[1]) <= 60 and not c.startswith('M'):
                yb = (cl[1] + cl[3]) / 2      # the cell's own clip rectangle decides the row (handles text clipped below its cell)
            i = span_index(rl, yb)
            if i >= 0:
                cells[i][c].append((yb if False else s['ye'], s['x0'], s['text']))
    chains = {}
    for c in LEFT:
        items = sorted(lt[c], key=lambda it: (it[1], it[2]))
        # merge segments on one baseline, then chain successive lines (pitch <= 4.4pt => same multi-line cell)
        lines = []
        for bi, ye, x0, t in items:
            if lines and abs(lines[-1]['ye'] - ye) <= 1.2:
                lines[-1]['parts'].append((x0, t))
                lines[-1]['bi'] = min(lines[-1]['bi'], bi)
            else:
                lines.append(dict(ye=ye, bi=bi, parts=[(x0, t)]))
        for ln in lines:
            ln['text'] = clean(''.join(t for _, t in sorted(ln['parts'])))
        ch = []
        for ln in lines:
            if ch and (ln['ye'] - ch[-1]['lines'][-1]['ye'] <= 4.4 or c == 'area') and \
                    span_index(spans[c], ln['ye']) == span_index(spans[c], ch[-1]['lines'][-1]['ye']):
                ch[-1]['lines'].append(ln)
            else:
                ch.append(dict(lines=[ln]))
        for k in ch:
            k['bi'] = k['lines'][0]['bi']
            k['text'] = ' '.join(l['text'] for l in k['lines'] if l['text'])
            k['first'] = k['lines'][0]['text']
        chains[c] = ch
    TITLE_NO = re.compile(r'^(---|--|\*|\(|※|\s)')
    dl_ = []
    for ch in chains['desc']:
        for ln in ch['lines']:
            dl_.append(ln)
    titles = [dict(bi=ln['bi'], text=ln['text']) for ln in dl_ if ln['text'] and not TITLE_NO.match(ln['text'].replace('　', ' '))]
    return dict(titles=titles, chains=chains, lt=lt, pn=pn, bands=bands, rl=rl, spans=spans, cells=cells, spantxt=spantxt, hl=hl, below=below,
                outside=outside, top=top, bottom=bottom, segs=segs, table_segs=table_segs)


CMDRE = re.compile(r'<CR>')


def build_rows(P):
    """Return list of row dicts for a page (split bands that hold >=2 command examples)."""
    rows = []
    pn = P['pn']
    for bi, (a, b) in enumerate(P['bands']):
        c = P['cells'][bi]
        exlines = join_lines(c.get('ex', []))
        anchors = [y for y, t in exlines if CMDRE.search(t)]
        # distinct anchors only
        if len(anchors) >= 2:
            bounds = [a] + [(anchors[j] + anchors[j + 1]) / 2 - 0.3 for j in range(len(anchors) - 1)] + [b + 1]
            # sub-row j: [anchor_j - 1.0, next anchor - 1.0)
            bounds = [anchors[0] - 3.0] + [y - 1.0 for y in anchors[1:]] + [b + 5]
            for j in range(len(anchors)):
                sub = collections.defaultdict(list)
                for col, items in c.items():
                    for it in items:
                        if col.startswith('M'):
                            # merged model cell sits between the rows: replicate to all
                            sub[col].append(it)
                        elif bounds[j] <= it[0] < bounds[j + 1]:
                            sub[col].append(it)
                rows.append(dict(pn=pn, a=a, b=b, cy=anchors[j] - 1.2, cells=sub, split=len(anchors), anchor=anchors[j], lo=bounds[j], hi=bounds[j + 1]))
        else:
            # model cells with 2+ separate baselines in one band => extra model-only sub-row(s) (e.g. 'Refer to VolumeCMD sheet')
            mb = collections.defaultdict(list)
            for col, items in c.items():
                if col.startswith('M'):
                    for it in items:
                        mb[col].append(it[0])
            def clus(vals, tol=1.0):
                out = []
                for v in sorted(vals):
                    if out and v - out[-1][-1] <= tol:
                        out[-1].append(v)
                    else:
                        out.append([v])
                return [sum(x) / len(x) for x in out]
            kmax = max([len(clus(v)) for v in mb.values()] or [1])
            if kmax >= 2:
                ref = max(mb.values(), key=lambda v: len(clus(v)))
                bl = clus(ref)
                bounds = [-1e9] + [b_ - 1.2 for b_ in bl[1:]] + [1e9]
                for j in range(len(bl)):
                    sub = collections.defaultdict(list)
                    for col, items in c.items():
                        for it in items:
                            y_ = it[0] - (0 if col.startswith('M') else -0.4)   # text baselines sit ~0.4 below the model baseline of the same row
                            if bounds[j] <= y_ < bounds[j + 1]:
                                sub[col].append(it)
                    rows.append(dict(pn=pn, a=a, b=b, cy=bl[j], cells=sub, split=1, anchor=None, msplit=kmax, lo=bounds[j], hi=bounds[j + 1]))
                continue
            rows.append(dict(pn=pn, a=a, b=b, cy=(a + b) / 2, cells=c, split=1, anchor=None))
    return rows


def main():
    pdf = pdfmini.PDF(PDF)
    pages = pdf.pages()
    stats = collections.OrderedDict()
    records = []
    textonly = []
    below_text = {}
    prev_chain = {}
    prev_title = {}
    for pn in TABLE_PAGES:
        P = process_page(pdf, pn, pages[pn - 1])
        below_text[pn] = [(round(s['y'], 1), round(s['x0'], 1), clean(s['text'])) for s in P['below']]
        if P['outside']:
            print('WARNING outside-grid text on page', pn, [(s['y'], s['x0'], s['text']) for s in P['outside']][:5])
        rows = build_rows(P)
        nrec = 0
        for r in rows:
            c = r['cells']
            cy = r['cy']
            notes = []
            own = {}
            for col in ('param', 'ex', 'resp', 'notes'):
                own[col] = join_lines(c.get(col, []))
            # models: own band text, else merged span text
            avail = {}
            merged = []
            for m, key in MODELS.items():
                lines = join_lines(c.get(m, []))
                if lines:
                    avail[key] = ' '.join(t for _, t in lines)
                else:
                    i = span_index(P['spans'][m], cy)
                    items = P['spantxt'][m].get(i, []) if i >= 0 else []
                    if items:
                        avail[key] = ' '.join(t for _, t in join_lines(items))
                        merged.append(key)
                    else:
                        avail[key] = None
            has_row_content = bool(own['param'] or own['ex'] or own['resp'] or
                                   any(join_lines(c.get(m, [])) for m in MODELS))
            # left merged cells
            left = {}
            left_in_band = {}
            bi_r = P['bands'].index((r['a'], r['b']))
            from_prev = {}
            chosen = {}
            for col in LEFT:
                cand = [k for k in P['chains'][col] if k['bi'] <= bi_r]
                if cand:
                    chosen[col] = max(cand, key=lambda k: k['bi'])
                    from_prev[col] = False
                else:
                    chosen[col] = prev_chain.get(col)
                    from_prev[col] = True
            for col in ('area', 'group', 'cmd'):
                left[col] = chosen[col]['text'] if chosen[col] else None
            dl = c.get('desc', [])
            if r['split'] > 1:
                dl = [it for it in dl if r['lo'] <= it[0] < r['hi']]
            lab = [t for _, t in join_lines(dl)]
            left_in_band['desc'] = lab
            if lab:
                left['desc'] = ' / '.join(lab)
                prev_title['t'] = left['desc']
            else:
                left['desc'] = prev_title.get('t')   # same convention as the FY21 dataset: last description cell above
            if not has_row_content:
                if any(left_in_band.values()) or own['notes']:
                    textonly.append((pn, round(r['a'], 1), round(r['b'], 1), left_in_band, own['notes']))
                if records and (left_in_band.get('desc') or own['notes']):
                    txt = ' / '.join(left_in_band.get('desc', []) + [t for _, t in own['notes']])
                    records[-1]['notes'].append('text-only table row directly below (no parameter/example/response/availability): ' + txt)
                # keep as a text-only row; counts in stats
                stats.setdefault((pn, 'textonly'), 0)
                stats[(pn, 'textonly')] += 1
                continue
            rec_notes = []
            exl0 = [t for _, t in own['ex']]
            probe = ''.join((exl0[0] if exl0 else '') + ' ' + (own['resp'][0][1] if own['resp'] else '')).replace(' ', '')
            if left['cmd']:
                cc = left['cmd'].replace(' ', '')
                if not probe.startswith(cc) and probe and not probe.startswith('-') and from_prev['cmd']:
                    rec_notes.append('uncertain:COMMAND cell empty in source; previous page ended with command %r which does not match this row' % left['cmd'])
                    left['cmd'] = None
            # ex lines: text up to last <CR> line is the example; remainder goes to notes
            exl = [t for _, t in own['ex']]
            ex_text = None
            if exl:
                last_cr = max([i for i, t in enumerate(exl) if CMDRE.search(t)] or [len(exl) - 1])
                ex_text = ' / '.join(exl[:last_cr + 1])
                for t in exl[last_cr + 1:]:
                    rec_notes.append('example-cell continuation: ' + t)
            resp = ' / '.join(t for _, t in own['resp']) or None
            param = ' / '.join(t for _, t in own['param']) or None
            if resp and resp.startswith('<') and resp != '<-' and len(resp) <= 2:
                rec_notes.append("uncertain:response example reads %r in the PDF (cell is a clipped, very short row); the usual value is '<-'" % resp)
            nt = [t for _, t in own['notes']]
            if nt:
                rec_notes.insert(0, ' '.join(nt))
            row_label = ' / '.join(left_in_band['desc']) or None
            if merged:
                rec_notes.append('availability from merged cell spanning several rows: ' + ','.join(merged))
            if r['split'] > 1:
                rec_notes.append('uncertain:row boundary reconstructed (no border between %d command rows in this band)' % r['split'])
            if ex_text and left['cmd'] and ex_text != '-' and not ex_text.replace(' ', '').startswith(left['cmd'].replace(' ', '')):
                rec_notes.append('doc-inconsistency: command_example does not start with the COMMAND cell value')
            # highlights
            hits = []
            cxs = {n: (a + b) / 2 for n, a, b in COLS}
            for h in P['hl']:
                if h['y0'] - 0.05 <= cy <= h['y1'] + 0.05:
                    cols = [n for n in ('desc', 'cmd', 'param', 'ex', 'resp', 'M1', 'M2', 'M3', 'M4', 'M5')
                            if h['x0'] <= cxs[n] <= h['x1']]
                    if cols:
                        kind = 'pink(new assigned code)' if h['rgb'] == PINK else ('grey' if h['rgb'][0] == h['rgb'][1] == h['rgb'][2] else 'green')
                        hits.append((kind, [MODELS.get(n, n) for n in cols]))
            for kind, cols in hits:
                rec_notes.append('fill %s on: %s' % (kind, ','.join(cols)))
            raw_all = ' '.join(t for col in ('param', 'ex', 'resp', 'notes') for _, t in [(0, x[2]) for x in c.get(col, [])])
            raw_all += ' '.join(x[2] for col in LEFT for x in P['spantxt'][col].get(span_index(P['spans'][col], cy), []))
            if PUA.search(raw_all):
                rec_notes.append('recovered-glyphs: some characters had no Unicode mapping in the PDF font and were decoded from glyph ids (GID+29=ASCII); checked visually on p7')
            if any('�' in str(v) for v in (left['desc'], param, ex_text, resp, row_label, ' '.join(nt))):
                rec_notes.append('uncertain:unmapped glyph(s) in source font (shown as U+FFFD)')
            if ex_text is None and resp is None and param is None:
                rec_notes.append('row has availability cells but no parameter/command example/response')
            anchor_y = r['anchor'] if r['anchor'] else (r['a'])
            rec = collections.OrderedDict()
            rec['source'] = 'FY23'
            rec['ref'] = 'p%d y%d' % (pn, round((r['anchor'] - 1.0 if r['anchor'] else r['a']) * 10))
            rec['area'] = left['area']
            rec['group'] = left['group']
            rec['description'] = left['desc']
            rec['row_label'] = row_label
            rec['command'] = left['cmd']
            rec['parameter'] = param
            rec['command_example'] = ex_text
            rec['response_example'] = resp
            rec['availability'] = avail
            rec['notes'] = rec_notes
            if any(v is None for v in avail.values()):
                rec['notes'].append('uncertain:no availability value for ' + ','.join(k for k, v in avail.items() if v is None))
            records.append(rec)
            nrec += 1
        stats[(pn, 'rows')] = nrec
        for col in LEFT:
            if P['chains'][col]:
                prev_chain[col] = P['chains'][col][-1]
    # unique refs
    seen = collections.Counter()
    for rec in records:
        seen[rec['ref']] += 1
        if seen[rec['ref']] > 1:
            rec['ref'] += chr(96 + seen[rec['ref']])
    with open(OUT, 'w', encoding='utf-8', newline='\n') as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    json.dump(dict(stats={'%s:%s' % k: v for k, v in stats.items()},
                   textonly=[list(map(str, t)) for t in textonly], below=below_text),
              open(DBG, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('records', len(records))
    for k, v in stats.items():
        print(k, v)
    print('text-only rows:', len(textonly))


if __name__ == '__main__':
    main()
