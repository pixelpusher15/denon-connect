import sys,json,re,collections,openpyxl
wb=openpyxl.load_workbook(sys.argv[1],data_only=True)
ws=wb.worksheets[1]
def val(c):
    v=ws[c].value
    return None if v is None else str(v).replace('　',' ').replace('\n',' / ').strip()
hdr={}
for col in 'ABCDEFGHIJKLMNO':
    hdr[col]=val(f'{col}6')
print('header',hdr)
MODELS={'H':'AVR-X6700H','I':'AVR-X4700H','J':'AVR-X3700H','K':'AVR-X2700H','L':'AVR-S960H'}
area=group=cmd=desc=None
recs=[];skipped=[]
fills=collections.Counter()
for r in range(7,ws.max_row+1):
    a,b,c,d,e,f,g=[val(f'{x}{r}') for x in 'ABCDEFG']
    notes=[val(f'{x}{r}') for x in 'MNO']
    notes=[n for n in notes if n]
    avail={m:val(f'{col}{r}') for col,m in MODELS.items()}
    if a: area=a
    if b: group=b
    if d: cmd=d
    if c: desc=c
    if not any([e,f,g]) and not any(avail.values()):
        if c or notes: skipped.append((r,c,notes))
        continue
    fill=ws[f'E{r}'].fill.fgColor.rgb if ws[f'E{r}'].fill and ws[f'E{r}'].fill.fill_type else None
    fills[str(fill)]+=1
    recs.append(dict(source='FY21',ref=f'row {r}',area=area,group=group,description=desc,row_label=c,command=cmd,parameter=e,command_example=f,response_example=g,availability=avail,notes=notes))
with open(sys.argv[2],'w',encoding='utf8') as o:
    for x in recs: o.write(json.dumps(x,ensure_ascii=False)+'\n')
print('records',len(recs),'skipped note rows',len(skipped))
print('distinct commands',len({x['command'] for x in recs}))
print('areas',collections.Counter(x['area'] for x in recs).most_common())
print('X3700H availability',collections.Counter(x['availability']['AVR-X3700H'] for x in recs).most_common(12))
print('fills',fills.most_common(6))
print('--- example does not start with command+param')
bad=[x for x in recs if x['command_example'] and x['command'] and not x['command_example'].replace(' ','').startswith((x['command']).replace(' ',''))]
print(len(bad)); 
for x in bad[:14]: print(' ',x['ref'],x['command'],x['parameter'],x['command_example'])
print('--- skipped sample')
for s in skipped[:8]: print(' ',s[0],str(s[1])[:70],str(s[2])[:90])
