def common_date_curve(series):
    # series dict name->{date:value}
    common=set.intersection(*[set(v) for v in series.values()]) if series else set()
    if not common: return None
    d=max(common)
    v={k:series[k][d] for k in series}
    return {"common_date":d,"points":v,"front_slope":round(v["VIX9D"]-v["VIX"],4) if "VIX9D" in v and "VIX" in v else None,"back_slope":round(v["VIX3M"]-v["VIX"],4) if "VIX3M" in v and "VIX" in v else None,"descriptive_only":True}
