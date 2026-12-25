"""Private operator workflow for an explicitly selected evidence journal.

No browser credentials, source upload, automatic reviewer grant or approval.
Output contains private evidence: run only in the trusted operator environment.
"""
import argparse
from getpass import getpass
import json
from pathlib import Path
from .evidence_store import EvidenceStore, MAX_JSON

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal",help="journal path; for longitudinal, pinned local review packet path")
    sub=parser.add_subparsers(dest="command",required=True)
    inspect=sub.add_parser("inspect");inspect.add_argument("packet_id",type=int,nargs="?")
    history=sub.add_parser("history");history.add_argument("packet_id",type=int)
    review=sub.add_parser("review");review.add_argument("packet_id",type=int)
    review.add_argument("--previous",type=int);review.add_argument("--mapping",type=Path)
    review.add_argument("--decision",choices=("approve","unresolved"),required=True)
    review.add_argument("--reason",required=True)
    calc=sub.add_parser("calculate");calc.add_argument("packet_id",type=int);calc.add_argument("review_ids",nargs=2,type=int)
    read=sub.add_parser("read");read.add_argument("calculation_id",type=int)
    withdraw=sub.add_parser("withdraw");withdraw.add_argument("review_id",type=int);withdraw.add_argument("--reason",required=True)
    longitudinal=sub.add_parser("longitudinal",help="private review-only disclosure timeline (no journal or source rendering)")
    longitudinal.add_argument("--sha256",required=True)
    longitudinal.add_argument("--source-dir",type=Path,required=True)
    longitudinal.add_argument("--schedule",type=Path)
    longitudinal.add_argument("--schedule-sha256")
    longitudinal.add_argument("--supplement",type=Path)
    longitudinal.add_argument("--supplement-sha256")
    longitudinal.add_argument("--obligations",type=Path)
    longitudinal.add_argument("--obligations-sha256")
    rights=sub.add_parser("historical-rights",help="private review-only historical clause inventory")
    rights.add_argument("--sha256",required=True)
    rights.add_argument("--source-dir",type=Path,required=True)
    a=parser.parse_args()
    if a.command=="historical-rights":
        from .longitudinal_rights import load_rights
        print(json.dumps(load_rights(a.journal,a.sha256,a.source_dir),indent=2,allow_nan=False))
        return
    if a.command=="longitudinal":
        from .longitudinal_view import load_view, format_view
        view=load_view(a.journal,a.sha256,a.source_dir)
        reconciliation=(a.schedule,a.schedule_sha256,a.supplement,a.supplement_sha256)
        obligation_args=(a.obligations,a.obligations_sha256)
        if any(obligation_args) and not (all(obligation_args) and all(reconciliation)):
            parser.error("obligation mapping and digest require all reconciliation arguments")
        if any(reconciliation):
            if not all(reconciliation):parser.error("all four reconciliation arguments required")
            from .longitudinal_reconcile import load_reconciliation
            result=load_reconciliation(view,*reconciliation)
            if all(obligation_args):
                from .longitudinal_obligations import load_report
                result=load_report(view,result,*obligation_args,a.sha256)
                result["schedule_sha256"]=a.schedule_sha256
                result["supplement_sha256"]=a.supplement_sha256
            print(json.dumps(result,indent=2,allow_nan=False))
        else:
            print(format_view(view))
        return
    store=EvidenceStore(a.journal)
    token=getpass("Private journal credential: ")
    if a.command=="inspect":out=store.inspect(token,a.packet_id)
    elif a.command=="history":out=store.tranche_review_history(token,a.packet_id)
    elif a.command=="review":
        mapping=None
        if a.mapping:
            with a.mapping.open("rb") as f:raw=f.read(MAX_JSON+1)
            if len(raw)>MAX_JSON:parser.error("mapping too large")
            mapping=json.loads(raw)
        out=store.review_tranche(token,a.packet_id,mapping=mapping,decision=a.decision,reason=a.reason,expected_previous=a.previous)
    elif a.command=="calculate":out=store.calculate_tranche(token,a.packet_id,a.review_ids)
    elif a.command=="read":out=store.tranche_calculation(token,a.calculation_id)
    else:
        store.withdraw_tranche_review(token,a.review_id,a.reason);out={"withdrawn_review_id":a.review_id}
    print(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False))

if __name__=="__main__":main()
