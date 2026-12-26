# Reactive cooperative kitchen policy. No training data or simulator used.
# Allocate visible stock against orders, then rank reachable operations.
# Grid routing approximates continuous motion and teammate interference.
from collections import Counter, deque
from math import hypot

NAMES = dict(zip('TOMLSR', ('tomato','onion','mushroom','cabbage','shrimp','rice')))
SOUP = {'tomato_soup':['tomato']*3,'onion_mushroom_soup':['onion','onion','mushroom']}
COOK = {'rice:cooked':['rice'],'shrimp:fried':['shrimp'],**SOUP}
RAW = {**COOK,'tomato:chopped':['tomato'],'cabbage:chopped':['cabbage']}
last = None
stall = 0
avoid = {}

def act(o):
    global last, stall, avoid
    l,m,s = o['level'],o['me'],o['seat']
    t,r = l['tick'],l['rows']
    x,y = m['x'],m['y']
    start = int(x),int(y)
    if not t: last,stall,avoid = None,0,{}
    closed = (l.get('hatch') or {}).get('state') == 'closed'
    tiles = {(i,j):c for j,row in enumerate(r) for i,c in enumerate(row)}
    walk = {p for p,c in tiles.items() if c=='.' or (c=='=' and not closed)}
    def adj(p):
        a,b=p
        return ((a-1,b),(a+1,b),(a,b-1),(a,b+1))
    others = [a for a in o['chefs'] if a['seat']!=s]
    occupied = {(int(a['x']),int(a['y'])) for a in others}
    dist,prev,q = {start:0},{},deque([start])
    while q:
        p=q.popleft()
        for z in adj(p):
            if z in walk and z not in dist:
                dist[z],prev[z]=dist[p]+1,p
                q.append(z)
    items=o['items']
    held=next((i for i in items if i['id']==m['held']),{})
    kind=held.get('kind')
    at={tuple(i['loc']['tile']):i for i in items if 'tile' in i['loc'] and 'stack' not in i['loc']}
    fires={(a,b) for a,b,hp in o['fires']}
    orders=sorted(o['orders'],key=lambda a:a['remaining_ticks'])
    dishes=[list(o['recipes'][a['recipe']]['components']) for a in orders]
    need=Counter(c for d in dishes for c in d)
    for i in items:
        if i['kind']=='plate' and i['clean']:
            need.subtract(i['contents'])
    pots=[(p,i) for p,i in at.items() if i['kind'] in ('pot','pan')]
    def product(i):
        return next((c for c,v in COOK.items() if sorted(v)==sorted(i['contents'])),None)
    loads={}
    for p,i in sorted(pots,key=lambda z:-len(z[1]['contents'])):
        if i['state']=='burnt': continue
        have=Counter(i['contents'])
        options=[c for c,v in COOK.items() if need[c]>0 and (i['kind']=='pan')==(c=='shrimp:fried') and not (have-Counter(v))]
        if options:
            c=min(options,key=lambda c:next(j for j,d in enumerate(dishes) if c in d))
            loads[p]=Counter(COOK[c])-have
            need[c]-=1
    deficit=Counter()
    for c,k in need.items():
        if k>0: deficit.update(RAW.get(c,[])*k)
    for v in loads.values(): deficit.update(v)
    for i in items:
        if i['kind']=='ingredient' and i['state']!='burnt': deficit[i['name']]-=1
    left=l['id']=='market' and x<7
    market=l['id']=='market'
    def relay(p): return (market and p[0]==7 and tiles[p]=='C') or (closed and tiles[p]=='=')
    for e in o['events']:
        if e['type']=='contest' and s in e.get('seats',[]) and e.get('tile') and e.get('level')==l['index']:
            if s!=min(e['seats']): avoid[tuple(e['tile'])]=t+4+s
    jobs=[]
    def add(p,value,verb='grab',floor=False):
        if p in fires and verb!='use' or avoid.get(p,-1)>t: return
        points=[p] if floor else adj(p)
        choices=[z for z in points if z in dist]
        if not choices: return
        z=min(choices,key=lambda a:dist[a]+2*(a in occupied))
        busy=sum(1 for a in others if a.get('target')==list(p) and a.get('act')==verb and hypot(a['x']-p[0]-.5,a['y']-p[1]-.5)<1.3)
        jobs.append((value-dist[z]*1.45-busy*36-3*(z in occupied),p,z,verb,floor))
    def stations(c,v,verb='grab'):
        for p,k in tiles.items():
            if k==c: add(p,v,verb)
    def park(v=10):
        for p,c in tiles.items():
            if c=='C' and p not in at: add(p,v)
    def valid(contents): return [d for d in dishes if not (Counter(contents)-Counter(d))]
    def component(i):
        if i['kind']=='ingredient' and i['state']=='chopped' and i['name'] in ('tomato','cabbage'): return i['name']+':chopped'
        if i['kind'] in ('pot','pan') and i['state']=='done': return product(i)
    ready={p:component(i) for p,i in at.items() if component(i)}
    if kind=='extinguisher':
        for p in fires:
            if hypot(x-p[0]-.5,y-p[1]-.5)<=2.96: return {'act':'use','target':list(p)}
            add(p,200,'use')
        park()
    elif kind=='plate':
        food=held['contents']
        if not held['clean']: stations('W',150)
        elif any(sorted(food)==sorted(d) for d in dishes): stations('P',220)
        elif food and not valid(food): stations('X',120)
        else:
            for p,c in ready.items():
                if valid(food+[c]): add(p,155+20*(c in COOK)+at[p].get('done_age',0)*.3)
            for p,i in pots:
                c=product(i)
                if c and i['state']=='cooking' and valid(food+[c]) and i['required']-i['progress']<18: add(p,80)
        park(18)
    elif kind in ('pot','pan'):
        if held['state']=='burnt': stations('X',180)
        else:
            for p,c in tiles.items():
                if c=='H' and p not in at: add(p,160)
        park()
    elif kind=='ingredient':
        n=held['name']
        if held['state']=='burnt': stations('X',180)
        elif held['state']=='raw' and n!='rice':
            for p,c in tiles.items():
                if c=='B' and p not in at: add(p,150)
        else:
            for p,v in loads.items():
                if v[n]>0: add(p,145+25*bool(at[p]['contents'])+at[p].get('done_age',0)*.3)
            for p,i in at.items():
                if i['kind']=='plate' and i['clean'] and component(held) and valid(i['contents']+[component(held)]): add(p,155)
            for p,c in tiles.items():
                if p not in at and (left and (relay(p) or c=='>') or closed and y<5 and relay(p)): add(p,135)
        park(25)
    else:
        rack=sum(i['kind']=='plate' and i.get('clean',False) and 'stack' in i['loc'] for i in items)
        for p,c in tiles.items():
            i=at.get(p,{})
            if c in NAMES and deficit[NAMES[c]]>0:
                n=NAMES[c]
                urgent=any(v[n] and at[a]['contents'] for a,v in loads.items())
                add(p,87+25*urgent+min(6,deficit[n]*2)+(s+ord(c))%4)
            if c=='W' and o['stacks'].get('sink@%d,%d'%p): add(p,115 if not rack else 56,'use')
            if c=='U' and o['stacks'].get('return@%d,%d'%p): add(p,108 if not rack else 50)
            if i.get('kind')=='extinguisher' and fires: add(p,240)
            if i.get('kind')=='ingredient':
                n=i['name']
                if c=='B' and i['state']=='raw': add(p,124+i['chop'],'use')
                elif i['state']=='burnt': add(p,60)
                elif i['state']=='raw' and n!='rice' and any(k=='B' and a not in at and any(b in dist for b in adj(a)) for a,k in tiles.items()): add(p,96)
                elif any(v[n] and any(b in dist for b in adj(a)) for a,v in loads.items()): add(p,118)
                elif left and not relay(p) and c!='>': add(p,114)
                elif closed and y<5 and not relay(p) and i['state']=='chopped': add(p,103)
            if i.get('kind')=='plate':
                f=i['contents']
                if not i['clean'] or f and (not valid(f) or any(sorted(f)==sorted(d) for d in dishes)): add(p,175)
                elif any(valid(f+[v]) and any(b in dist for b in adj(a)) for a,v in ready.items()): add(p,148+12*bool(f))
            if i.get('kind') in ('pot','pan') and (i['state']=='burnt' or c!='H' and any(k=='H' and a not in at for a,k in tiles.items())): add(p,105)
        if rack and any(valid([v]) and any(b in dist for b in adj(a)) for a,v in ready.items()): stations('Y',137)
        for i in items:
            f=i['loc'].get('floor')
            if f and i['kind']!='extinguisher':
                a,b=(f['x'],f['y']) if isinstance(f,dict) else f[:2]
                add((int(a),int(b)),92,'grab',True)
    if not jobs: return {}
    _,p,z,verb,floor=max(jobs)
    a,b=p
    reach=hypot(max(0,abs(x-a-.5)-.5),max(0,abs(y-b-.5)-.5))<=.645
    if floor: reach=hypot(x-a-.5,y-b-.5)<.25
    if reach:
        last=None
        return {'act':verb,'target':list(p)}
    stall=stall+1 if last and last[2]==p and hypot(x-last[0],y-last[1])<.045 else 0
    last=x,y,p
    if stall>6:
        avoid[p]=t+8+s
        stall=0
        return {'move':[(1 if (t+s)%2 else -1)*.8,(1 if (t//3+s)%2 else -1)*.8]}
    path=[]
    while z!=start:
        path.append(z)
        z=prev[z]
    z=path[-1] if path else start
    dx,dy=z[0]+.5-x,z[1]+.5-y
    if path and abs(dx)>.7 and abs(dy)>.28 and z[1]==start[1]: dx=0
    if path and abs(dy)>.7 and abs(dx)>.28 and z[0]==start[0]: dy=0
    dash=len(path)>=3 and m['dash_cooldown']<=1 and z not in occupied
    speed=.936 if dash or m['dash_ticks'] else .36
    scale=max(speed,hypot(dx,dy))
    return {'move':[dx/scale,dy/scale],'dash':dash}
