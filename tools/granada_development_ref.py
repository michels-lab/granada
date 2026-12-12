#!/usr/bin/env python3
"""Compare a proposed or already published bounded development chain; no push."""
import argparse
import json
from pathlib import Path
from granada_engine import development_ref


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout",type=Path,required=True)
    parser.add_argument("--repository",required=True)
    parser.add_argument("--branch",required=True)
    parser.add_argument("--expected-head",required=True)
    parser.add_argument("--candidate-sha",required=True)
    parser.add_argument("--expect-path",action="append",help="Exact committed path; repeat for every changed file")
    parser.add_argument("--max-commits", type=int, default=1,
                        help="Allow at most 16 linear commits; exact --expect-path scope required for batches")
    parser.add_argument("--published-continuation",action="store_true",
                        help="Observe the already published candidate at its exact remote head; expected-head is the reviewed ancestor")
    args=parser.parse_args(argv)
    try:
        result=development_ref.compare(args.checkout,args.repository,args.branch,
                                       args.expected_head,args.candidate_sha,expected_paths=args.expect_path,
                                       max_commits=args.max_commits,published_continuation=args.published_continuation)
    except development_ref.RefError:
        result={"status":"review_required","findings":["invalid_development_ref_identity"],
                "observations_match":False,"push_allowed":False,"write_authorization":False,
                "dispatch_allowed":False,"claim_mutation_allowed":False,"production_hold":True}
    print(json.dumps(result,indent=2,ensure_ascii=True))
    return 0 if result["observations_match"] else 2


if __name__=="__main__":
    raise SystemExit(main())
