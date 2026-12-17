"""Upload the EICAR anti-malware TEST string and prove it stays locked in quarantine.

EICAR is a harmless, industry-standard test file that every scanner reports as malware.
The string is assembled in memory (never written to disk) because Windows Defender would
quarantine a file containing it.

Checks:
  1. status becomes INFECTED
  2. GetObject on the quarantined object is denied (bucket policy)
  3. Writing the GuardDutyMalwareScanStatus=NO_THREATS_FOUND tag ourselves is denied
  4. Nothing was copied to the documents bucket
"""
import pathlib
import sys

from botocore.exceptions import ClientError

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _aws  # noqa: E402

# the 68-byte EICAR test string, split so no file on disk contains it verbatim
_PARTS = ["X5O!P%@AP[4\\PZX54(P^)7CC)7}$", "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"]


def result(name: str, ok: bool, detail: str = "") -> bool:
    print(f"  {'PASS' if ok else 'FAIL'}  {name}  {detail}")
    return ok


def main():
    out = _aws.outputs()
    s3 = _aws.session.client("s3")
    data = "".join(_PARTS).encode("ascii")
    lease_id = _aws.upload(out, data)
    key = f"uploads/{lease_id}.pdf"
    print(f"Uploaded EICAR test file as {key}; waiting for GuardDuty ...")
    item = _aws.wait_for(out, lease_id, timeout=600)

    ok = result("status is INFECTED", item["status"] == "INFECTED", item["status"])

    try:
        s3.get_object(Bucket=out["QuarantineBucket"], Key=key)
        ok &= result("GetObject denied", False, "object was readable!")
    except ClientError as e:
        ok &= result("GetObject denied", e.response["Error"]["Code"] == "AccessDenied", e.response["Error"]["Code"])

    try:
        s3.put_object_tagging(Bucket=out["QuarantineBucket"], Key=key, Tagging={"TagSet": [
            {"Key": "GuardDutyMalwareScanStatus", "Value": "NO_THREATS_FOUND"}]})
        ok &= result("cannot forge clean tag", False, "tag write succeeded!")
    except ClientError as e:
        ok &= result("cannot forge clean tag", e.response["Error"]["Code"] == "AccessDenied",
                     e.response["Error"]["Code"])

    try:
        s3.head_object(Bucket=out["DocumentsBucket"], Key=f"documents/{lease_id}.pdf")
        ok &= result("not copied to documents bucket", False, "copy exists!")
    except ClientError as e:
        ok &= result("not copied to documents bucket", e.response["Error"]["Code"] in ("404", "NoSuchKey"),
                     e.response["Error"]["Code"])

    print("\nEICAR test " + ("PASSED" if ok else "FAILED"))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
