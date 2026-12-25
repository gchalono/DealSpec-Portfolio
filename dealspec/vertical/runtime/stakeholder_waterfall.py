"""Stakeholder allocation over the existing frozen-compatible waterfall runtime.

All supplied positions are stipulated to participate within their group. No
conversion elections, option exercising, or legal distribution rights inferred.
"""
from fractions import Fraction as F
from .economic_oracle import fields, identifier, parse_capitalization, waterfall, encode
from .materiality import allocation_reconciliation
from .financing import n

def distributions(request, holdings):
    """Bind class allocations to exact stakeholder-equivalent balances.

    holdings[group][holder] is common-equivalent balance. Group totals must
    reconcile to the oracle's actual conversion equivalent weights (preferred)
    or common balances. Different within-class entitlement is unsupported.
    """
    fields(request,["kind","net_proceeds","common","preferred"],["converted"])
    if request["kind"]!="waterfall":raise ValueError("waterfall required")
    common,preferred=parse_capitalization(request["common"],request["preferred"])
    weights={**common,**{k:p.common_equivalents for k,p in preferred.items()}}
    if not isinstance(holdings,dict) or set(holdings)!=set(weights):
        raise ValueError("holdings must cover exactly the payout groups")
    split={}
    for group,total in weights.items():
        members=holdings[group]
        if not isinstance(members,dict) or not members or len(members)>1000:
            raise ValueError("nonempty bounded holder map required")
        split[group]={identifier(holder):n(q,"holder equivalents",True) for holder,q in members.items()}
        if sum(split[group].values())!=total:raise ValueError("holder balances do not reconcile to payout group")
    result=waterfall(request);net=n(request["net_proceeds"],"net")
    reconciliation=allocation_reconciliation(result,net,set(weights))
    if not result["profiles"] or any(r["status"]!="complete" for r in reconciliation):
        return {"status":"unresolved","reason":"incomplete_or_no_stable_allocation"}
    profiles=[]
    for profile in result["profiles"]:
        by_holder={};by_group={}
        for key,payout in profile["payouts"].items():
            by_group[key]={h:payout*q/weights[key] for h,q in split[key].items()}
            for holder,amount in by_group[key].items():by_holder[holder]=by_holder.get(holder,F(0))+amount
        if sum(by_holder.values())!=net:raise ArithmeticError("stakeholder payouts do not conserve cash")
        profiles.append({"converted":profile["converted"],"group_payouts":profile["payouts"],
                         "payouts_by_group_and_holder":by_group,"holder_payouts":by_holder})
    ranges={holder:[min(p["holder_payouts"][holder] for p in profiles),
                    max(p["holder_payouts"][holder] for p in profiles)] for holder in profiles[0]["holder_payouts"]}
    return encode({"status":"modeled_range" if any(a!=b for a,b in ranges.values()) else "modeled",
                   "net_proceeds":net,"profiles":profiles,"holder_ranges":ranges,
                   "assumptions":"Stipulated pro rata sharing within each homogeneous payout group; collective optional series elections; no unallocated pool payout."})

def compare_scenarios(approved, proposed, holdings_approved, holdings_proposed, exits, holder):
    """Compare conditional holder payout ranges, not expected loss."""
    identifier(holder)
    if not isinstance(exits,list) or not 1<=len(exits)<=100:
        raise ValueError("explicit bounded exit scenarios required")
    if "net_proceeds" in approved or "net_proceeds" in proposed:
        raise ValueError("net proceeds supplied by scenarios only")
    outcomes=[]
    for amount in exits:
        net=n(amount,"net proceeds")
        a=distributions({**approved,"net_proceeds":net},holdings_approved)
        b=distributions({**proposed,"net_proceeds":net},holdings_proposed)
        if a["status"]=="unresolved" or b["status"]=="unresolved" or holder not in a.get("holder_ranges",{}) or holder not in b.get("holder_ranges",{}):
            outcomes.append({"net":net,"status":"unresolved"});continue
        al,ah=map(F,a["holder_ranges"][holder]);bl,bh=map(F,b["holder_ranges"][holder])
        outcomes.append({"net":net,"status":"modeled","approved":[al,ah],"proposed":[bl,bh],
                         "adverse_range":[max(F(0),al-bh),max(F(0),ah-bl)]})
    return encode({"status":"modeled" if all(x["status"]=="modeled" for x in outcomes) else "unresolved",
                   "holder":holder,"scenarios":outcomes,"assumptions":"Independent extrema across stipulated profiles; not probabilities or legal materiality."})
