"""Thin layer over EdgarTools: provenance/known_at/P-S labelling (Sol)."""
def panel(ticker):
 from edgar import Company,set_identity
 set_identity("Milo milom@muse.ai")
 f=Company(ticker).get_financials()
 return {"ticker":ticker,"revenue":f.get_revenue(),"netIncome":f.get_net_income(),"ocf":f.get_operating_cash_flow(),"fcf":f.get_free_cash_flow(),"source":"SEC EDGAR via EdgarTools","canSlimI":"unknown","insiderProxy":"Form4 P/S only, not institutional"}
