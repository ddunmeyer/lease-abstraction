"""Approve (or correct) a lease from the command line via the IAM-authenticated approve API.

Usage:
  python scripts/approve.py <leaseId>                                  # approve as-is
  python scripts/approve.py <leaseId> base_rent="$31,000.00 per month" renewal_notice_deadline=2032-02-29
  python scripts/approve.py <leaseId> termination_rights=               # empty value clears a field
"""
import json
import pathlib
import sys

import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _aws  # noqa: E402


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    lease_id = sys.argv[1]
    fields = {}
    for arg in sys.argv[2:]:
        name, _, value = arg.partition("=")
        fields[name] = value or None
    url = _aws.outputs()["ApproveApiUrl"].rstrip("/") + f"/leases/{lease_id}/approve"
    body = json.dumps({"fields": fields})
    req = AWSRequest(method="POST", url=url, data=body, headers={"Content-Type": "application/json"})
    SigV4Auth(_aws.session.get_credentials().get_frozen_credentials(), "execute-api", _aws.REGION).add_auth(req)
    resp = requests.post(url, data=body, headers=dict(req.headers), timeout=30)
    print(resp.status_code, json.dumps(resp.json(), indent=2))
    sys.exit(0 if resp.ok else 1)


if __name__ == "__main__":
    main()
