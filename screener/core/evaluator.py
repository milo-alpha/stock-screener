from enum import Enum
class State(Enum):
    PASS="pass"; FAIL="fail"; UNKNOWN="unknown"; NA="not_applicable"
def evaluate_and(items):
    # items: list of (State, required bool)
    vals=[s for s,req in items if req or s is not State.NA]
    if not vals: return State.NA
    if State.FAIL in vals: return State.FAIL
    if State.UNKNOWN in vals: return State.UNKNOWN
    if State.NA in vals: return State.NA
    return State.PASS
def evaluate_or(items):
    vals=[s for s,req in items if req or s is not State.NA]
    if not vals: return State.NA
    if State.PASS in vals: return State.PASS
    if State.UNKNOWN in vals: return State.UNKNOWN
    if State.NA in vals: return State.NA
    return State.FAIL
def why_matched(criteria):
    return [{"id":c["id"],"state":c["state"].value,"observed":c.get("observed"),"threshold":c.get("threshold"),"source":c.get("source"),"as_of":c.get("as_of")} for c in criteria]
