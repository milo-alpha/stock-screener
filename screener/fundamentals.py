import json,subprocess
UA="MiloStockScreener milom@muse.ai"
def get(url):
 r=subprocess.run(["curl","-s","--compressed","-A",UA,url],capture_output=True,text=True,timeout=60)
 return json.loads(r.stdout)
def facts(cik): return get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json")
def latest(f,tag,unit="USD"):
 try:
  v=[x for x in f["facts"]["us-gaap"][tag]["units"][unit] if x.get("form") in ("10-K","10-Q")]
  return sorted(v,key=lambda x:x["end"])[-1]
 except Exception: return None
def panel(cik):
 f=facts(cik); out={}
 for k,tag in [("revenue","RevenueFromContractWithCustomerExcludingAssessedTax"),("netIncome","NetIncomeLoss"),("ocf","NetCashProvidedByUsedInOperatingActivities"),("assetsCurrent","AssetsCurrent"),("liabilitiesCurrent","LiabilitiesCurrent")]:
  x=latest(f,tag); out[k]=x["val"] if x else None; out[k+"End"]=x["end"] if x else None
 x=latest(f,"EarningsPerShareDiluted","USD/shares"); out["epsDiluted"]=x["val"] if x else None
 if out["assetsCurrent"] and out["liabilitiesCurrent"]: out["currentRatio"]=round(out["assetsCurrent"]/out["liabilitiesCurrent"],3)
 return out
