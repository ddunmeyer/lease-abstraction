# Lease Abstraction Pipeline

**Turn commercial lease PDFs into structured, reviewed lease data, with security enforced by AWS rather than by application code.**

[![CI](https://github.com/ddunmeyer/lease-abstraction/actions/workflows/ci.yml/badge.svg)](https://github.com/ddunmeyer/lease-abstraction/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![AWS CDK](https://img.shields.io/badge/AWS%20CDK-v2-FF9900?logo=amazonaws&logoColor=white)
![Amazon Bedrock](https://img.shields.io/badge/Amazon%20Bedrock-Nova%20Pro-232F3E?logo=amazonaws&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-demo%20UI-FF4B4B?logo=streamlit&logoColor=white)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Uploaded leases are scanned for malware, read with Textract, scrubbed of risky PII with Comprehend (plus a regex
backstop), and abstracted into 11 key terms by **Amazon Nova Pro** behind a **Bedrock Guardrail**. Any field the
model is unsure of goes to a person. Approved leases land in DynamoDB, and one-time alerts fire **90 and 30 days
before each renewal notice deadline**, the date that actually costs money when it is missed.

![Upload & track page: live pipeline tracker and summary cards](docs/images/upload.png)

> **Demo project.** Built by David Dunmeyer as an independent demo, branded **EMG**. It is not affiliated with or
> endorsed by any other company, and no third-party logo is included. All leases in `samples/` are synthetic: every name,
> address and number is made up.

## Highlights

- **Malware can't be read, even by an admin.** Files land in a quarantine bucket. A bucket policy denies
  `GetObject` until GuardDuty tags the file `NO_THREATS_FOUND`, and only GuardDuty can set that tag.
- **Risky PII never reaches the model.** Comprehend masks 7 risky types (SSN, bank, card, ID numbers) plus EINs.
  A regex backstop with checksums stops the lease if anything slips through, and the Guardrail is a third net.
- **The AI never has the final say when it is unsure.** Strict JSON output is validated against a schema (one
  retry). Fixed rules can only *lower* confidence. Any field under 0.85 sends the lease to human review.
- **Every approval is attributable.** The review API uses IAM auth (SigV4), and the approver is taken from the
  signed caller identity, never from the request body.
- **Nothing to configure for the UI.** The Streamlit app reads the stack outputs from CloudFormation.
- **Tested end to end on real AWS:** 7 synthetic leases (including a fake-SSN guaranty and a scanned page), an
  EICAR malware test, and unit tests that run in CI.

## Architecture

```mermaid
flowchart TD
    U["Streamlit app<br/>(local, your AWS creds)"] -->|"PutObject SSE-KMS<br/>uploads/{uuid}.pdf"| Q[("S3 lease-dev-quarantine<br/>30-day expiry")]
    Q -->|Object Created| R["λ register-upload<br/>status SCANNING"]
    Q -.->|scan + tag| GD["GuardDuty Malware<br/>Protection for S3"]
    GD -->|Scan Result event| EB["EventBridge rule"]
    EB --> SF{{"Step Functions<br/>lease-dev-pipeline"}}
    SF -->|THREATS_FOUND| INF["INFECTED + security alert<br/>file stays locked"]
    SF -->|"UNSUPPORTED / ACCESS_DENIED / FAILED"| SCF["SCAN_FAILED + security alert<br/>file stays locked"]
    SF -->|NO_THREATS_FOUND| CP["λ copy"] --> D[("S3 lease-dev-documents<br/>versioned")]
    D --> TX["Textract async<br/>text detection"] --> RAW[("S3 lease-dev-work<br/>raw/ (deleted right away)")]
    RAW --> CM["Comprehend DetectPiiEntities<br/>mask 7 risky types + EIN regex"] --> MSK[("S3 lease-dev-work<br/>masked/")]
    MSK --> RX{"Regex backstop<br/>SSN, routing, account,<br/>EIN, card + Luhn"}
    RX -->|found| BLK["BLOCKED_PII + security alert"]
    RX -->|clean| BR["Bedrock Nova Pro<br/>+ Guardrail, JSON schema, 1 retry"]
    BR -->|guardrail block| BLK2["BLOCKED_PII / BLOCKED_INJECTION"]
    BR --> G{"all fields<br/>≥ 0.85?"}
    G -->|yes| AP["λ auto-approve"]
    G -->|no| PR["PENDING_REVIEW<br/>+ reviewer SNS"]
    PR --> UI["Streamlit review queue"] -->|"SigV4 POST"| API["API Gateway (IAM auth)<br/>λ approve-api"]
    AP --> DB[("DynamoDB Leases<br/>KMS CMK")]
    API --> DB
    AP --> SCH["EventBridge Scheduler<br/>90d + 30d before<br/>renewal NOTICE deadline"]
    API --> SCH
    SCH --> RN["SNS renewal alerts"]
    SF -.-> CW["CloudWatch dashboard<br/>+ alarms to security SNS"]
```

**Built with:** AWS CDK (Python) · S3 · GuardDuty Malware Protection · EventBridge · Step Functions · Lambda
(Python 3.12, arm64) · Textract · Comprehend · Bedrock (Nova Pro + Guardrails) · DynamoDB · API Gateway ·
EventBridge Scheduler · SNS · KMS · CloudWatch · Streamlit

### Lease statuses

| Status | Meaning |
|---|---|
| `SCANNING` | In quarantine while GuardDuty scans it |
| `INFECTED` | Malware found. The file stays locked in quarantine and a security alert is sent |
| `SCAN_FAILED` | `UNSUPPORTED`, `ACCESS_DENIED`, `FAILED` (or anything unexpected). Locked, alert sent |
| `PROCESSING` | Clean copy in the documents bucket; Textract → masking → regex → Bedrock |
| `BLOCKED_PII` | Risky PII survived masking (regex) or the guardrail caught PII. Nothing more is sent to Bedrock |
| `BLOCKED_INJECTION` | The guardrail's prompt-attack filter blocked the document |
| `PENDING_REVIEW` | At least one field is under 0.85 confidence. The reviewer topic is notified |
| `APPROVED` | Stored; renewal alerts scheduled |
| `FAILED` | Unexpected error (an alarm fires) |

### Extracted fields

Each field has a `value`, a `confidence` (0 to 1) and a `page`: tenant, landlord, property address, lease start
date, lease end date, base rent, rent escalation, security deposit, renewal option & notice period, renewal
notice deadline, termination rights. Output is validated against a JSON schema (`lambdas/common/fields.py`) with
one retry. Fixed rules can only **lower** confidence: unparseable dates, end before start, deadline after expiry,
page out of range, missing values.

## The demo app

| Review queue | Lease portfolio |
|---|---|
| ![Review queue with flagged fields](docs/images/review.png) | ![Lease portfolio with renewal countdowns](docs/images/portfolio.png) |
| Low-confidence fields are flagged red with a confidence bar and page number. Dates are checked as you type, and **Approve** stays disabled until they are valid. | Countdown cards for the next renewal notice deadlines, a searchable table with the 90/30-day alert dates, and a correction form that reschedules the alerts. |

![Live pipeline: a sample lease goes from upload to approved in 23 seconds](docs/images/pipeline.png)

*A sample lease goes from upload to approved in 23 seconds, with its renewal alerts scheduled.*

1. **Upload & track:** drag in a PDF or click **Run** next to a built-in sample. A live tracker follows the
   lease through Uploaded → Malware scan → Read & OCR → Mask PII → AI extraction → Human review → Approved.
2. **Review queue:** fix anything wrong and approve. The approval goes through the IAM-authenticated API.
3. **Lease portfolio:** every approved lease, its notice deadline and its scheduled alerts.

The app only reads masked data from DynamoDB. It never opens documents or raw text.

## Quick start

### Prerequisites

- AWS CLI v2 with credentials for the target account (`aws sts get-caller-identity` should work)
- Node.js and the CDK CLI: `npm install -g aws-cdk`
- Python 3.12+
- Amazon Nova Pro (`amazon.nova-pro-v1:0`) available in Bedrock in `us-east-1`

```powershell
py -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

`cdk.json` points at `.venv\Scripts\python.exe` (Windows). On macOS or Linux, change `app` to
`.venv/bin/python app.py`.

### Deploy

```powershell
$env:AWS_PROFILE = '<your-profile>'
cdk bootstrap aws://<account-id>/us-east-1      # once per account and region
cdk deploy -c securityEmail=security@example.com -c reviewerEmail=reviewer@example.com
```

The emails are optional. SNS sends each address a confirmation email; click the link to start getting alerts.
`reviewerEmail` gets review requests **and** renewal alerts. To keep the subscriptions on every later deploy
without retyping them, put them in a git-ignored `alerts.local.json` next to `app.py`:

```json
{ "securityEmail": "security@example.com", "reviewerEmail": "reviewer@example.com" }
```

Resources use the prefix `lease-dev` (change it with `-c prefix=...`) and are all tagged
`Project=LeaseAbstraction`.

### Run the app

```powershell
.\.venv\Scripts\streamlit run streamlit_app\app.py
```

Run it from the project root so `.streamlit/config.toml` (the theme) is picked up. For least privilege, attach
the managed policy `lease-dev-streamlit-app` (stack output `StreamlitAppPolicyArn`) to a dedicated user or role
instead of using an admin profile.

### Upload from the CLI

The key must be `uploads/<uuid>.pdf` and the upload must use the project KMS key:

```powershell
$id = [guid]::NewGuid().ToString()
$key = aws cloudformation describe-stacks --stack-name LeaseAbstractionStack --query "Stacks[0].Outputs[?OutputKey=='KmsKeyArn'].OutputValue" --output text
aws s3api put-object --bucket lease-dev-quarantine --key "uploads/$id.pdf" --body samples\leases\lease_01_northwind.pdf --server-side-encryption aws:kms --ssekms-key-id $key
aws dynamodb get-item --table-name Leases --key "{\`"leaseId\`":{\`"S\`":\`"$id\`"}}" --query "Item.status.S"
```

### Approve from the CLI

```powershell
.\.venv\Scripts\python scripts\approve.py <leaseId> renewal_notice_deadline=2032-02-29 base_rent='$31,000.00 per month'
```

`POST /leases/{leaseId}/approve` with body `{"fields": {"<field>": "<value or null>"}}` (changed fields only).
The approver is recorded from the signed caller identity (`approvedBy`), with an audit trail of which fields
changed (`reviewHistory`, field names only). Calling it on an `APPROVED` lease is a correction and moves both
renewal schedules.

### Tear down

Nothing in the stack deletes itself. When you are done:

```powershell
cdk destroy
```

This empties and deletes the three buckets and deletes the `Leases` table, the schedules, the GuardDuty plan and
everything else in the stack. The KMS key is scheduled for deletion with the maximum 30-day waiting period, so it
can be recovered with `aws kms cancel-key-deletion` during that window.

## Testing

```powershell
.\.venv\Scripts\python -m pytest tests -q          # unit tests: regex backstop + masking (no AWS, runs in CI)
.\.venv\Scripts\python scripts\eval.py             # every sample end to end, PASS/FAIL per field
.\.venv\Scripts\python scripts\eval.py lease_06    # one sample
.\.venv\Scripts\python scripts\eicar_test.py       # the malware test file stays locked in quarantine
```

| Sample | What it tests | Expected |
|---|---|---|
| `lease_01_northwind` | clean, 2 pages, explicit deadline, early-termination clause | APPROVED |
| `lease_02_harborview` | clean, 4 pages, fields spread across pages | APPROVED |
| `lease_03_bluebird` | personal guaranty with a fake SSN (`078-05-1120`, the voided "Woolworth" sample) | SSN masked; APPROVED; 90-day alert skipped (already past) |
| `lease_04_summit` | page 2 is a scanned image (OCR) | APPROVED |
| `lease_05_crescent` | vague draft: no dates, rent "per Exhibit B" | PENDING_REVIEW |
| `lease_06_maplegrove` | clean, signed, 3 pages | APPROVED, alerts scheduled |
| `lease_07_ironbridge` | signed, but the renewal notice period and deposit are blank | PENDING_REVIEW |

Results on the deployed stack: **54/54** checks for samples 1-5, **12/12** and **7/7** for samples 6 and 7. The
EICAR test passed: the file was marked INFECTED in about 5 seconds, `GetObject` was denied, forging the clean tag
was denied, and nothing reached the documents bucket. Regenerate the PDFs with
`python samples/generate_samples.py` (pass a name to build just one).

The EICAR string is assembled in memory and never written to disk, so antivirus doesn't quarantine the test.

## Security design

- **Quarantine lock:** the bucket policy denies `GetObject` unless the object tag `GuardDutyMalwareScanStatus` is
  `NO_THREATS_FOUND`. It also denies anyone but the GuardDuty role from setting or removing that tag (on
  `PutObject` and `PutObjectTagging`). The deny applies to admins too.
- **Encryption:** one customer-managed KMS key (rotation on) for all buckets, DynamoDB and the three SNS topics.
  Every bucket denies writes with no encryption header, with SSE-S3, or with any other KMS key. It also denies
  non-TLS and TLS < 1.2 requests, and blocks all public access.
- **Versioning** on the documents bucket. The work bucket is **unversioned**, so deleting raw text is a real
  delete. Raw text is deleted as soon as the masked copy is written, with a 1-day lifecycle rule on `raw/` as a
  safety net.
- **PII:** Comprehend masks SSN, bank account, bank routing, ITIN, driver's licence, passport and card numbers,
  and a regex masks EINs (Comprehend has no EIN type). Names and addresses are kept on purpose. The regex
  backstop (SSN, ABA-checksummed routing numbers, account numbers near "account/acct/a/c", EIN, Luhn-valid
  cards) blocks the lease if anything survives. The Bedrock Guardrail blocks prompt attacks (HIGH) and the same
  7 PII types as a second net.
- **No PII at rest:** DynamoDB stores fields extracted from masked text only. S3 keys are random UUIDs.
- **Least-privilege IAM:** each Lambda has its own role scoped to the exact actions and key prefixes it needs.
  The Streamlit policy allows uploads, status reads and the approve call only.
- **Logs:** JSON logs with ids, statuses, counts and PII *types* only. Step Functions logs at ERROR without
  execution data, and states pass only ids, keys and routing flags (no text or field values). SNS alerts carry
  lease id, status and reason code.

## Monitoring

CloudWatch dashboard **`lease-dev-pipeline`**. Alarms go to the security topic: `sfn-failures`, `sfn-timeouts`,
`infected`, `scan-failed`, `blocked-pii`, `bedrock-errors` (3+ in 5 minutes), `review-backlog` (5+ pending for an
hour) and `stuck-in-pipeline` (SCANNING/PROCESSING over an hour). Custom metrics are in the `LeaseAbstraction`
namespace (EMF from the Lambdas, backlog computed every 15 minutes).

## Rough monthly cost

us-east-1 list prices, checked against the AWS Price List API on 2026-12-08, for **100 leases a month, 10 pages
each (~30,000 characters per lease)**:

| Item | Basis | ≈ $/month |
|---|---|---|
| Textract DetectDocumentText | 1,000 pages × $1.50 / 1,000 | 1.50 |
| Comprehend DetectPiiEntities | 3,000 units/lease × $0.0001 | 3.00 |
| Bedrock Nova Pro | ~9K in × $0.0008/1K + ~0.7K out × $0.0032/1K, plus retries | 1.20 |
| Bedrock Guardrail | 30 text units/lease × ($0.15 prompt attack + $0.10 PII) / 1K | 0.75 |
| GuardDuty Malware Protection S3 | $0.09/GB scanned + $0.000215/object | 0.05 |
| KMS | 1 key + requests (S3 bucket keys on) | 1.10 |
| CloudWatch | dashboard $3, 8 alarms $0.80, custom metrics/logs ~$1.50 | 5.30 |
| Lambda, Step Functions, DynamoDB, S3, API GW, SNS, Scheduler | mostly free tier at this volume | < 0.50 |
| **Total** | | **≈ $13** |

The fixed floor with zero uploads is about $6 (KMS key, dashboard, alarms, the 15-minute backlog metric). Each
10-page lease adds about $0.065.

## Known limits

- The model's confidence is self-reported. The fixed rules and the 0.85 gate route doubtful leases to a person,
  but they are not a guarantee. In testing, the model silently "corrected" a typo'd date in the source and
  reported 0.90 confidence; checking that extracted dates appear in the source text is a planned safeguard.
- The guardrail's prompt-attack filter at HIGH can flag unusual legal text. A legitimate lease blocked as
  `BLOCKED_INJECTION` is a signal to lower the strength to MEDIUM in `infra/stack.py`.
- Renewal alerts are sent at 14:00 UTC. An alert date already in the past is skipped and recorded in
  `alertsSkipped`.
- The demo UI uses local IAM credentials. In production it would sit behind Cognito or SSO.
- Textract keeps results retrievable by job id for 7 days on its side (AWS behaviour). No Textract output bucket
  is used.

## Repository layout

```
app.py, cdk.json            CDK app entry point (Python)
infra/stack.py              the whole stack: KMS, S3, GuardDuty, Step Functions, Lambda, API, Scheduler, monitoring
lambdas/                    Lambda handlers (Python 3.12, arm64); common/ holds the shared modules
statemachine/               exported Step Functions definition (reference copy; CDK is the source of truth)
streamlit_app/              demo app: app.py, views/ (pages) and lease_ui/ (AWS calls and design system)
samples/                    generate_samples.py, leases/*.pdf, expected/*.json
scripts/                    eval.py, eicar_test.py, approve.py, export_asl.py
tests/                      unit tests for the regex backstop and masking
docs/ENGINEERING_NOTES.md   how it was built and tested, problems found and fixed, design FAQ
```

## Further reading

[docs/ENGINEERING_NOTES.md](docs/ENGINEERING_NOTES.md) walks through each step of the pipeline and why it is
built that way, the ten problems testing caught (including a real encryption gap), the full test results and a
demo walkthrough.

## License

[MIT](LICENSE) © 2026 David Dunmeyer
