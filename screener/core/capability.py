CAPABILITIES={"equity_bars":{"mode":"authorized","health":"available"},"market_volatility":{"mode":"fixture","health":"available"},"option_chain":{"mode":"disabled","health":"unavailable"},"cnn_fear_greed":{"mode":"authorized","health":"available"}}
def capability(name): return CAPABILITIES.get(name,{"mode":"disabled","health":"unavailable"})
