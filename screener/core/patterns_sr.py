from statistics import median
def horizontal_sr(bars):
    # confirmed pivots 2/2, 3 same-side within 60, >=5 apart, band min(1%,0.5ATR approx)
    piv=[]
    for i in range(2,len(bars)-2):
        if all(bars[i]['high']>bars[j]['high'] for j in range(i-2,i+3) if j!=i): piv.append((i,'H',bars[i]['high']))
        if all(bars[i]['low']<bars[j]['low'] for j in range(i-2,i+3) if j!=i): piv.append((i,'L',bars[i]['low']))
    out=[]
    for kind in ('H','L'):
        ps=[p for p in piv if p[1]==kind][-6:]
        if len(ps)>=3:
            vals=[p[2] for p in ps[-3:]]; level=median(vals)
            if max(vals)-min(vals) <= level*0.02 and ps[-1][0]-ps[-3][0]>=15:
                out.append({"type":"resistance" if kind=='H' else "support","level":round(level,4),"band_pct":1.0,"touches":3,"last_touch_index":ps[-1][0]})
    return out
def multiple_top_bottom(bars):
    piv=[]
    for i in range(2,len(bars)-2):
        if all(bars[i]['high']>bars[j]['high'] for j in range(i-2,i+3) if j!=i): piv.append((i,'H',bars[i]['high']))
        if all(bars[i]['low']<bars[j]['low'] for j in range(i-2,i+3) if j!=i): piv.append((i,'L',bars[i]['low']))
    out=[]
    for kind,name in (('H','MULTIPLE_TOP'),('L','MULTIPLE_BOTTOM')):
        ps=[p for p in piv if p[1]==kind]
        if len(ps)>=3:
            vals=[p[2] for p in ps[-3:]]
            if max(vals)-min(vals) <= median(vals)*0.02:
                out.append({"pattern":name,"touches":3,"level":round(median(vals),4),"state":"forming"})
    return out
