# Reactive single-chef policy using public observations only.
# Estimate outstanding ingredient demand, rank feasible work, and route
# through the current floor graph. Motion and cooperation are approximate.
from collections import Counter, deque
from math import hypot

N=dict(zip('TOMLSR',('tomato','onion','mushroom','cabbage','shrimp','rice')))
COOK={'tomato_soup':['tomato']*3,'onion_mushroom_soup':['onion']*2+['mushroom'],'rice:cooked':['rice'],'shrimp:fried':['shrimp']}
RAW={**COOK,'tomato:chopped':['tomato'],'cabbage:chopped':['cabbage']}
last=None
stall=0
avoid={}

def act(o):
    global last,stall,avoid
    l,m,s=o['level'],o['me'],o['seat']
    t,x,y=l['tick'],m['x'],m['y']
    if not t: last,stall,avoid=None,0,{}
    start=int(x),int(y)
    closed=(l.get('hatch') or {}).get('state')=='closed'
    market=l['id']=='market'
    left=market and x<7
    upper=closed and y<5
    tiles={(a,b):c for b,row in enumerate(l['rows']) for a,c in enumerate(row)}
    walk={p for p,c in tiles.items() if c=='.' or c=='=' and not closed}
    def adj(p):
        a,b=p
        return ((a-1,b),(a+1,b),(a,b-1),(a,b+1))
    others=[a for a in o['chefs'] if a['seat']!=s]
    occupied={(int(a['x']),int(a['y'])) for a in others}
    dist,prev,q={start:0},{},deque([start])
    while q:
        p=q.popleft()
        for z in sorted(adj(p),key=lambda a:a in occupied):
            if z in walk and z not in dist:
                dist[z],prev[z]=dist[p]+1,p
                q.append(z)
    def accessible(p): return any(z in dist for z in adj(p))
    items=o['items']
    held=next((i for i in items if i['id']==m['held']),{})
    kind=held.get('kind')
    at={tuple(i['loc']['tile']):i for i in items if 'tile' in i['loc'] and 'stack' not in i['loc']}
    fires={(a,b) for a,b,h in o['fires']}
    orders=sorted(o['orders'],key=lambda a:a['remaining_ticks'])
    dishes=[o['recipes'][a['recipe']]['components'] for a in orders]
    def valid(f): return [d for d in dishes if not Counter(f)-Counter(d)]
    def complete(f): return any(sorted(f)==sorted(d) for d in dishes)
    need=Counter(c for d in dishes for c in d)
    plates=[i for i in items if i['kind']=='plate' and i['clean']]
    for i in plates: need.subtract(i['contents'])
    pots=[(p,i) for p,i in at.items() if i['kind'] in ('pot','pan')]
    def product(i): return next((c for c,v in COOK.items() if sorted(v)==sorted(i['contents'])),None)
    loads={}
    for p,i in sorted(pots,key=lambda z:-len(z[1]['contents'])):
        if i['state']=='burnt': continue
        have=Counter(i['contents'])
        opts=[c for c,v in COOK.items() if need[c]>0 and (i['kind']=='pan')==(c=='shrimp:fried') and not have-Counter(v)]
        if opts:
            c=min(opts,key=lambda c:next(j for j,d in enumerate(dishes) if c in d))
            loads[p]=Counter(COOK[c])-have
            need[c]-=1
    deficit=Counter()
    for c,k in need.items(): deficit.update(RAW.get(c,[])*max(0,k))
    for v in loads.values(): deficit.update(v)
    for i in items:
        if i['kind']=='ingredient' and i['state']!='burnt': deficit[i['name']]-=1
    def relay(p): return market and p[0]==7 and tiles[p]=='C' or closed and tiles[p]=='='
    for e in o['events']:
        if e['type']=='contest' and s in e.get('seats',[]) and e.get('tile') and e.get('level')==l['index'] and s!=min(e['seats']): avoid[tuple(e['tile'])]=t+4+s
    jobs=[]
    def add(p,v,verb='grab',floor=False):
        if p in fires and verb!='use' and at.get(p,{}).get('kind')!='extinguisher' or avoid.get(p,-1)>t: return
        choices=[z for z in ([p] if floor else adj(p)) if z in dist]
        if not choices: return
        z=min(choices,key=lambda a:dist[a]+2*(a in occupied))
        busy=any(a.get('target')==list(p) and a.get('act')==verb and hypot(a['x']-p[0]-.5,a['y']-p[1]-.5)<1.35 for a in others)
        jobs.append((v-dist[z]*1.55-42*busy-3*(z in occupied)+4*bool(last and last[2]==p),p,z,verb,floor))
    def stations(c,v,verb='grab'):
        for p,k in tiles.items():
            if k==c: add(p,v,verb)
    def park(v=10):
        for p,c in tiles.items():
            if c=='C' and p not in at: add(p,v)
    def component(i):
        if i['kind']=='ingredient' and i['state']=='chopped' and i['name'] in ('tomato','cabbage'): return i['name']+':chopped'
        if i['kind'] in ('pot','pan') and i['state']=='done': return product(i)
    ready={p:component(i) for p,i in at.items() if component(i) and accessible(p) and p not in fires}
    boards=[p for p,c in tiles.items() if c=='B' and p not in at and accessible(p) and p not in fires]
    if kind=='extinguisher':
        for p in fires:
            if hypot(x-p[0]-.5,y-p[1]-.5)<=2.98: return {'act':'use','target':list(p)}
            add(p,240,'use')
        park()
    elif kind=='plate':
        f=held['contents']
        if not held['clean']: stations('W',180)
        elif complete(f):
            stations('P',250)
            if closed and y>5:
                for p in tiles:
                    if relay(p) and p not in at: add(p,180)
        elif f and not valid(f): stations('X',160)
        else:
            for p,c in ready.items():
                if valid(f+[c]): add(p,156+35*complete(f+[c])+16*(c in COOK)+at[p].get('done_age',0)*.35)
            for p,i in pots:
                c=product(i)
                if c and i['state']=='cooking' and valid(f+[c]) and i['required']-i['progress']<22: add(p,90)
        park(18)
    elif kind in ('pot','pan'):
        if held['state']=='burnt' or held['contents'] and not product(held) and not any(not Counter(held['contents'])-Counter(v) for v in COOK.values()): stations('X',180)
        else:
            for p,c in tiles.items():
                if c=='H' and p not in at: add(p,160)
        park()
    elif kind=='ingredient':
        n=held['name']
        if held['state']=='burnt': stations('X',180)
        elif held['state']=='raw' and n!='rice':
            for p in boards: add(p,155)
        else:
            for p,v in loads.items():
                if v[n]: add(p,151+30*bool(at[p]['contents'])+at[p].get('done_age',0)*.4)
            for p,i in at.items():
                if i['kind']=='plate' and i['clean'] and component(held) and valid(i['contents']+[component(held)]): add(p,158+30*bool(i['contents']))
            for p,c in tiles.items():
                if p not in at and (left and (relay(p) or c=='>') or upper and relay(p)): add(p,140+5*relay(p))
        park(25)
    else:
        rack=sum('stack' in i['loc'] for i in plates)
        carrying=[i['contents'] for i in plates if 'chef' in i['loc']]
        for p,c in tiles.items():
            i=at.get(p,{})
            if c in N and deficit[N[c]]>0 and (boards or N[c]=='rice'):
                n=N[c]
                urgent=any(v[n] and at[a]['contents'] for a,v in loads.items())
                add(p,88+29*urgent+min(6,deficit[n]*2)+(s+ord(c))%4)
            if c=='W' and o['stacks'].get('sink@%d,%d'%p): add(p,129 if not rack else 67,'use')
            if c=='U' and o['stacks'].get('return@%d,%d'%p): add(p,116 if not rack else 58)
            if i.get('kind')=='extinguisher' and fires: add(p,260)
            if i.get('kind')=='ingredient':
                n=i['name']
                if c=='B' and i['state']=='raw' and p not in fires: add(p,130+i['chop'],'use')
                elif i['state']=='burnt': add(p,65)
                elif i['state']=='raw' and n!='rice':
                    if boards: add(p,97)
                elif any(v[n] and accessible(a) for a,v in loads.items()): add(p,122)
                elif left and not relay(p) and c!='>': add(p,119)
                elif upper and not relay(p) and not component(i): add(p,110)
                elif c=='B' and not boards and any(k>0 for k in deficit.values()): add(p,76)
            if i.get('kind')=='plate':
                f=i['contents']
                if not i['clean'] or f and (not valid(f) or complete(f)): add(p,198)
                elif any(valid(f+[v]) for v in ready.values()): add(p,150+26*bool(f))
            if i.get('kind') in ('pot','pan') and (i['state']=='burnt' or c!='H' and any(k=='H' and a not in at and accessible(a) for a,k in tiles.items())): add(p,108)
        if rack and any(valid([v]) and not any(valid(f+[v]) for f in carrying) for v in ready.values()): stations('Y',143)
        for i in items:
            f=i['loc'].get('floor')
            if f and i['kind']!='extinguisher':
                a,b=(f['x'],f['y']) if isinstance(f,dict) else f[:2]
                add((int(a),int(b)),105,'grab',True)
    if not jobs: return {}
    _,p,z,verb,floor=max(jobs)
    a,b=p
    reach=hypot(max(0,abs(x-a-.5)-.5),max(0,abs(y-b-.5)-.5))<=.648
    if floor: reach=hypot(x-a-.5,y-b-.5)<.09
    if reach:
        last=None
        return {'act':verb,'target':list(p)}
    stall=stall+1 if last and last[2]==p and hypot(x-last[0],y-last[1])<.05 else 0
    last=x,y,p
    if stall>6:
        avoid[p]=t+7+s
        stall=0
        return {'move':[.8 if (t+s)%2 else -.8,.8 if (t//3+s)%2 else -.8]}
    path=[]
    while z!=start:
        path.append(z)
        z=prev[z]
    z=path[-1] if path else start
    for w in path[-2::-1] if len(path)>1 else []:
        if w in occupied or w[0]!=start[0] and w[1]!=start[1]: break
        z=w
    dx,dy=z[0]+.5-x,z[1]+.5-y
    if path and z[1]==start[1] and abs(dy)>.25: dx=0
    if path and z[0]==start[0] and abs(dx)>.25: dy=0
    dash=hypot(dx,dy)>1.7 and m['dash_cooldown']<=1 and z not in occupied
    speed=.936 if dash or m['dash_ticks'] else .36
    scale=max(speed,hypot(dx,dy))
    return {'move':[dx/scale,dy/scale],'dash':dash}
