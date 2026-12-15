#!/usr/bin/env python3
"""ARCHIVED PROTOTYPE (SA-15 hygiene, 15-Dec-2026) -- do not use for new work.

This was the original one-minute renderer; it scrapes numbers back out of
rendered HTML with BeautifulSoup. It is superseded by:
  * report_priority_layer.py  -- renders natively from markdown, and
  * report_view_model.py      -- typed ViewModel from the interval JSON.
Kept only so the sample HTML files in this directory stay reproducible.
SuTrAna one-minute report renderer. Usage: render_report.py [--context N] out_dir a.html b.html ...  (files in time order)
Each file is compared with the one before it. The first N files (default 1) are context only: they feed prior-close and entry-time lookups. Same layout for Opening / Live / Close."""
import re,sys,html,datetime
from bs4 import BeautifulSoup,NavigableString,Comment
N=lambda s:re.sub(r'\s+',' ',s).strip()
def num(s):
    m=re.search(r'-?[\d,]+(?:\.\d+)?',str(s).replace('₹','').replace('−','-'));return float(m.group().replace(',','')) if m else 0.0
def inr(v,d=0):return('+' if v>=0 else '−')+'₹'+f"{abs(v):,.{d}f}"
def pc(v,d=1):return('+' if v>=0 else '−')+f"{abs(v):.{d}f}%"
E=html.escape
def parse(f):
    s=BeautifulSoup(open(f,encoding='utf-8').read(),'html.parser')
    for t in s(['style','script','link','meta']):t.decompose()
    T=N(s.get_text(' '));D={'T':T,'tab':{}}
    for tb in s.find_all('table'):
        rows=[[N(c.get_text(' ')) for c in r.find_all(['td','th'])] for r in tb.find_all('tr')]
        rows=[r for r in rows if r and len(r)>=3]
        if rows and len(rows[0][0])<30:D['tab'].setdefault((rows[0][0],rows[0][1]),rows[1:])
    g=lambda k,n=45:num(T[T.find(k)+len(k):][:n]) if k in T else 0.0
    m=re.search(r'(\d\d:\d\d [AP]M): Interval #(\d+) / (\d+)',T);D['time'],D['n'],D['of']=m.group(1),int(m.group(2)),int(m.group(3))
    D['date']=re.search(r'Trading Session: (\w+, [\w-]+)',T).group(1)
    dd=datetime.datetime.strptime(re.search(r'\d\d-[A-Za-z]+-\d{4}',D['date']).group(),'%d-%B-%Y').date();D['dd']=dd.strftime('%d-%b');tt=D['time'];D['dt']=(dd,(int(tt[:2])%12+(12 if 'PM' in tt else 0))*60+int(tt[3:5]))
    for k,key in(('nifty','NIFTY 50 CASH SPOT'),('bank','BANK NIFTY CASH SPOT')):
        m=re.search(key+r' ₹([\d,.]+) ([+-][\d.,]+) pts \(([+-][\d.]+)%\)',T);D[k]=(num(m.group(1)),float(m.group(3)))
    D['flash']=N(re.search(r'LOCKSCREEN PUSH\) (.*?) \| \[',T).group(1))
    D['net'],D['roi'],D['cap'],D['gross'],D['tax']=g('Aggregate Post-Tax Net Take-Home:'),g('Blended Net ROI:',20),g('Total Portfolio Capital Deployed:'),g('Aggregate Gross Profit:'),g('Aggregate Statutory Tax Provision:')
    D['pil']=num(re.search(r'Combined Index Pillars:.*?Net Take-Home: ([+\-]?₹?[\d,.]+)',T).group(1))
    D['sw']=num(re.search(r'Combined Equity Swings:.*?Net Take-Home: ([+\-]?₹?[\d,.]+)',T).group(1))
    D['fno'],D['fno_open'],D['fno_real']=g('Session F&O Net Take-Home:'),g('Active MTM Net:'),g('Realized Closed Net:')
    D['dn'],D['theta'],D['sl1'],D['vix'],D['vixp'],D['mv']=g('₹-Notional Delta:'),g('Expected Theta Velocity:'),g('Tier-1'),g('India VIX:',12),g('VIX Percentile (252d):',10),g('7D Expected Move:',12)
    m=re.search(r'Composite Directional Score: ([+-][\d.]+) / 100 Regime: (\w+)',T);D['score'],D['regime']=(float(m.group(1)),m.group(2)) if m else(0,'n/a')
    m=re.search(r'PRE-OPEN RECONCILIATION (\w+) \(CSS (\d+)%\) Error: ([+\-\d.]+) pts',T);D['pre']=m.groups() if m else None
    D['floor']={a:(num(b),float(c)) for a,b,c in re.findall(r'([A-Z&]+) \[(?:SWING|HEAVYWEIGHT)\] — Spot: ₹[\d,.]+ \| Safe Floor: ₹([\d,.]+) \(Cushion: [+\d.]+% \| Buffer: ₹([\d,.]+)',T)}
    tb=D['tab'];pick=lambda a,b:next((v for (x,y),v in tb.items() if x==a and y.startswith(b)),[])
    D['opt']=[r for r in pick('Contract / Pair','Expiry') if not r[0].startswith('TOTAL')]
    D['closed']=[r for r in pick('Closed Contract','Expiry') if not r[0].startswith('SESSION')]
    D['pill']=[r for r in pick('Heavyweight','Weight') if not r[0].startswith('TOTAL')]
    D['swg']=[r for r in pick('Ticker','Callout') if not r[0].startswith('TOTAL')]
    D['mat']={r[0]:r for r in pick('Ticker','Type')}
    D['act']=pick('Instrument','Action');D['paper']=pick('Contract','Horizon')
    D['stress']={r[0].replace('−','-'):num(r[1]) for r in pick('Scenario','Est.')}
    tot=lambda rows:next((r for r in rows if r[0].startswith(('TOTAL','SESSION'))),None)
    D['pt'],D['st'],D['ot'],D['ct']=tot(pick('Heavyweight','Weight')),tot(pick('Ticker','Callout')),tot(pick('Contract / Pair','Expiry')),tot(pick('Closed Contract','Expiry'))
    D['greek']={r[0]:r for r in pick('Contract','Strike') if not r[0].startswith('TOTAL')}
    D['spct']={r[0].replace('−','-'):r[2] for r in pick('Scenario','Est.')}
    rg=lambda pat,fl=0:(lambda m:m.groups() if m else None)(re.search(pat,T,fl))
    D['dirs']=[]
    i=T.find('Strike Migration Directives');seg=T[i:T.find('Quantitative Directional',i)] if i>=0 else ''
    for m in re.finditer(r'(?:🎯|⚠️) ((?:Bank )?Nifty [\d,]+ (?:CE|PE)) \[(\w+)\]\s*:\s*(.*?)\s*Action:\s*(.*?)(?= (?:🎯|⚠️) |$)',seg):D['dirs'].append(m.groups())
    D['tech']=re.findall(r'🧭 (Nifty 50|Bank Nifty): (.*?\)) \| Skew: (\w+)',T)
    D['x']=dict(breadth=rg(r'Breadth: (\d+)🟢 (\d+)🔴 \| Top: ([\w&]+) \(([+-][\d.]+)%\)'),mix=rg(r'(\d+) Entry • (\d+) Accum (\d+) Hold • (\d+) Trim/Exit (\d+) Agg • (\d+) Cons • (\d+) Safe'),cor=rg(r'INTRADAY TREND & CORRIDOR (.*?) Corridor: ([\d,]+ – [\d,]+) • RSI ([\d.]+)'),
     der=rg(r'Basis: ([+-][\d.]+) pts \(([+-][\d.]+)%\) PCR: ([\d.]+) • GEX: (\w+)'),fib=rg(r'Fibonacci Dynamic Thresholds: (.*?) • Vol Elasticity: ([\d.]+x)'),th=rg(r'Theta Velocity Audit: Interval Decay: ([+-][\d.]+)% .*?Verdict: (\w+)'),
     wall=rg(r'Converted Base: ₹([\d,]+) \| Put Wall: ₹([\d,]+) \| Overhead Call Wall: ₹([\d,]+)'),brent=rg(r'Brent Crude Oil: (\$[\d.]+ / bbl \(\w+\))'),us10=rg(r'US 10-Yr Treasury Yield: ([\d.]+% \(\w+\))'),dxy=rg(r'US Dollar Index \(DXY\): ([\d.]+ \(\w+\))'),
     setl=rg(r'(NIFTY \(\d{4}-\d\d-\d\d\)): Basis: (\w+) \| Status: (\w+)'),feed=rg(r'Feed Status: (\w+) \(([^)]*)\) \| Spot Status: (.*?) India VIX'),ivf=rg(r'IV Fallback/No-Data Legs: (\d+)'),warn=rg(r'Contract / Lot Warnings: (.*?) Historical'),slo=rg(r'Historical Data SLO : (\d+) daily bars \| 30d Missing: ([\d.]+)%'),
     heal=rg(r'OTM Width Scale: ([\d.]+x) \| Escalation Override: (\w+)'),score=rg(r'Forecast Scorecard: (n=\d+)'),pring=rg(r'Pring Special K[^:]*: ([+-][\d.]+)% \| Regime: (\w+)'))
    D['soup']=s
    return D
LEG={}
def track(D):
    for r in D['opt']:LEG.setdefault((r[0],r[1]),{'ent':r[2],'obs':[]})['obs'].append((D['dt'],num(r[5].split('→')[1]),D['time']))
def base(key,D,entry):
    e=LEG.get(key)
    if not e:return None
    ob=[o for o in e['obs'] if o[0]<=D['dt']];prev=[o for o in ob if o[0][0]<D['dt'][0]]
    if prev:return prev[-1][1],'vs prior close'
    if e['ent'].startswith(D['dd']):return entry,'since entry'
    return (ob[0][1],'vs '+ob[0][2]) if ob else None
dec=lambda b,x:(b-x)/b*100 if b else 0.0
def cat(x):
    x=x.upper();return 'HARVEST' if 'HARVEST' in x else 'EXIT' if 'EXIT' in x else 'DEFEND' if any(k in x for k in('TRIM','WATCH','⚠')) else 'HOLD'
def holdings(D):
    H=[]
    for r in D['pill']:H.append(dict(t=r[0],g='Pillar',ret=num(r[6]),cap=num(r[7]),gross=num(r[8]),net=num(r[10]),led=r[13],days=int(num(r[3])),sub=f"Pillar · {r[1]} wt · floor {r[11]}"))
    for r in D['swg']:H.append(dict(t=r[0],g='Swing',ret=(num(r[6])/num(r[5])-1)*100,cap=num(r[3]),gross=num(r[9]),net=num(r[11]),led=r[13],days=int(num(r[2])),sub=f"Swing · {r[5]} → {r[6]} · target {r[7].split(' ')[0]}"))
    for h in H:
        m=D['mat'].get(h['t']);h.update(prog=num(m[4]) if m else 0,cush=num(m[3]) if m else 0,score=num(m[5]) if m else 0,dirv=m[6] if m else 'HOLD',why=m[7] if m else '',bucket=m[8] if m else '')
        h['mv']=h['cap']+h['gross']
    return H
def build(D,P,H):
    Q,F=[],[];ex={x[0]:x[1] for x in D['act'] if x[1].upper() in('EXIT','TRIM')}
    watch=[]
    for h in H:
        c=cat(h['dirv']);fl=D['floor'].get(h['t']);u=h['dirv'].upper()
        if c=='HARVEST':Q.append((1,'Harvest half',h['t'],f"{h['prog']:.0f}% of target met. Sell 50%, trail a stop under the rest. Locks about {inr(h['net']/2)} net.",0,'a'))
        elif c=='DEFEND' and 'TRIM' in u:Q.append((2,'Trim / stop',h['t'],f"{h['cush']:.1f}% above its floor"+(f" of ₹{fl[0]:,.2f} (₹{fl[1]:,.2f} buffer)" if fl else '')+'. Exit on breach.',0,'x'))
        elif c=='DEFEND':watch.append(f"{h['t']} {h['cush']:.1f}%")
        c2={cat(h['led']),cat(h['dirv'])}|({cat(ex[h['t']])} if h['t'] in ex else set())
        if len(c2-{'DEFEND'})>1 and c2!={'HOLD','DEFEND'}:F.append(f"{h['t']} carries three labels: ledger “{h['led']}”, directive “{h['dirv'].replace('🎯 ','')}”, push alert “{ex.get(h['t'],'none')}”. Treat the directive as the source of truth until the engine is fixed.")
    if watch:Q.append((4,'Watch',', '.join(watch),'Within 5% of safe floors. No action unless one breaks.',0,'w'))
    hold=[]
    for r in D['opt']:
        m=re.search(r'[A-Z][A-Z_]{3,}',r[11]);st=m.group() if m else '';nm=r[0];tg=re.search(r'Roll if (.*?)\)',r[11]);tg=tg.group(1) if tg else ''
        if 'HARVEST' in st:Q.append((1,'Harvest',nm,f"{r[7]} of premium captured. Book it and roll closer.",0,'a'))
        elif 'DEFENSE' in st or st.startswith('ROLL'):Q.append((3,'Defend',nm,'Under pressure. Roll if '+tg+'.',0,'w'))
        else:hold.append(f"{nm} ({'≤' if 'Spot ≤' in r[11] else '≥'}₹{re.search(r'₹([\d,]+) /',r[11]).group(1) if re.search(r'₹([\d,]+) /',r[11]) else '?'})")
    seen={}
    for nm,tag,why,act in D['dirs']:
        k=(1,'Harvest','a') if 'HARVEST' in tag else (3,'Defend','w');i=next((j for j,q in enumerate(Q) if q[2]==nm),None);act=N(act)
        if i is None:Q.append((k[0],k[1],nm,act,0,k[2]))
        else:Q[i]=(Q[i][0],Q[i][1],nm,Q[i][3]+' Engine: '+act,0,Q[i][5])
        t=re.findall(r'(?:BANK)?NIFTY ([\d,]+) (CE|PE)',act.upper())
        if t:
            cur=re.search(r'([\d,]+) (CE|PE)$',nm);tg=t[-1][0]+' '+t[-1][1];seen.setdefault(nm,set()).add(tg)
            if cur and cur.group(0)==tg:F.append(f"{nm}: the engine’s roll target is the same strike it already holds ({tg}).")
    for nm,v in seen.items():
        if len(v)>1:F.append(f"{nm}: the engine gives different roll targets in one report ({' vs '.join(sorted(v))}).")
    if hold:Q.append((5,'Hold',f"{len(hold)} option leg{'s' if len(hold)!=1 else ''}",'No roll needed. Roll triggers: '+', '.join(hold)+'.',sum(num(x[4]) for x in D['act'] if x[1]=='HOLD' and 'Nifty' in x[0]),'h'))
    add=sorted([h for h in H if cat(h['dirv'])=='HOLD' and 'ACCUM' in h['dirv'].upper()],key=lambda h:-h['score'])
    if add:Q.append((6,'Optional add',f"{len(add)} names in accumulation zone",'Strongest: '+', '.join(f"{h['t']} {h['score']:+.1f}" for h in add[:3])+'. Engine rates them aggressive-risk, so size small.',0,'a'))
    for h in H:
        if 'ACCUM' in h['dirv'].upper() and 0<h['cush']<5:F.append(f"{h['t']} is rated an add but sits only {h['cush']:.1f}% above its safe floor. Add and stop signals disagree.")
    Q.sort(key=lambda q:q[0])
    for r in D['paper']:
        m=re.search(r'(Bank Nifty|Nifty) ([\d,]+) (CE|PE) \((\d{4})-(\d\d)-(\d\d)\)',r[0])
        if not m:continue
        for o in D['opt']:
            if o[0]==f"{m[1]} {m[2]} {m[3]}" and o[1].startswith(m[6]):
                a,b=num(r[5].split('→')[1]),num(o[5].split('→')[1])
                if b>2*a:F.append(f"{o[0]} ({o[1]}) is quoted at ₹{b:,.2f} in the live book but ₹{a:,.2f} in the paper tracker at the same time. The live leg probably carries the monthly quote, which would overstate premium and theta.")
    if D['vixp']==0:F.append('India VIX percentile reads 0.0% and VRP/term slope have no data, so vol context is unavailable.')
    if '+₹0/day' in D['T'] and D['theta']>0:F.append(f"Header KPI shows theta ₹0/day; the Greeks table shows {inr(D['theta'])}/day.")
    if D['n']>D['of']:F.append(f"Interval counter reads {D['n']}/{D['of']}.")
    if P and P['date']!=D['date'] and P['fno_real']<0:F.append(f"New session: the F&O ledger reset, so yesterday’s {inr(P['fno_real'])} realized loss no longer sits in the total. A month-to-date F&O line would keep it visible.")
    return Q,F
CSS="""
:root{--bg:#eceff3;--card:#fff;--ink:#121a24;--mut:#5b6776;--line:#dde2e9;--gain:#0b7a5c;--gbg:#dff3ec;--loss:#b93a28;--lbg:#fbe6e1;--warn:#9a5b00;--wbg:#fdf0d6;--acc:#2f3fbf;--abg:#e6e9fb;box-sizing:border-box;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}
@media(prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0e131a;--card:#171e28;--ink:#e8edf3;--mut:#93a0b0;--line:#283241;--gain:#4cc9a0;--gbg:#12362c;--loss:#f08a78;--lbg:#3b1c17;--warn:#f0b350;--wbg:#3a2c10;--acc:#9aa6ff;--abg:#222a55}}
:root[data-theme="dark"]{--bg:#0e131a;--card:#171e28;--ink:#e8edf3;--mut:#93a0b0;--line:#283241;--gain:#4cc9a0;--gbg:#12362c;--loss:#f08a78;--lbg:#3b1c17;--warn:#f0b350;--wbg:#3a2c10;--acc:#9aa6ff;--abg:#222a55}
html{scroll-padding-top:env(safe-area-inset-top,0px)}*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:500 15px/1.45 Manrope,-apple-system,"Segoe UI",Roboto,sans-serif;font-variant-numeric:tabular-nums}
main{max-width:780px;margin:0 auto;padding:16px 14px 40px;display:flex;flex-direction:column;gap:14px}
.card,details{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px}details{padding:4px 18px}
h2{margin:0 0 12px;font-size:15px;font-weight:700}h3{margin:14px 0 6px;font-size:13px}
.sub{color:var(--mut);font-size:13px}.top{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;font-size:13px;color:var(--mut)}.top b{color:var(--ink)}
.v{display:inline-block;padding:5px 12px;border-radius:99px;font-weight:800;font-size:13px;background:var(--gbg);color:var(--gain)}.v.w{background:var(--wbg);color:var(--warn)}
.hero h1{margin:12px 0 2px;font-size:clamp(34px,9vw,52px);line-height:1;font-weight:800;letter-spacing:-1.5px}
.pg{color:var(--gain)}.ng{color:var(--loss)}
.s{display:grid;grid-template-columns:96px 1fr auto;gap:10px;align-items:center;margin-top:12px}.s span{font-weight:700;font-size:13px}.s small{display:block;color:var(--mut);font-weight:500;font-size:11.5px}
.tr{height:10px;background:var(--bg);border-radius:6px;overflow:hidden;position:relative}.br{height:100%;background:var(--gain);border-radius:6px}.n .br{background:var(--loss)}
.dl{display:flex;gap:8px;flex-wrap:wrap;margin-top:16px}.dl div{flex:1;min-width:110px;background:var(--bg);border-radius:10px;padding:8px 10px;font-size:12px;color:var(--mut)}.dl b{display:block;font-size:15px}
.act{display:grid;grid-template-columns:104px 1fr;gap:4px 12px;padding:13px 0;border-top:1px solid var(--line)}.act:first-of-type{border-top:0;padding-top:2px}
.chip{align-self:start;text-align:center;padding:4px 8px;border-radius:8px;font-size:12px;font-weight:800;white-space:nowrap}
.c-x{background:var(--lbg);color:var(--loss)}.c-h{background:var(--abg);color:var(--acc)}.c-w{background:var(--wbg);color:var(--warn)}.c-a{background:var(--gbg);color:var(--gain)}
.act p{margin:2px 0 0;font-size:13.5px;color:var(--mut)}
.fl{margin-top:12px;padding:11px 14px;border-radius:10px;background:var(--wbg);border-left:4px solid var(--warn);font-size:13px}.fl p{margin:0 0 6px}.fl p:last-child{margin:0}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}.kv b{display:block;font-size:19px;letter-spacing:-.3px}.kv span{font-size:12.5px;color:var(--mut)}
.lad{margin:14px 0 4px}.lad .tr{height:12px}.lad i{position:absolute;top:-3px;width:4px;height:18px;background:var(--ink);border-radius:2px}.lad .ends{display:flex;justify-content:space-between;font-size:12px;color:var(--mut);margin-top:4px}
.tw{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:12.5px}th{text-align:left;color:var(--mut);font-weight:600;padding:6px 10px 6px 0;border-bottom:1px solid var(--line);white-space:nowrap}td small{display:block;font-size:11px;color:var(--mut);font-weight:500}td{vertical-align:top;padding:7px 10px 7px 0;border-bottom:1px solid var(--line);white-space:nowrap}.r{text-align:right}tr.hi td{background:var(--wbg)}
.kv2{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px 18px}.kv2 span{display:block;font-size:12px;color:var(--mut)}.kv2 b{font-size:13.5px;font-weight:600}.tot td{font-weight:800}details.sec{margin-top:0;padding:2px 16px}.sec p{margin:7px 0;font-size:13px}.sec summary{font-size:14px}.pill{padding:2px 8px;border-radius:6px;font-weight:700;font-size:11.5px}summary{cursor:pointer;padding:14px 0;font-weight:700}.foot{font-size:11.5px;color:var(--mut);line-height:1.5}
@media(max-width:480px){.s{grid-template-columns:80px 1fr auto}.act{grid-template-columns:92px 1fr}}
"""
BLK={'div','p','ul','ol','li','table','tr','td','th','tbody','thead','details','blockquote','h1','h2','h3','h4','section'}
def walk(el,out):
    buf=[]
    def fl():
        t=N(' '.join(buf));buf.clear()
        if t:out.append(('p',t))
    for c in el.children:
        if isinstance(c,Comment):continue
        if isinstance(c,NavigableString):buf.append(str(c));continue
        n=c.name
        if n in('style','script','summary'):continue
        if n=='svg':fl();out.append(('p','Chart: '+N(c.get_text(' '))));continue
        if n=='table' and 'tbl' in (c.get('class') or []):fl();out.append(('t',c));continue
        if n in BLK:fl();walk(c,out)
        else:buf.append(c.get_text(' '))
    fl()
NUM=re.compile(r'[+\-−]?₹?[+\-−]?[\d,]+(?:\.\d+)?(?:%|σ| pts)?')
def lab(t):
    o=[]
    for sg in t.split(' | '):
        m=re.match(r'^([^:]{3,60}?):(?!\d)\s',sg+' ')
        o.append(f"<b>{E(m.group(1))}:</b> {E(sg[m.end(1)+1:].strip())}" if m else E(sg))
    return ' | '.join(o)
def tbl(t):
    rows=[[N(c.get_text(' ')) for c in r.find_all(['td','th'])] for r in t.find_all('tr')];rows=[r for r in rows if r]
    h=''.join(f"<th>{E(c)}</th>" for c in rows[0])
    b=''.join(f"<tr class='{'tot' if r[0].startswith(('TOTAL','SESSION','PAPER HORIZON')) else ''}'>"+''.join(f"<td class='{'r' if NUM.fullmatch(c) else ''}'>{E(c)}</td>" for c in r)+"</tr>" for r in rows[1:])
    return f"<div class='tw'><table><tr>{h}</tr>{b}</table></div>"
def full(D):
    td=D['soup'].select_one('table.email-card').find('td');secs=[];pre=[];post=[];seen=False;cnt=[0]
    def rb(o):
        h=''
        for k,v in o:
            if k=='t':cnt[0]+=1;h+=tbl(v)
            else:h+=f"<p>{lab(v)}</p>"
        return h
    for c in td.children:
        if not getattr(c,'name',None):continue
        o=[]
        if c.name=='details':
            seen=True;walk(c,o)
            title=re.sub(r'CANONICAL AUDIT|\(▶ Click to expand\)|\(▼ Click to collapse\)|\(Click to expand[^)]*\)','',N(c.summary.get_text(' '))).strip() if c.summary else 'Section'
            secs.append((title,rb(o)))
        else:
            if c.name=='table' and 'tbl' in (c.get('class') or []):o.append(('t',c))
            else:walk(c,o)
            (post if seen else pre).extend(o)
    items=[('Header, KPIs and forecasting desk',rb(pre))]+secs+[('Footer and disclaimers',rb(post))]
    return ''.join(f"<details class='sec'><summary>{E(t)}</summary>{h}</details>" for t,h in items),len(items),cnt[0]
def render(D,P,out):
    H=holdings(D);Q,F=build(D,P,H);hh,mm=D['time'].split(':');mn=int(hh)%12*60+int(mm[:2])+(720 if 'PM' in D['time'] else 0)
    kind='Opening' if mn<=9*60+25 else 'Close' if mn>=15*60+30 else 'Live'
    urgent=[q for q in Q if q[0]<=4];tone='' if not urgent else ' w'
    vt=(f"{len(urgent)} action{'s' if len(urgent)>1 else ''} needed" if urgent else 'No trades to place')+(f" · {len(F)} data flag{'s' if len(F)>1 else ''}" if F else '')
    mx=max(abs(D['pil']),abs(D['sw']),abs(D['fno']),1)
    def sl(l,sub,v):return f"<div class='s{' n' if v<0 else ''}'><span>{l}<small>{sub}</small></span><div class='tr'><div class='br' style='width:{abs(v)/mx*100:.0f}%'></div></div><b class='{'ng' if v<0 else 'pg'}'>{inr(v)}</b></div>"
    pdelta=lambda k:inr(D[k]-P[k]) if P else '–'
    since=f"Since {'yesterday’s close' if P and P['date']!=D['date'] else P['time'] if P else 'start'}"
    mvE=sum(h['mv'] for h in H);bank=sum(h['mv'] for h in H if h['t'] in('HDFCBANK','ICICIBANK','AXISBANK','KOTAKBANK','SBIN'))
    s2,s_2=D['stress'].get('Spot -2%',0),D['stress'].get('Spot +2%',0)
    def ladder(nm,key):
        L=[r for r in D['opt'] if r[0].startswith(nm) and (nm!='Nifty' or not r[0].startswith('Bank'))]
        mt=lambda r,c:re.search(r'Spot '+c+r' ₹([\d,]+)',r[11])
        lo=[num(mt(r,'≤').group(1)) for r in L if mt(r,'≤')];hi=[num(mt(r,'≥').group(1)) for r in L if mt(r,'≥')]
        if not lo or not hi or min(hi)<=max(lo):return ''
        a,b,sp=max(lo),min(hi),D[key][0];p=min(100,max(0,(sp-a)/(b-a)*100))
        return f"<div class='lad'><b style='font-size:13px'>{nm}: {sp:,.0f}</b> <span class='sub'>{(sp/a-1)*100:.1f}% above put trigger · {(b/sp-1)*100:.1f}% below call trigger</span><div class='tr'><i style='left:calc({p:.0f}% - 2px)'></i></div><div class='ends'><span>roll put ≤ {a:,.0f}</span><span>roll call ≥ {b:,.0f}</span></div></div>"
    ch={'HARVEST':('Harvest ½','c-a'),'DEFEND':('Trim','c-x'),'EXIT':('Exit','c-x')}
    pt,st_,ot,ct=D['pt'],D['st'],D['ot'],D['ct']
    og=(num(ot[8]) if ot else 0)+(num(ct[4]) if ct else 0);ox=(num(ot[9]) if ot else 0)+(num(ct[5]) if ct else 0);om=num(ot[3]) if ot else 0
    mrow=lambda a,c,g,x,n,r:f"<tr><td><b>{a}</b></td><td class='r'>₹{c:,.0f}</td><td class='r {'ng' if g<0 else 'pg'}'>{inr(g)}</td><td class='r ng'>{inr(x)}</td><td class='r {'ng' if n<0 else 'pg'}'><b>{inr(n)}</b></td><td class='r'>{r}</td></tr>"
    money="<div class='tw' style='margin-top:16px'><table><tr><th>Sleeve</th><th class='r'>Capital</th><th class='r'>Gross</th><th class='r'>Tax</th><th class='r'>Net</th><th class='r'>Return</th></tr>"+mrow('Pillars',num(pt[7]),num(pt[8]),num(pt[9]),num(pt[10]),pt[6])+mrow('Swings',num(st_[3]),num(st_[9]),num(st_[10]),num(st_[11]),st_[12])+mrow('Options (on margin)',om,og,ox,D['fno'],pc(D['fno']/om*100,2) if om else '–')+mrow('Total',D['cap'],D['gross'],D['tax'],D['net'],pc(D['roi'],2))+"</table></div><div class='sub' style='margin-top:6px'>Tax split: F&amp;O "+inr(ox)+", equity STCG "+inr(num(pt[9])+num(st_[10]))+". Net is also after transaction costs.</div>"
    push=f"<div class='sub' style='margin-top:8px'>Engine push alert: {E(D['flash'])}</div>"
    def srow(k,v):
        m=re.match(r'Spot ([+-])(\d)%',k);sh=(1 if m.group(1)=='+' else -1)*int(m.group(2))/100*mvE if m else None;c=v+(sh or 0)
        return f"<tr><td>{k.replace('-','−')}</td><td class='r {'ng' if v<0 else 'pg'}'>{inr(v)}</td><td class='r'>{inr(sh) if sh is not None else '–'}</td><td class='r {'ng' if c<0 else 'pg'}'><b>{inr(c)}</b></td><td class='r'>{D['spct'].get(k,'')}</td></tr>"
    stbl="<div class='tw' style='margin-top:12px'><table><tr><th>Scenario</th><th class='r'>Options</th><th class='r'>Shares (est.)</th><th class='r'>Combined</th><th class='r'>Options % of margin</th></tr>"+''.join(srow(k,v) for k,v in D['stress'].items())+"</table></div>"
    X=D['x'];kv=[]
    def A(l,v):
        if v:kv.append((l,v))
    for n,sg,sk in D['tech']:A(n+' signal',f"{sg} · skew {sk.replace('_',' ').lower()}")
    if X['cor']:A('Intraday trend and corridor',f"{X['cor'][0].title()} · corridor {X['cor'][1]} · RSI {X['cor'][2]}")
    if X['breadth']:b=X['breadth'];A('Swing breadth',f"{b[0]} up, {b[1]} down · top {b[2]} ({b[3]}%)")
    if X['mix']:m=X['mix'];A('Stock directives',f"{m[0]} entry · {m[1]} add · {m[2]} hold · {m[3]} trim/exit · {m[4]} aggressive, {m[5]} conservative, {m[6]} safe")
    A('Derivatives confluence',f"{D['score']:+.1f} · {D['regime'].replace('_',' ').lower()}")
    if X['der']:d=X['der'];A('Derivatives carry',f"basis {d[0]} pts ({d[1]}%) · PCR {d[2]} · GEX {d[3].lower()}")
    if X['wall']:w=X['wall'];A('Defensive cushion',f"converted base ₹{w[0]} · put wall ₹{w[1]} · call wall ₹{w[2]}")
    if X['th']:A('Theta velocity',f"{X['th'][0]}% per interval vs 4–5% target ({X['th'][1].replace('_',' ').lower()})")
    A('Macro 3σ monitor',' · '.join(f"{n} {X[k][0]}" for n,k in (('Brent','brent'),('US 10Y','us10'),('DXY','dxy')) if X[k]))
    if X['setl']:A('Expiry settlement',f"{X['setl'][0]} {X['setl'][1].replace('_',' ').lower()} · status {X['setl'][2].lower()}")
    if X['feed']:A('Data health',f"{X['feed'][0]} {X['feed'][1]} · spot {X['feed'][2]} · IV-fallback legs {X['ivf'][0] if X['ivf'] else '?'} · history {X['slo'][0] if X['slo'] else '?'} daily bars")
    if X['warn']:A('Contract and lot warnings',X['warn'][0])
    if X['fib']:A('Fibonacci thresholds',f"{X['fib'][0]} · vol elasticity {X['fib'][1]}")
    if X['heal']:A('Self-healing guard',f"OTM width {X['heal'][0]} · escalation {X['heal'][1].lower()}")
    if X['pring']:A('Pring Special K',f"{X['pring'][0]}% · {X['pring'][1].replace('_',' ').lower()}")
    if X['score']:A('Forecast scorecard',X['score'][0]+' (un-evaluated)')
    eng="<section class='card'><h2>Market and engine state</h2><div class='kv2'>"+''.join(f"<div><span>{E(l)}</span><b>{E(v)}</b></div>" for l,v in kv)+"</div></section>"
    dirh=("<div class='fl' style='margin:12px 0'><p><b>Engine roll and harvest directives</b></p>"+''.join(f"<p>{E(n)} [{E(t)}]: {E(w)} {E(N(a))}</p>" for n,t,w,a in D['dirs'])+"</div>") if D['dirs'] else ("<div class='sub' style='margin:10px 0'>Engine options risk check: clear, all wings intact.</div>" if 'Options Risk Management: CLEAR' in D['T'] else '')
    def gk(n):
        g=D['greek'].get(n);return f"<small>{g[4]} away · P(ITM) {g[5]} · P(touch) {g[6]} · Δ {g[7].split('(')[0].strip()} · Γ {g[8]} · θ {g[9]}/day · vega {g[11]} · IV {g[3]}</small>" if g else ''
    fh,nsec,ntab=full(D)
    fullh=f"<div class='sub' style='padding:6px 2px'><b>Full engine report</b>: all {nsec} sections and {ntab} data tables of the original output, unabridged.</div>"+fh
    def drow(h):
        c=cat(h['dirv']);lab_,cl=ch.get(c,('Add','c-a') if 'ACCUM' in h['dirv'].upper() else ('Hold','c-h'))
        return f"<tr class='{'hi' if c!='HOLD' else ''}' title='{E(h['why'])}'><td><b>{E(h['t'])}</b><small>{E(h['sub'])}</small></td><td class='r'>{h['days']}d</td><td class='r {'ng' if h['ret']<0 else 'pg'}'>{pc(h['ret'])}</td><td class='r {'ng' if h['net']<0 else 'pg'}'>{inr(h['net'])}</td><td class='r'>{h['prog']:.0f}%</td><td class='r'>{h['cush']:.1f}%</td><td class='r'>{h['score']:+.0f}</td><td><span class='pill {cl}'>{lab_}</span><small>{E(h['bucket'].title())}</small></td></tr>"
    dcell=lambda v,l:f"<td class='r {'ng' if v<0 else 'pg'}'>{pc(v,1)}<small>{l}</small></td>"
    def orow(r):
        en,lt=[num(x) for x in r[5].split('→')];bs=base((r[0],r[1]),D,en);tg=re.search(r'Roll if (.*?)\)',r[11]);st=re.search(r'[A-Z][A-Z_]{3,}',r[11])
        return f"<tr><td><b>{r[0]}</b><small>{r[1]} · {r[4]} qty · ₹{num(r[3]):,.0f} margin</small></td><td>{r[2]}</td><td class='r'>{r[5]}</td><td class='r'>{r[6]}</td>{dcell(dec(bs[0],lt),bs[1]) if bs else '<td class=r>–</td>'}{dcell(num(r[7]),'since entry')}<td class='r {'ng' if num(r[10])<0 else 'pg'}'><b>{inr(num(r[10]))}</b><small>gross {inr(num(r[8]))} · tax {inr(num(r[9]))}</small></td><td>{st.group() if st else ''}<small>{tg.group(1) if tg else ''}</small>{gk(r[0])}</td></tr>"
    def crow(r):
        en,ex=[num(x) for x in r[3].split('→')];e=LEG.get((r[0],r[1]));bs=base((r[0],r[1]),D,en)
        cl=datetime.datetime.strptime(r[8][:16],'%Y-%m-%d %H:%M').strftime('%d-%b %H:%M')
        return f"<tr><td><b>{r[0]}</b><small>{r[1]} · {r[2]} qty</small></td><td>{e['ent'] if e else '–'}</td><td>{cl}</td><td class='r'>{r[3]}</td>{dcell(dec(bs[0],ex),bs[1]) if bs else '<td class=r>–</td>'}{dcell(dec(en,ex),'since entry')}<td>{re.sub(r'^[^A-Z]*','',r[7]).split('(')[0].strip()}</td><td class='r {'ng' if num(r[6])<0 else 'pg'}'><b>{inr(num(r[6]))}</b><small>gross {inr(num(r[4]))} · tax {inr(num(r[5]))}</small></td></tr>"
    pre=f"<div class='fl' style='background:var(--abg);border-color:var(--acc)'>Pre-open check: forecast {D['pre'][0].lower()}, gap error {D['pre'][2]} pts.</div>" if D['pre'] else ''
    chk=("<section class='card'><h2>Engine checks</h2><div class='fl' style='margin:0'>"+''.join(f"<p>{E(x)}</p>" for x in F)+"</div></section>") if F else ''
    body=f"""<main>
<div class="top"><span><b>{kind} report</b> · {D['date']} · {D['time']} · interval {D['n']}</span><span>VIX {D['vix']:.2f} · Nifty {D['nifty'][0]:,.0f} ({pc(D['nifty'][1],2)}) · Bank Nifty {D['bank'][0]:,.0f} ({pc(D['bank'][1],2)})</span></div>
<section class="card hero"><span class="v{tone}">{vt}</span><h1 class="{'ng' if D['net']<0 else 'pg'}">{inr(D['net'])}</h1>
<div class="sub">Net after tax and costs · {pc(D['roi'],2)} on ₹{D['cap']/1e5:.1f} L deployed (₹{om:,.0f} options margin)</div>
{sl('Pillars','10 stocks',D['pil'])}{sl('Swings','10 stocks',D['sw'])}{sl('Options','session: '+inr(D['fno_open'])+' open, '+inr(D['fno_real'])+' booked',D['fno'])}
<div class="dl"><div>{since}<b>{inr(D['net']-P['net']) if P else '–'}</b></div><div>Pillars<b>{pdelta('pil')}</b></div><div>Swings<b>{pdelta('sw')}</b></div><div>Options<b>{pdelta('fno')}</b></div></div>{push}{pre}{money}</section>
<section class="card"><h2>What to do</h2>{''.join(f"<div class='act'><span class='chip c-{q[5]}'>{q[1]}</span><div><b>{E(q[2])}</b><p>{E(q[3])}</p></div></div>" for q in Q)}
</section>
<section class="card"><h2>Shares and options together</h2>
<div class="kv"><div><b>₹{mvE/1e5:.1f} L</b><span>equity at market, {bank/mvE*100:.0f}% in five banks</span></div><div><b>{inr(D['dn']/1e5,1)} L</b><span>options delta ({abs(D['dn'])/mvE*100:.0f}% of equity)</span></div><div><b>{inr(s2)}</b><span>options-only, spot −2%</span></div><div><b>≈ {inr(s2-0.02*mvE)}</b><span>shares + options, spot −2% (beta 1)</span></div></div>
{ladder('Nifty','nifty')}{ladder('Bank Nifty','bank')}{stbl}
<div class="sub" style="margin-top:10px">The strangles are roughly delta-neutral, so the equity book is effectively unhedged. A bank-led fall hits the five bank holdings and the short Bank Nifty put together. Theta {inr(D['theta'])}/day · stop-loss risk ₹{D['sl1']:,.0f} · expected move ±{D['mv']:.0f} pts · regime {D['regime'].replace('_',' ').lower()} ({D['score']:+.0f}).</div></section>
{eng}{chk}<section class="card"><h2>All 20 holdings, one rule set</h2><div class="tw"><table><tr><th>Stock</th><th class="r">Held</th><th class="r">Return</th><th class="r">Net after tax</th><th class="r">To target</th><th class="r">Floor cushion</th><th class="r">Score</th><th>Call</th></tr>{''.join(drow(h) for h in sorted(H,key=lambda h:(cat(h['dirv'])=='HOLD',-h['score'])))}</table></div></section>
<section class="card"><h2>Options book</h2><div class="tw"><table><tr><th>Open leg</th><th>Entered</th><th class="r">Entry → now</th><th class="r">15m</th><th class="r">Day decay</th><th class="r">Trade decay</th><th class="r">Net P&amp;L</th><th>Status · roll trigger · Greeks</th></tr>{''.join(orow(r) for r in D['opt'])}</table></div>
{dirh}{"<h3>Closed today</h3><div class='tw'><table><tr><th>Leg</th><th>Entered</th><th>Closed</th><th class='r'>Entry → exit</th><th class='r'>Day decay</th><th class='r'>Trade decay</th><th>Why</th><th class='r'>Net P&amp;L</th></tr>"+''.join(crow(r) for r in D['closed'])+"</table></div>" if D['closed'] else ''}
<div class="sub" style="margin-top:8px">Decay is the fall in the option price, so positive is good for a short leg. Day decay runs from the prior close when an earlier report is available, otherwise from the first report of the day (time shown) or from entry for same-day trades. A dash means no earlier report was supplied.</div></section>
{fullh}
<p class="foot">Gross {inr(D['gross'])}, tax provision {inr(D['tax'])}; the rest of the gap to net is costs. Shares-plus-options stress assumes equity moves 1:1 with the index and is an estimate; tax on open positions is indicative. Model output for personal research only, not investment advice.</p></main>"""
    out=out.replace('@',f"{mn//60:02d}{mn%60:02d}_{kind.lower()}");t=f"{kind} report {D['time']} · {D['date']}"
    open(out,'w',encoding='utf-8').write(f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><meta name="color-scheme" content="light dark"><title>{t}</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; img-src 'self' data:;">
<link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;700;800&display=swap" rel="stylesheet"><style>{CSS}</style></head><body>{body}</body></html>""")
    tk=lambda x:set(re.findall(r'\d[\d,.]*\d|\d',x));src=tk(D['T']);got=tk(BeautifulSoup(open(out,encoding='utf-8').read(),'html.parser').get_text(' '));miss=sorted(src-got)
    return kind,len(Q),len(F),f"{(1-len(miss)/len(src))*100:.1f}% of {len(src)} source numbers",f"{ntab}/{len(D['soup'].select('table.tbl'))} tables",miss[:12]
if __name__=='__main__':
    a=sys.argv[1:];ctx=1
    if a[0]=='--context':ctx=int(a[1]);a=a[2:]
    out,files=a[0],a[1:];Ds=[parse(f) for f in files]
    for D in Ds:track(D)
    for i,D in enumerate(Ds):
        if i>=max(ctx,1):print(files[i],render(D,Ds[i-1],f"{out}/report_@.html"))
