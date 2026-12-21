def confirmed_swings(bars,left=2,right=2):
    out=[]
    for i in range(left,len(bars)-right):
        h=bars[i]["high"]; l=bars[i]["low"]
        if all(h>bars[j]["high"] for j in range(i-left,i+right+1) if j!=i):
            out.append({"type":"high","index":i,"price":h,"confirmed_index":i+right,"date":bars[i].get("date"),"confirmed_date":bars[i+right].get("date")})
        if all(l<bars[j]["low"] for j in range(i-left,i+right+1) if j!=i):
            out.append({"type":"low","index":i,"price":l,"confirmed_index":i+right,"date":bars[i].get("date"),"confirmed_date":bars[i+right].get("date")})
    return out
