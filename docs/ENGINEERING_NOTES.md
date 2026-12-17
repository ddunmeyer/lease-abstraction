# Engineering Notes: Build, Testing and Lessons Learned

How the pipeline was built, what was tested, what broke and how it was fixed. Built and deployed 2026-12-08 in
us-east-1 with resource prefix `lease-dev`.

---

## 1. Summary

> Commercial lease PDFs go into a **quarantine S3 bucket**. **GuardDuty Malware Protection for S3** scans each
> one and tags it. A bucket policy makes the file unreadable unless that tag says `NO_THREATS_FOUND`, and only
> GuardDuty may write the tag. EventBridge catches the scan result and starts a **Step Functions** workflow.
> Clean files are copied to a documents bucket. **Textract** reads all pages, including scanned ones.
> **Comprehend** masks only the risky identifiers (SSN, bank, routing, tax ID, licence, passport, card), keeping
> names and addresses because those are fields we need. A **regex backstop** blocks the lease if anything
> slipped through, so nothing reaches the model. **Amazon Nova Pro** behind a **Bedrock Guardrail** returns
> strict JSON for 11 fields, each with value, confidence and page. The JSON is schema-validated with one retry.
> If every field is ≥ 0.85 confidence it is auto-approved; otherwise a person reviews it in a Streamlit app,
> which calls an **IAM-authenticated API**. Approval writes to **DynamoDB** and creates two one-time
> **EventBridge Scheduler** alerts, 90 and 30 days before the **renewal notice deadline**. **CloudWatch**
> alarms cover every failure and security outcome. Everything is CDK in Python, encrypted with one
> customer-managed KMS key.
>
> Testing: 35 unit tests, an eval of 5 synthetic leases (54/54 field checks passed), an EICAR malware test,
> approve/correct API tests, and a PII stress test. Testing found one real gap: unencrypted uploads were
> being accepted. I fixed the bucket policy and proved it with a 5-case test.

---

## 2. Pre-flight checks (before writing code)

| Check | What I found | What I did |
|---|---|---|
| AWS credentials | Confirmed which identity and account the CLI was using with `aws sts get-caller-identity` (one profile's SSO session had expired). | Pinned a named profile with `AWS_PROFILE` for every command. |
| Nova Pro access | Model `amazon.nova-pro-v1:0` ACTIVE and AUTHORIZED. | Made a real 10-token test call (replied "OK."), not just a listing check. |
| Bucket names | S3 names are global. `lease-dev-quarantine/documents/work` were all free (HeadBucket 404 = free, 403 = taken). | Used those names. |
| CDK bootstrap | Not bootstrapped (`CDKToolkit` stack missing). | Ran `cdk bootstrap` right before the first deploy. |
| Existing GuardDuty | Another project already had a malware plan on a different bucket. | Read that plan's IAM role policy and used it as the template for the new role, so the permissions were known to work. One plan per bucket means no conflict. |

**Lesson:** check the things that block a deploy (credentials, model access, global names, bootstrap) before
building, not halfway through.

---

## 3. Walk-through of the flow and why each piece is built that way

### Step 1: Quarantine bucket
- **The lock** is three **Deny** statements in the bucket policy. Deny beats any Allow, so even admins are
  bound by them:
  1. `DenyReadUnlessScannedClean`: deny `GetObject` when tag `GuardDutyMalwareScanStatus` ≠ `NO_THREATS_FOUND`.
     An untagged (still scanning) object is also unreadable.
  2. `OnlyGuardDutyMaySetScanTag`: deny `PutObject` and `PutObjectTagging` whenever the request carries that
     tag key (`s3:RequestObjectTagKeys`). This stops an app from uploading a file pre-tagged as clean.
  3. `OnlyGuardDutyMayRemoveScanTag`: deny deleting tags.
  - All three exempt only the GuardDuty role, via `ArnNotEquals aws:PrincipalArn`.
- **Expiry:** a lifecycle rule expires objects after 30 days.
- **The malware plan:** `AWS::GuardDuty::MalwareProtectionPlan` with tagging `ENABLED`. Its role trusts
  `malware-protection-plan.guardduty.amazonaws.com` and can only touch this bucket and the KMS key.

### Step 2: Scan result routing
- An EventBridge rule on detail-type `GuardDuty Malware Protection Object Scan Result` starts the state machine.
- The first state (`prepare`) normalises the event:
  - It validates the key is `uploads/<uuid>.pdf`.
  - **Any unknown status is mapped to `FAILED`**, so the default branch can only ever lock, never pass a file through.
- `NO_THREATS_FOUND` → copy. `THREATS_FOUND` → `INFECTED`. Everything else → `SCAN_FAILED`. Both bad
  branches send an SNS alert and end the run. The file never moves.
- **Race condition handled:** the scan event can arrive a moment before the tag is visible, which would make
  the copy hit AccessDenied. The copy Lambda retries with backoff, and Step Functions retries on top of that.
- **How a lease gets its first status:** a separate EventBridge rule on S3 "Object Created" writes it as
  `SCANNING`. It uses a conditional put (`attribute_not_exists`) so it can never overwrite a later status.

### Step 3: Textract
- Async `StartDocumentTextDetection`, then a Step Functions **Wait → Check → Choice loop** (10 s,
  15-minute cap). It handles multi-page and image-only pages; the scanned page in sample 4 was read correctly.
- Text is grouped per page with `[[PAGE n]]` markers so the model can cite page numbers.

### Step 4: Comprehend masking
- Text is chunked under **90 KB** on newline boundaries. The limit is 100 KB of UTF-8, so chunks are
  measured in bytes, not characters. Offsets are mapped back to the full text.
- **Only 7 types are masked**: SSN, BANK_ACCOUNT_NUMBER, BANK_ROUTING, ITIN, DRIVER_ID, PASSPORT_NUMBER,
  CREDIT_DEBIT_NUMBER. NAME and ADDRESS are deliberately left alone.
- **EINs:** Comprehend has no EIN type, so a regex masks `NN-NNNNNNN` → `[TAX_ID]`. Without this, any lease
  listing a company's EIN would always be blocked by step 5.
- **Raw text is deleted right away:** the masked copy is written first, then the raw file is deleted. The
  work bucket is **unversioned**, so the delete is real. A 1-day lifecycle on `raw/` is the safety net.

### Step 5: Regex backstop
The check covers:
- **SSN:** dashed or spaced 3-2-4, excluding never-issued areas 000, 666 and 9xx. Bare 9 digits count only
  when labelled "SSN".
- **Routing numbers:** 9 digits, which must pass the **ABA checksum** and a valid Fed prefix. Without that, any
  9-digit number would trip it.
- **Account numbers:** 6–17 digits within ~20 characters of "account", "acct" or "a/c". Already-masked
  `[...]` labels are skipped.
- **EIN** format.
- **Cards:** 13–19 digits starting 3, 4, 5 or 6 that pass the **Luhn check**.

Any hit → `BLOCKED_PII`, plus an alert that names the **type**, never the value. Nothing goes to Bedrock.

### Step 6: Bedrock extraction
- **Converse API** with `amazon.nova-pro-v1:0`, temperature 0.
- The document is sent as a **`guardContent` block**, so the guardrail evaluates the untrusted lease text.
- **Guardrail:**
  - The `PROMPT_ATTACK` filter is set to HIGH on input.
  - The PII filter **blocks** the same 7 risky types as Comprehend. It does not include NAME or ADDRESS.
  - A guardrail block is classified from the trace as `BLOCKED_PII` or `BLOCKED_INJECTION`.
- **Guardrail versions are immutable.** The version's description includes a hash of the config, so changing
  the config forces a new version.
- **Validation:** output is checked against a JSON Schema with `fastjsonschema`, which is pure Python and was
  vendored, so no Docker build was needed. On failure it retries **once**, telling the model the validation
  error. If the retry also fails, all fields are set to confidence 0, so the lease goes to a human instead of
  failing.
- **Deterministic rules** can only *lower* confidence: unparseable dates, end before start, notice deadline
  after expiry, page out of range. The model's self-reported confidence isn't trusted on its own.

### Step 7: Confidence gate and review
- If all 11 fields are ≥ 0.85, the lease is auto-approved (`approvedBy = "auto"`). Otherwise it becomes
  `PENDING_REVIEW` and the reviewer topic gets an SNS message.
- **Approve API:** API Gateway with **IAM (SigV4) auth** in front of a Lambda.
  - The approver comes from the **signed caller identity**, never the request body, so it can't be spoofed.
  - It validates field names and date formats, and records `reviewHistory` (who, when, which fields — never
    the values).
- **Who may approve what:**
  - A reviewer can approve `PENDING_REVIEW` leases, or correct `APPROVED` ones.
  - Only the auto path may approve a lease still in `PROCESSING`.
  - The first draft let a reviewer approve mid-pipeline; that was tightened before deploy.

### Step 8: DynamoDB
- Table `Leases` (PK `leaseId`), with GSI `status-index` (status + updatedAt) for the review queue and the
  leases page.
- Encrypted with the project KMS key, with point-in-time recovery on.
- **It never holds unmasked PII**, because fields come only from masked text. S3 keys are random UUIDs.
- **Field values never travel through Step Functions** (only ids, S3 keys and routing flags), so the execution
  history stays clean.

### Step 9: Renewal alerts
- Scheduler `at(...)` one-time schedules at **deadline − 90** and **deadline − 30**, 14:00 UTC.
- Each one:
  - publishes directly to SNS (templated target) with the exact message text
  - uses `ActionAfterCompletion=DELETE`
  - lives in group `lease-dev-renewals`, named `<leaseId>-90d` and `<leaseId>-30d`
- **Upsert:** create; on `ConflictException`, update. This is how corrections move existing alerts.
- **Past dates are skipped**, any old schedule for them is deleted, and the skip is recorded in
  `alertsSkipped`. Sample 3 demonstrates this.

### Step 10: Monitoring
- **Metrics:** custom metrics use the CloudWatch Embedded Metric Format (a JSON log line). This needs no API
  calls and no extra library.
- **Alarms** (all to the security topic):
  - SFN failures and timeouts
  - Infected, ScanFailed, BlockedPII
  - Bedrock errors (3+ in 5 min)
  - Review backlog (5+ for an hour)
  - **Stuck in pipeline** (SCANNING/PROCESSING over an hour), which catches a scan event that never arrives
- **Backlog:** computed every 15 minutes by a small scheduled Lambda querying the GSI.
- **Log hygiene:**
  - The logger drops keys like `text`, `value`, `fields` and `body`.
  - Step Functions logs at ERROR level **without execution data**.
  - SNS alerts carry only id, status and reason code.

### Security baseline (applies everywhere)
- **One customer-managed KMS key** with rotation covers all 3 buckets, DynamoDB and 3 SNS topics.
  - The key policy lets `cloudwatch.amazonaws.com` use it, because alarms can't publish to an encrypted
    topic otherwise.
- **Every bucket:**
  - denies writes with no encryption header, a different encryption type, or a different KMS key
  - denies non-TLS and TLS < 1.2
  - blocks all public access, with ACLs disabled
- **Documents bucket** is versioned; **work bucket** is not.
- **Least privilege:** each of the 12 Lambdas has its own role with only its actions, scoped to exact key
  prefixes (e.g. mask-pii may only read and delete `raw/*` and write `masked/*`).
- **A `lease-dev-streamlit-app` managed policy** gives the demo app only upload, read-status and
  approve-call permissions.

---

## 4. Problems found and how they were fixed

Each of these was caught by testing, not assumed.

1. **Unencrypted uploads were accepted (real security gap).**
   - *Found by:* a probe in testing. `PutObject` with **no** encryption header to the work bucket succeeded.
     S3 still encrypted it with the bucket's default key, but the requirement was that buckets *refuse*
     unencrypted writes.
   - *Root cause:* the only rule was `StringNotEquals s3:x-amz-server-side-encryption-aws-kms-key-id`. When that
     header is **absent**, the condition evaluated false, so the Deny didn't apply.
   - *Fix:* add a separate Deny with `Null: {"s3:x-amz-server-side-encryption": "true"}` (header missing), and
     scope the key-id rule to requests where the header is present.
   - *Proof:* a 5-case probe after redeploy.

     | Write | Result |
     |---|---|
     | no header | denied |
     | SSE-S3 (AES256) | denied |
     | SSE-KMS, no key id | denied |
     | SSE-KMS, AWS-managed key | denied |
     | SSE-KMS, project key | **allowed** |

   - Then the EICAR test and a sample lease were re-run to prove nothing else broke.
   - *Lesson:* with IAM negative condition operators, an absent key can make a Deny silently not apply. Test
     the "header missing" case explicitly.

2. **CDK app wouldn't start on Windows.** `cdk.json` had `.venv/Scripts/python`, and cmd.exe can't run a path
   starting with `.` and forward slashes. Fixed with `.venv\\Scripts\\python.exe`.

3. **Construct ID collision.** A `CfnOutput` named `QuarantineBucket` clashed with the bucket construct of the
   same ID. Fixed by giving outputs `Out<Name>` IDs with an explicit `key=<Name>`, so output names stayed clean
   for the app.

4. **Unit test failure (the bug was in the test, not the code).** The masking test's fake Comprehend matched
   the ITIN `912-70-1234` as an SSN too. The overlap-merge correctly collapsed them into one `[SSN]` label, so
   the count was off. Fixed the fake's SSN pattern to exclude 9xx, just as real SSNs do.
   *Lesson:* read the failure before "fixing" the code.

5. **Decimal → int bug caught in review before deploy.** DynamoDB returns numbers as `Decimal`. The first
   converter turned page `1` into float `1.0`. Fixed: integral values become `int`, others `float`.

6. **Reviewer could approve a lease mid-pipeline.** The first version allowed `PROCESSING` for everyone.
   Tightened: auto path only `PROCESSING`; reviewers only `PENDING_REVIEW` or `APPROVED` (corrections).

7. **EICAR vs Windows Defender.** Writing the EICAR string to a file on disk would get it quarantined locally.
   The test script assembles it from two pieces in memory and uploads from memory.

8. **Streamlit fixes:**
   - Replaced `st.button(on_click=st.rerun)`, which is a no-op inside a callback, with a plain button.
   - Replaced the deprecated `use_container_width`.
   - Moved `.streamlit/config.toml` to the project root so the theme loads when run from there.

9. **Email subscriptions would be dropped by a plain deploy.** Emails were first passed with `-c` on the
   command line, so a later `cdk deploy` without them would have *removed* the subscriptions. They are now
   read from a git-ignored `alerts.local.json`, so they persist and stay out of the repository.

10. **Harmless noise:** jsii prints an `ENOTEMPTY ... jsii-kernel` error on exit on Windows. It is a temp-folder
    cleanup race in the CDK runtime and doesn't affect synth or deploy.

---

## 5. Testing: what was run and the results

### 5.1 Unit tests (no AWS): 35 passed
`python -m pytest tests -q`

- **`test_pii_regex.py`** checks that each pattern catches what it should and ignores look-alikes:
  - **SSN:** found when dashed, spaced or labelled; not matched by phone numbers, ZIP+4, dates or invalid areas.
  - **Routing numbers:** ABA checksum accepted for real routing numbers; a random 9-digit parcel number ignored.
  - **Account numbers:** found near "account", "acct" or "a/c"; not matched when too short, when it's money,
    or when already masked.
  - **EIN:** found and masked; not confused with dates, ZIPs or "Suite 12-B".
  - **Cards:** Luhn valid/invalid, card found, a Luhn-failing number ignored.
  - **Clean lease text:** a realistic clean paragraph with masked labels produces **zero** findings, so there
    are no false blocks.
  - **No values leak:** findings carry only type and offsets.
- **`test_masking.py`**, using a fake Comprehend:
  - Risky types are masked, while names, address, date and phone are kept.
  - Masked output passes the backstop; unmasked input fails it.
  - Chunking: about 400 KB of multibyte text splits into chunks ≤ 90 KB that reassemble exactly.
  - Offsets stay correct across chunk boundaries.
  - Overlapping entities merge into one label.
  - The detector calls the API with `LanguageCode="en"`.

### 5.2 End-to-end eval: 54/54 checks passed
`python scripts/eval.py`: uploads all 5 samples in parallel to the real quarantine bucket, waits for a final
status, compares to `samples/expected/*.json`.

| Sample | What it tests | Result |
|---|---|---|
| 01 Northwind | clean, 2 pages, explicit deadline, termination clause | APPROVED, 12/12 fields, conf 0.95, correct pages |
| 02 Harborview | 4 pages, fields spread across pages | APPROVED, 12/12, page numbers 1–4 correct |
| 03 Bluebird | **fake SSN** (`078-05-1120`, the voided "Woolworth" sample) in a personal guaranty | SSN masked (`[SSN]` in masked text, digits absent, guarantor *name* kept), APPROVED, 13/13. Deadline 2027-02-28 → **90-day alert correctly skipped (already past)**, 30-day set for 2027-01-29 |
| 04 Summit | page 2 is a **scanned image** (rotated, noisy bitmap) | Textract OCR read it; APPROVED, all fields correct, rent/deposit/renewal cited on page 2 |
| 05 Crescent | vague draft (no dates, rent "per Exhibit B") | PENDING_REVIEW; missing fields at confidence 0 |

How fields are compared:
- **dates:** exact
- **money:** numeric
- **names and addresses:** fuzzy (similarity ≥ 0.85 or containment, after normalising "Illinois"/"IL" etc.)
- **free-text clauses:** required regex keywords

### 5.3 Malware test (EICAR): passed
`python scripts/eicar_test.py`

| Check | Result |
|---|---|
| Status becomes `INFECTED` | INFECTED in **~5 seconds** |
| `GetObject` on the infected file | AccessDenied |
| Forge the tag `NO_THREATS_FOUND` ourselves (as an **admin** user) | AccessDenied |
| Copy in documents bucket? | 404 (never copied) |

Re-run after the bucket-policy fix: passed again.

### 5.4 Approve / correct API (real API Gateway, SigV4-signed, like the app)
| Test | Result |
|---|---|
| Approve lease 05 with 4 corrections | 200; schedules created for 2031-12-01 and 2032-01-30 |
| Correct the deadline again (→ 2031-12-31) | 200; **both schedules moved** to 2031-10-02 and 2031-12-01 (verified with `get-schedule`) |
| Bad date format `31/08/2032` | 400 "use YYYY-MM-DD" |
| Unknown lease id | 404 |
| `approvedBy` | the caller's IAM ARN (`arn:aws:iam::<account-id>:user/<name>`), taken from the signature |
| `reviewHistory` | two entries, field names only |

### 5.5 PII stress test and the regex branch
- I uploaded a lease with awkwardly formatted bank details (ABA number, account with dashes, card with spaces,
  SSN with spaces and no label). **Comprehend masked all four**, so the lease was correctly APPROVED.
- That means a real upload could not be made to trigger `BLOCKED_PII`, which is a good sign for masking.
- To prove the block branch works, I put a masked file containing an SSN and a routing number in the work
  bucket and invoked the regex Lambda directly. It returned `piiFound: true, piiTypes: BANK_ROUTING,SSN`.
  The file was then deleted.
- The Step Functions choice on `piiFound` is a single condition; the unit tests cover the patterns.

### 5.6 Other verification
- **Raw text deleted:** the work bucket held only `masked/*` objects, with no `raw/*` left.
- **Schedules:** 7 created for 4 auto-approved leases (the 8th correctly skipped). The exact message was
  verified: *"Lease NORTHWIND DENTAL GROUP, LLC at 1450 Meridian Parkway, Suite 210, Schaumburg, Illinois
  60173 renewal notice due 2029-06-30."*
- **Step Functions:** 11 executions, **all SUCCEEDED, 0 failed**. Duration: median **15 s**, max 22 s (from
  scan result to final status).
- **Bedrock:** 9 calls, median 815 input and 380 output tokens. **0 schema retries, 0 guardrail
  interventions** (so no legitimate lease was falsely flagged as prompt injection).
- **GuardDuty plan:** status ACTIVE, tagging ENABLED.
- **README CLI commands:** the upload and status commands were run exactly as written in PowerShell.
- **Streamlit app:** all three pages checked in a browser (theme, header bar, red low-confidence flags, striped
  table, alert dates).
- **SNS:** all three subscriptions confirmed for the alert email.

### Data in the table after testing
8 APPROVED (samples, plus a few repeats from re-runs and the "Ridgeway Florist" PII stress lease), 2 INFECTED
(EICAR runs), 1 PENDING_REVIEW (lease 05, left in the queue to demo the review flow). 15 schedules are active.

---

## 6. Cost (checked against the AWS Price List API)
- **Assumption:** 100 ten-page leases a month, so **≈ $13/month**.
- **Fixed floor ≈ $6:** KMS key, dashboard, alarms, the 15-minute metric.
- **Variable ≈ $0.065 per lease:** Comprehend ~$0.03, Textract $0.015, Nova Pro ~$0.01, Guardrail ~$0.0075.
- **Key prices:**
  - Nova Pro: $0.0008 per 1K input tokens, $0.0032 per 1K output tokens
  - Guardrail: prompt attack $0.15 and PII $0.10 per 1K text units
  - GuardDuty S3: $0.09/GB plus $0.000215 per object
- Real samples used about 800 input tokens per call, so the model cost per lease is fractions of a cent. The
  biggest variable cost is Comprehend.

---

## 7. Known limits and next steps
- **`BLOCKED_PII` via real upload not demonstrated:** Comprehend caught everything. Next step: a test that
  starts an execution from a crafted masked file, or a Step Functions local test.
- **LLM confidence is self-reported.** Mitigated by deterministic rules and human review. Next step: measure
  calibration on a larger labelled set.
- **Prompt-attack filter at HIGH** could false-positive on unusual legal language. It was 0 for 0 on the
  samples. Tune to MEDIUM if needed.
- **Small eval set** (5 leases). Next: 50–100 real, redacted leases, plus per-field precision/recall.
- **Demo app auth** uses local IAM credentials. For production: host it behind Cognito or SSO, keeping the
  IAM-authenticated API.
- **No dead-letter queues** on the EventBridge targets and no X-Ray tracing yet. CI runs the unit tests and
  synthesizes the stack, but has no cdk-nag check.
- **Textract retains job results for 7 days** (AWS behaviour); no output bucket is used.
- **Single stack** for simplicity. In production, split stateful resources (buckets, table, key) from compute.

---

## 8. Design FAQ

**Why quarantine plus a tag-based Deny, rather than just checking the scan result in code?**
The bucket enforces it, not the application. Even an admin or a buggy Lambda can't read an unscanned or
infected file, and nobody but GuardDuty can forge the clean tag. The EICAR test proved it as an admin user.

**Why not mask names and addresses?**
Tenant, landlord and property address are output fields. The risk is in identifiers (SSN, bank, card, ID
numbers), so only those are masked.

**Why a regex backstop if Comprehend already masks?**
Defence in depth. ML detection can miss odd formats. The backstop is deterministic and conservative (ABA
checksum, Luhn, keyword proximity), so false blocks stay rare. The guardrail is a third net.

**How do you stop the document from instructing the model?**
The system prompt says the text is untrusted data. The text goes in a `guardContent` block, so the guardrail's
prompt-attack filter (HIGH) scans it. Output must match a strict schema with no extra keys. And no field
values flow into anything executable.

**How do you know the JSON is right?**
Schema validation with one retry that tells the model the error. Deterministic sanity rules can only lower
confidence. A 0.85 gate sends anything doubtful to a human.

**Why schedule from the renewal *notice* deadline and not the lease end date?**
The business risk is missing the notice window, which can be months before expiry. An alert based on the end
date would come too late.

**What happens when a lease is corrected?**
The same approve endpoint upserts both schedules (create, or update on conflict). Dates already in the past
are skipped and recorded.

**How do you keep PII out of logs?**
- Structured logger with banned keys.
- Step Functions passes only ids, keys and flags, and logs ERROR level without execution data.
- Alerts carry only id, status and reason code.
- DynamoDB stores fields extracted from masked text only.

**What would you change for production?**
See section 7: real labelled eval set, cdk-nag in CI, DLQs and tracing, Cognito/SSO for the UI, split stacks.

---

## 9. Demo walkthrough

```powershell
$env:AWS_PROFILE = '<your-profile>'
.\.venv\Scripts\streamlit run streamlit_app\app.py        # http://localhost:8501
```

1. **Upload & track** → click **Run** next to *Office lease* (or drag in any PDF). Watch the 7-step tracker go from Uploaded to Approved in about 20 s, with the key facts and the scheduled alert dates shown below it.
2. **Review queue** → lease 05 (Crescent) is waiting, with red low-confidence fields. Type a bad date first to show
   the live check disabling Approve, then fill in the dates (`YYYY-MM-DD`) and rent → **Approve**. The success message shows the 90/30-day alert dates.
3. **Lease portfolio** → the deadline countdown cards and the table with deadlines and alert dates. Pick a lease under Lease detail and open "Correct this lease" to change a deadline
   and show the alerts move.
4. Terminal: `.\.venv\Scripts\python scripts\eicar_test.py` shows the 4 PASS lines.
5. Terminal: `.\.venv\Scripts\python -m pytest tests -q` gives 35 passed.
6. AWS console: CloudWatch → Dashboards → `lease-dev-pipeline`; Step Functions → `lease-dev-pipeline` graph view.

Running `scripts\eval.py` again re-uploads all 5 samples, so it adds new rows and schedules. It takes about a
minute.

### UI redesign (2026-12-09)
- **Branding:** black brand header with a bold **EMG** wordmark and "Demo by David Dunmeyer".
- **Summary cards:** live KPI cards for approved, awaiting review, in pipeline and stopped safely.
- **Upload page:** one-click sample runs, a 7-step live pipeline tracker, and a "what happens to your file" panel.
- **Review queue:** split-pane layout with confidence bars, live date validation, and edited / flagged states.
- **Lease portfolio:** deadline countdown cards and a searchable table.
- **Overlapping text fixed:** Streamlit's "Press Enter to submit form" hint used to draw over long values. It is now
  hidden, and sentence-length fields use wrapping text boxes.
- **Layout checks:** at 1900 px and 1024 px wide, with no overlaps or cut-off text.
