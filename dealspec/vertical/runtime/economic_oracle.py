"""Waterfall-only subset of DealSpec Economic Oracle v0.2.0; original authored source.
Source oracle.py SHA256: 8018196f7e7f0f759a31c44df13f738b0916738c5e727540582117022772e12d
Other oracle dispatch operations deliberately not included.
"""
from __future__ import annotations
from dataclasses import dataclass
from fractions import Fraction as F
from itertools import product
VERSION = "0.2.0"
MAX_OPTIONAL_CLASSES = 12

def number(x, name="number"):
    if isinstance(x, bool) or not isinstance(x, (str, int, F)):
        raise ValueError(f"{name}: use an integer or exact rational/decimal string")
    try:
        v = F(x)
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"{name}: invalid rational") from None
    if v < 0:
        raise ValueError(f"{name}: cannot be negative")
    return v

def positive(x, name):
    v = number(x, name)
    if not v:
        raise ValueError(f"{name}: must be positive")
    return v

def fields(obj, required, optional=()):
    if not isinstance(obj, dict):
        raise ValueError("expected object")
    missing = set(required) - obj.keys()
    extra = obj.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f"missing fields {sorted(missing)}; unknown fields {sorted(extra)}")

def identifier(x):
    if not isinstance(x, str) or not x.strip():
        raise ValueError("identifier must be a nonblank string")
    return x

@dataclass(frozen=True)
class Preferred:
    id: str
    common_equivalents: F
    preference: F
    seniority: int
    participation: str
    cap: F | None
    election: str

def parse_capitalization(common, preferred):
    if not isinstance(common, dict) or not isinstance(preferred, list):
        raise ValueError("common must be an object and preferred an array")
    c = {identifier(k): positive(v, k) for k, v in common.items()}
    p = {}
    for row in preferred:
        fields(row, ["id", "shares", "original_price", "conversion_price",
                     "preference_multiple", "seniority", "participation", "election"],
               ["accrued_preference", "participation_cap_multiple"])
        key = identifier(row["id"])
        if key in c or key in p:
            raise ValueError("duplicate security identifier")
        shares = positive(row["shares"], "shares")
        price = positive(row["original_price"], "original_price")
        cp = positive(row["conversion_price"], "conversion_price")
        basis = shares * price
        pref = basis * number(row["preference_multiple"], "preference_multiple") + number(row.get("accrued_preference", 0))
        rank = row["seniority"]
        if type(rank) is not int or rank < 0:
            raise ValueError("seniority must be nonnegative integer; zero is highest")
        kind = row["participation"]
        if kind not in ("none", "uncapped", "capped"):
            raise ValueError("unsupported participation")
        if row["election"] not in ("optional", "stay", "convert"):
            raise ValueError("unsupported election")
        cap = None
        if kind == "capped":
            if "participation_cap_multiple" not in row:
                raise ValueError("capped series requires cap")
            cap = basis * positive(row["participation_cap_multiple"], "cap")
            if cap < pref:
                raise ValueError("total participation cap below preference; unsupported")
        elif "participation_cap_multiple" in row:
            raise ValueError("cap supplied for non-capped series")
        p[key] = Preferred(key, shares * price / cp, pref, rank, kind, cap, row["election"])
    return c, p

def allocate(net, common, preferred, converted):
    """One explicit conversion profile. No rounding, no silent residual allocation."""
    remaining = net
    payments = {k: F(0) for k in sorted(common.keys() | preferred.keys())}
    preference = payments.copy()
    residual = payments.copy()
    trace = []
    staying = [p for k, p in preferred.items() if k not in converted]
    for rank in sorted({p.seniority for p in staying}):
        members = [p for p in staying if p.seniority == rank]
        claims = sum((p.preference for p in members), F(0))
        funded = min(remaining, claims)
        if claims:
            for p in members:
                preference[p.id] = funded * p.preference / claims
        remaining -= funded
        trace.append({"stage": "preference", "seniority": rank,
                      "claims": claims, "funded": funded, "remaining": remaining})
    weights = dict(common)
    caps = {}
    for k, p in preferred.items():
        if k in converted or p.participation != "none":
            weights[k] = p.common_equivalents
            if k not in converted and p.cap is not None:
                caps[k] = p.cap - preference[k]
    # Water-fill residual using successive cap breakpoints; capped holders leave
    # the pool before the excess is redistributed to remaining eligible shares.
    active = set(weights)
    while remaining and active:
        total_weight = sum((weights[k] for k in active), F(0))
        per_share = remaining / total_weight
        hitting = {k for k in active if k in caps and caps[k] / weights[k] <= per_share}
        if hitting:
            # Allocate at the first breakpoint, not all caps at once.
            per_share = min(caps[k] / weights[k] for k in hitting)
        step = {k: per_share * weights[k] for k in sorted(active)}
        distributed = sum(step.values(), F(0))
        for k, amount in step.items():
            residual[k] += amount
            if k in caps:
                caps[k] -= amount
        remaining -= distributed
        removed = {k for k in active if k in caps and caps[k] == 0}
        trace.append({"stage": "residual", "per_share": per_share,
                      "distributed": distributed, "capped_out": sorted(removed),
                      "remaining": remaining})
        active -= removed
        if not removed:
            break
    for k in payments:
        payments[k] = preference[k] + residual[k]
    assert sum(payments.values()) + remaining == net
    return {"converted": sorted(converted), "payouts": payments,
            "preference_payouts": preference, "residual_payouts": residual,
            "unallocated": remaining, "trace": trace}

def waterfall(obj):
    fields(obj, ["kind", "net_proceeds", "common", "preferred"], ["converted"])
    net = number(obj["net_proceeds"], "net_proceeds")
    c, p = parse_capitalization(obj["common"], obj["preferred"])
    fixed = frozenset(k for k,v in p.items() if v.election == "convert")
    optional = sorted(k for k,v in p.items() if v.election == "optional")
    if "converted" in obj:
        if not isinstance(obj["converted"], list) or any(not isinstance(k,str) for k in obj["converted"]):
            raise ValueError("converted must be an array of series identifiers")
        chosen = frozenset(obj["converted"])
        if len(chosen) != len(obj["converted"]) or not fixed <= chosen or not chosen <= fixed | set(optional):
            raise ValueError("explicit elections contradict capitalization")
        return {"status": "explicit", "profiles": [allocate(net,c,p,chosen)]}
    if len(optional) > MAX_OPTIONAL_CLASSES:
        raise ValueError(f"explicit elections required for more than {MAX_OPTIONAL_CLASSES} optional series")
    outcomes = {}
    for bits in product((False,True), repeat=len(optional)):
        chosen = fixed | frozenset(k for k,b in zip(optional,bits) if b)
        outcomes[chosen] = allocate(net,c,p,chosen)
    stable = []
    for chosen, result in outcomes.items():
        # Weak pure Nash equilibrium for a whole series choosing collectively.
        if all(result["payouts"][k] >= outcomes[chosen ^ {k}]["payouts"][k] for k in optional):
            stable.append(result)
    status = "unique" if len(stable)==1 else "multiple" if stable else "no_stable_profile"
    return {"status": status, "profiles_evaluated": len(outcomes), "profiles": stable}

def encode(obj):
    if isinstance(obj,F):
        return str(obj)
    if isinstance(obj,dict):
        return {k:encode(v) for k,v in obj.items()}
    if isinstance(obj,list):
        return [encode(v) for v in obj]
    return obj
