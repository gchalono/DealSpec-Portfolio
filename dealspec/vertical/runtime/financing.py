"""Exact, stipulated financing arithmetic; not a contractual interpretation.

The production solver partitions the positive pricing denominator into
piecewise-affine intervals. The frozen oracle is not imported or modified.
All quantities internally represent common equivalents unless labeled legal shares.
"""
from fractions import Fraction as F
import re
from .economic_oracle import fields, identifier, encode

MAX_ROWS=100
MAX_NUMBER_CHARS=80

def n(v, name, positive=False):
    if (type(v) not in (int,str,F) or (type(v) is int and v.bit_length()>260)
            or (type(v) is F and max(v.numerator.bit_length(),v.denominator.bit_length())>260)
            or (type(v) is str and (len(v)>MAX_NUMBER_CHARS or not re.fullmatch(r"[0-9]+(?:[./][0-9]+)?",v)))):
        raise ValueError(f"{name}: bounded exact rational required")
    try: q=F(v)
    except (ValueError,ZeroDivisionError,OverflowError):
        raise ValueError(f"{name}: invalid number") from None
    if q<0 or (positive and q==0):
        raise ValueError(f"{name}: invalid sign")
    return q

def rows(items, required, optional=()):
    if not isinstance(items,list) or len(items)>MAX_ROWS:
        raise ValueError("invalid row count")
    for row in items:
        fields(row,required,optional)
        identifier(row["id"])
        yield row

def _instrument(row):
    fields(row,["id","holder","security_class","type","principal","ratio","discount_rate","cap"],
           ["cap_basis","fixed_cap_equivalents","annual_interest_rate","accrual_days","day_count"])
    for key in ("id","holder","security_class"):identifier(row[key])
    principal=n(row["principal"],"principal",True)
    ratio=n(row["ratio"],"ratio",True)
    terms={"annual_interest_rate","accrual_days","day_count"}
    if row["type"]=="safe":
        if terms&row.keys():raise ValueError("SAFE cannot accrue note interest")
        interest=F(0)
    elif row["type"]=="note":
        if not terms<=row.keys():raise ValueError("explicit note interest required")
        days=row["accrual_days"];basis=row["day_count"]
        if type(days) is not int or not 0<=days<=36500 or type(basis) is not int or basis not in (360,365):
            raise ValueError("unsupported day count")
        interest=principal*n(row["annual_interest_rate"],"interest rate")*F(days,basis)
    else:raise ValueError("unsupported converting instrument")
    discount=n(row["discount_rate"],"discount")
    if discount>=1:raise ValueError("discount must be below 100%")
    cap=row["cap"]
    fixed=None; basis=row.get("cap_basis")
    if cap is None:
        if "cap_basis" in row or "fixed_cap_equivalents" in row:raise ValueError("basis without cap")
    else:
        cap=n(cap,"cap",True)
        if basis not in ("pre_money_including_topup","pre_money_excluding_topup","post_money_excluding_topup","post_money_including_topup","fixed"):
            raise ValueError("explicit supported cap basis required")
        if basis=="fixed":fixed=n(row.get("fixed_cap_equivalents"),"fixed cap basis",True)
        elif "fixed_cap_equivalents" in row:raise ValueError("fixed basis not applicable")
    return row,principal,interest,ratio,discount,cap,basis,fixed

def financing_round(request):
    """Return conditional modeled allocations, or unresolved; malformed inputs raise."""
    fields(request,["currency","pre_money","existing","pool","purchases","instruments",
                    "pricing_basis","pool_convention","fractional_shares"])
    if request["currency"]!="USD":raise ValueError("only single-currency USD supported")
    if request["pricing_basis"]!="including_conversions_and_topup":
        raise ValueError("unsupported pricing denominator; no default")
    if request["fractional_shares"] not in ("allow_exact","require_whole"):
        raise ValueError("explicit fraction policy required")
    v=n(request["pre_money"],"pre_money",True); p=n(request["pool"],"pool")
    existing={}; investors={}; instruments={}; seen=set()
    def unique(row):
        key=row["id"]
        if key in seen or key=="pool":raise ValueError("duplicate or reserved position ID")
        seen.add(key)
        for k in ("holder","security_class"):identifier(row[k])
        return key
    for r in rows(request["existing"],["id","holder","security_class","legal_shares","ratio"]):
        key=unique(r); qty=n(r["legal_shares"],"legal shares",True); ratio=n(r["ratio"],"ratio",True)
        existing[key]=(r,qty,ratio)
    if not existing:raise ValueError("existing positions required")
    s=sum((qty*ratio for _,qty,ratio in existing.values()),p)
    for r in rows(request["purchases"],["id","holder","security_class","cash","ratio"]):
        key=unique(r); investors[key]=(r,n(r["cash"],"cash",True),n(r["ratio"],"ratio",True))
    cash=sum((q for _,q,_ in investors.values()),F(0))
    if not cash:raise ValueError("new cash required")
    if not isinstance(request["instruments"],list) or len(request["instruments"])>MAX_ROWS:
        raise ValueError("invalid instruments")
    for r in request["instruments"]:
        parsed=_instrument(r);key=unique(r);instruments[key]=parsed
    # A class must have one common-equivalent conversion ratio at this
    # financing event. Distinct negotiated conversion rights require distinct
    # explicitly identified classes; do not average inconsistent positions.
    ratios={}
    for row,ratio in [(r,q) for r,_,q in existing.values()]+[(r,q) for r,_,q in investors.values()]+[(x[0],x[3]) for x in instruments.values()]:
        c=row["security_class"]
        if c in ratios and ratios[c]!=ratio:
            return {"status":"unresolved","reason":"inconsistent_security_class_conversion_ratio"}
        ratios[c]=ratio
    pool=request["pool_convention"]
    fields(pool,["kind","amount"])
    amount=n(pool["amount"],"pool expansion or target")
    if pool["kind"]=="fixed_topup":
        regimes=[(F(0),None,F(0),amount)]
    elif pool["kind"]=="post_money_minimum":
        a=amount*(1+cash/v)
        if a>=1:return {"status":"unresolved","reason":"infeasible_pool_target"}
        if a==0:regimes=[(F(0),None,F(0),F(0))]
        else:regimes=[(F(0),p/a,F(0),F(0)),(p/a,None,a,-p)]
    else:raise ValueError("unsupported pool convention")
    # D is inclusive pre-money common-equivalent capitalization.
    # Each quote is affine in D; choose the greater share count (lower price).
    solutions=set();continuum=False
    for lo,hi,xa,xb in regimes:
        lines={}
        for key,(_,principal,interest,ratio,discount,cap,basis,fixed) in instruments.items():
            a=principal+interest
            alternatives={"round" if discount==0 else "discount":(a/(v*(1-discount)),F(0))}
            if cap is not None:
                cap_line={"pre_money_including_topup":(xa,s+xb),
                          "pre_money_excluding_topup":(F(0),s),
                          "post_money_excluding_topup":(1-xa,-xb),
                          "post_money_including_topup":(F(1),F(0)),
                          "fixed":(F(0),fixed)}[basis]
                alternatives["cap"]=(a*cap_line[0]/cap,a*cap_line[1]/cap)
            lines[key]=alternatives
        cuts={lo}
        if hi is not None:cuts.add(hi)
        for variants in lines.values():
            if len(variants)==2:
                (a,b),(c,d)=variants.values()
                if a!=c:
                    cross=(d-b)/(a-c)
                    if cross>lo and (hi is None or cross<hi):cuts.add(cross)
        cuts=sorted(cuts)
        intervals=list(zip(cuts,cuts[1:]))
        if hi is None:intervals.append((cuts[-1],None))
        # Include zero-width regimes only as their endpoint; neighboring
        # regimes handle all positive roots. Continuous equations at ties.
        for left,right in intervals:
            probe=(left+right)/2 if right is not None else left+1
            selected=[max(options.values(),key=lambda line:line[0]*probe+line[1]) for options in lines.values()]
            slope=1-xa-sum((a for a,b in selected),F(0))
            intercept=s+xb+sum((b for a,b in selected),F(0))
            if not slope:
                if not intercept and (right is None or right>max(left,F(0))):continuum=True
                continue
            d=intercept/slope
            if d<=0 or d<left or (right is not None and d>right):continue
            x=xa*d+xb
            values={key:max(a*d+b for a,b in variants.values()) for key,variants in lines.items()}
            if x>=0 and all(q>0 for q in values.values()) and d==s+x+sum(values.values()):
                solutions.add((d,x,tuple(sorted(values.items()))))
    if continuum or len(solutions)!=1:
        return {"status":"unresolved","reason":"nonunique_or_no_positive_finite_solution","finite_solutions":len(solutions)}
    d,x,conv=next(iter(solutions));converted=dict(conv)
    price=v/d
    positions={};conversion_details={}
    def position(key,r,qty,ratio):
        positions[key]={"holder":r["holder"],"security_class":r["security_class"],
                        "legal_shares":qty,"common_equivalents_per_share":ratio,"common_equivalents":qty*ratio}
    for key,(r,qty,ratio) in existing.items():position(key,r,qty,ratio)
    for key,(r,c,ratio) in investors.items():
        position(key,r,c/price/ratio,ratio)
        positions[key].update(cash=c,price_per_legal_share=price*ratio)
    for key,(r,principal,interest,ratio,discount,cap,basis,fixed) in instruments.items():
        equivalents=converted[key];qty=equivalents/ratio;position(key,r,qty,ratio)
        amount=principal+interest; conversion_price=amount/qty
        conversion_details[key]={"principal":principal,"interest":interest,"amount":amount,
                                 "price_per_legal_share":conversion_price,"legal_shares":qty,
                                 "security_class":r["security_class"],"common_equivalents":equivalents}
    if request["fractional_shares"]=="require_whole" and (
            (p+x).denominator!=1 or any(row["legal_shares"].denominator!=1 for row in positions.values())):
        return {"status":"unresolved","reason":"fractional_issuance_requires_contractual_rounding"}
    fd=sum((r["common_equivalents"] for r in positions.values()),p+x)
    if fd!=d+cash/price or sum(converted.values())+s+x!=d:
        raise ArithmeticError("capitalization does not reconcile")
    ownership={key:r["common_equivalents"]/fd for key,r in positions.items()}
    ownership["pool"]=(p+x)/fd
    if sum(ownership.values())!=1:raise ArithmeticError("ownership does not reconcile")
    holder_ownership={}
    for key,r in positions.items():
        holder_ownership[r["holder"]]=holder_ownership.get(r["holder"],F(0))+ownership[key]
    return encode({"status":"modeled","currency":"USD","valuation_convention":"pre-money inclusive of conversion and pool topup; post equals pre plus new cash",
                   "pre_money":v,"new_cash":cash,"post_money":v+cash,"price_per_common_equivalent":price,
                   "pre_money_fd":d,"post_money_fd":fd,"pool_topup":x,"unallocated_pool":p+x,
                   "positions":positions,"conversions":conversion_details,"ownership":ownership,
                   "holder_ownership":holder_ownership,"pool_ownership":ownership["pool"],
                   "assumptions":"All supplied instruments convert in this event; class destinations and ratios stipulated; no operative rights or closing determination."})

def financing_round_from_valuation(request):
    """Price a stipulated round from one explicit pre- or post-money value.

    Supported post-money convention is exactly pre-money plus the cash in the
    supplied purchases. Converted principal is not added again. This adapter
    does not infer a valuation basis or legal capitalization convention.
    """
    fields(request,["currency","valuation_basis","valuation","existing","pool","purchases",
                    "instruments","pricing_basis","pool_convention","fractional_shares"])
    basis=request["valuation_basis"]
    if basis not in ("pre_money","post_money"):
        raise ValueError("explicit pre_money or post_money valuation basis required")
    value=n(request["valuation"],"valuation",True)
    if basis=="pre_money":
        pre=value
    else:
        # Validate the same literal purchase rows as the main solver before
        # deriving the pre-money input. The solver performs all other checks.
        purchases=list(rows(request["purchases"],["id","holder","security_class","cash","ratio"]))
        cash=sum((n(row["cash"],"cash",True) for row in purchases),F(0))
        if not cash:return {"status":"unresolved","reason":"new_cash_required"}
        pre=value-cash
        if pre<=0:return {"status":"unresolved","reason":"post_money_not_greater_than_new_cash"}
    normalized={"currency":request["currency"],"pre_money":str(pre),"existing":request["existing"],
                "pool":request["pool"],"purchases":request["purchases"],"instruments":request["instruments"],
                "pricing_basis":request["pricing_basis"],"pool_convention":request["pool_convention"],
                "fractional_shares":request["fractional_shares"]}
    result=financing_round(normalized)
    if result["status"]!="modeled":return result
    result["valuation_input"]={"basis":basis,"amount":encode(value),
                               "derived_pre_money":encode(pre),
                               "convention":"post-money equals pre-money plus supplied new cash"}
    return result

def anti_dilution(request):
    fields(request,["method","old_conversion_price","original_issue_price","new_issue_price","new_equivalents","exempt","denominator"])
    old=n(request["old_conversion_price"],"old price",True);original=n(request["original_issue_price"],"original",True)
    issue=n(request["new_issue_price"],"issue price",True);qty=n(request["new_equivalents"],"new equivalents")
    method=request["method"]
    if type(request["exempt"]) is not bool:raise ValueError("explicit exemption determination required")
    if method in ("broad_weighted_average","narrow_weighted_average"):
        denominator=n(request["denominator"],"stipulated contractual denominator",True)
    elif method in ("full_ratchet","none"):
        if request["denominator"] is not None:raise ValueError("denominator not applicable")
        denominator=None
    else:raise ValueError("unsupported anti-dilution method")
    triggered=bool(qty and issue<old and not request["exempt"] and method!="none")
    cp=old
    if triggered:cp=issue if method=="full_ratchet" else (old*denominator+issue*qty)/(denominator+qty)
    return encode({"status":"modeled","triggered":triggered,"conversion_price":cp,"conversion_ratio":original/cp})

def participation(request):
    fields(request,["eligible_equivalents","contractual_denominator","total_new_equivalents","price_per_equivalent"])
    eligible=n(request["eligible_equivalents"],"eligible");den=n(request["contractual_denominator"],"denominator",True)
    total=n(request["total_new_equivalents"],"total");price=n(request["price_per_equivalent"],"price",True)
    if eligible>den:raise ValueError("eligible exceeds denominator")
    q=eligible/den*total
    return encode({"status":"modeled","participation_fraction":eligible/den,"purchase_equivalents":q,"purchase_cash":q*price})
