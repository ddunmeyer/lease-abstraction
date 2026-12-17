"""Generate 5 synthetic commercial lease PDFs (all names, places, numbers are fictitious).

  lease_01_northwind.pdf   clean, 2 pages                         -> expect APPROVED
  lease_02_harborview.pdf  clean, 4 pages, fields spread out       -> expect APPROVED
  lease_03_bluebird.pdf    personal guaranty with a FAKE SSN       -> SSN masked, never reaches Bedrock
                           (notice deadline < 90 days away -> 90-day alert skipped)
  lease_04_summit.pdf      page 2 is a scanned image (OCR)         -> expect APPROVED or review
  lease_05_crescent.pdf    vague / incomplete terms                -> expect PENDING_REVIEW
  lease_06_maplegrove.pdf  clean, signed, 3 pages                 -> expect APPROVED (alerts scheduled)
  lease_07_ironbridge.pdf  signed, but the renewal notice period and the security
                           deposit were left blank                 -> expect PENDING_REVIEW

The SSN used (078-05-1120) is the famous voided "Woolworth wallet" number, published as a sample.
Run:  python samples/generate_samples.py              (all)
      python samples/generate_samples.py lease_06     (only files whose name contains the text)
"""
import io
import pathlib
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

OUT = pathlib.Path(__file__).resolve().parent / "leases"
W, H = LETTER
MARGIN = 72


def _wrap(c: canvas.Canvas, text: str, font: str, size: float, width: float) -> list[str]:
    lines = []
    for para in text.split("\n"):
        words, line = para.split(), ""
        for w in words:
            trial = f"{line} {w}".strip()
            if c.stringWidth(trial, font, size) <= width:
                line = trial
            else:
                lines.append(line)
                line = w
        lines.append(line)
    return lines


def text_page(c: canvas.Canvas, title: str | None, paragraphs: list[str], page_no: int):
    y = H - MARGIN
    if title:
        c.setFont("Helvetica-Bold", 14)
        c.drawCentredString(W / 2, y, title)
        y -= 28
    for para in paragraphs:
        bold = para.startswith("**")
        body = para.strip("*")
        font = "Helvetica-Bold" if bold else "Times-Roman"
        size = 11
        for line in _wrap(c, body, font, size, W - 2 * MARGIN):
            if y < MARGIN + 30:
                break
            c.setFont(font, size)
            c.drawString(MARGIN, y, line)
            y -= 15
        y -= 8
    c.setFont("Helvetica", 8)
    c.drawCentredString(W / 2, 40, f"Page {page_no}")
    c.showPage()


def scanned_page(c: canvas.Canvas, paragraphs: list[str], page_no: int):
    """Render text to a slightly rotated, noisy bitmap and place it as an image-only page."""
    dpi = 200
    img = Image.new("L", (int(8.5 * dpi), int(11 * dpi)), 250)
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/times.ttf", 34)
        bold = ImageFont.truetype("C:/Windows/Fonts/timesbd.ttf", 34)
    except OSError:
        font = bold = ImageFont.load_default(size=34)
    y = 200
    maxw = img.width - 400
    for para in paragraphs:
        f = bold if para.startswith("**") else font
        words, line = para.strip("*").split(), ""
        for w in words:
            trial = f"{line} {w}".strip()
            if d.textlength(trial, font=f) <= maxw:
                line = trial
            else:
                d.text((200, y), line, fill=25, font=f)
                y += 46
                line = w
        d.text((200, y), line, fill=25, font=f)
        y += 70
    d.text((img.width // 2 - 40, img.height - 120), f"Page {page_no}", fill=60, font=font)
    rnd = random.Random(42)
    px = img.load()
    for _ in range(9000):  # speckle noise like a photocopy
        x, yy = rnd.randrange(img.width), rnd.randrange(img.height)
        px[x, yy] = rnd.choice((120, 160, 200))
    img = img.rotate(0.7, fillcolor=245, resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.6))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    c.drawImage(ImageReader(buf), 0, 0, width=W, height=H)
    c.showPage()


def build(name: str, pages: list[tuple]):
    OUT.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(OUT / name), pagesize=LETTER)
    c.setTitle("Commercial Lease")
    c.setAuthor("Synthetic sample")
    for i, (kind, title, paras) in enumerate(pages, start=1):
        if kind == "scan":
            scanned_page(c, paras, i)
        else:
            text_page(c, title, paras, i)
    c.save()
    print(f"wrote {OUT / name}")


SIG = ["**SIGNATURES**",
       "IN WITNESS WHEREOF, the parties have executed this Lease as of the Effective Date.",
       "LANDLORD: ______________________________   Name/Title: Authorized Signatory",
       "TENANT: ______________________________   Name/Title: Authorized Signatory"]

LEASES = {
    "lease_01_northwind.pdf": [
        ("text", "COMMERCIAL OFFICE LEASE", [
            "This Commercial Office Lease (the \"Lease\") is made as of November 15, 2024 (the \"Effective Date\") "
            "between LAKEVIEW COMMONS HOLDINGS LP, a Delaware limited partnership (\"Landlord\"), and NORTHWIND "
            "DENTAL GROUP, LLC, an Illinois limited liability company (\"Tenant\").",
            "**1. PREMISES.**",
            "Landlord leases to Tenant approximately 4,250 rentable square feet known as Suite 210 in the building "
            "located at 1450 Meridian Parkway, Suite 210, Schaumburg, Illinois 60173 (the \"Premises\").",
            "**2. TERM.**",
            "The term of this Lease commences on January 1, 2025 (the \"Commencement Date\") and expires on "
            "December 31, 2029 (the \"Expiration Date\"), unless sooner terminated as provided herein.",
            "**3. BASE RENT.**",
            "Tenant shall pay Base Rent of $12,500.00 per month, in advance, on the first day of each calendar month.",
            "**4. RENT ESCALATION.**",
            "Base Rent shall increase by three percent (3%) annually on each anniversary of the Commencement Date.",
            "**5. SECURITY DEPOSIT.**",
            "Upon execution of this Lease Tenant shall deposit with Landlord a security deposit of $25,000.00.",
        ]),
        ("text", None, [
            "**6. OPTION TO RENEW.**",
            "Tenant shall have one (1) option to renew the Term for an additional period of five (5) years at "
            "ninety-five percent (95%) of fair market rent. To exercise the option Tenant must deliver written "
            "notice to Landlord no later than June 30, 2029 (the \"Renewal Notice Deadline\"). Time is of the essence.",
            "**7. EARLY TERMINATION.**",
            "Tenant may terminate this Lease effective December 31, 2027 by giving Landlord at least nine (9) months' "
            "prior written notice and paying a termination fee equal to three (3) months of the then-current Base Rent.",
            "**8. USE.**",
            "The Premises shall be used for a general and specialty dental practice and related office uses.",
            *SIG,
        ]),
    ],
    "lease_02_harborview.pdf": [
        ("text", "OFFICE LEASE AGREEMENT", [
            "THIS OFFICE LEASE AGREEMENT is entered into as of February 10, 2024 by and between GRANITE RIDGE OFFICE "
            "PARTNERS, LLC, a Delaware limited liability company (\"Landlord\"), and HARBORVIEW ANALYTICS, INC., a "
            "Delaware corporation (\"Tenant\").",
            "**ARTICLE 1 - BASIC LEASE INFORMATION**",
            "1.1 Premises: Suite 1800, consisting of approximately 19,500 rentable square feet on the eighteenth "
            "floor of the building at 200 West Adams Street, Suite 1800, Chicago, Illinois 60606.",
            "1.2 Permitted Use: general office, software development and data analytics.",
            "1.3 Parking: twelve (12) unreserved permits in the adjacent garage at prevailing rates.",
        ]),
        ("text", None, [
            "**ARTICLE 2 - TERM**",
            "2.1 The Term shall be ten (10) years, commencing on April 1, 2024 (the \"Commencement Date\") and ending "
            "on March 31, 2034 (the \"Expiration Date\").",
            "2.2 Landlord shall deliver the Premises with Landlord's Work substantially complete.",
            "**ARTICLE 3 - RENT**",
            "3.1 Base Rent. Tenant shall pay monthly Base Rent of $48,750.00 per month during the first lease year.",
            "3.2 Escalation. On each April 1 during the Term, Base Rent shall increase by two and one-half percent "
            "(2.5%) over the Base Rent payable for the immediately preceding lease year.",
            "3.3 Operating Expenses. Tenant shall pay its proportionate share (4.1%) of Operating Expenses in excess of "
            "the 2024 Base Year.",
        ]),
        ("text", None, [
            "**ARTICLE 4 - SECURITY DEPOSIT**",
            "4.1 Tenant has deposited with Landlord the sum of $146,250.00 as a Security Deposit, which Landlord may "
            "apply to cure any Tenant default.",
            "**ARTICLE 5 - ASSIGNMENT AND SUBLETTING**",
            "5.1 Tenant shall not assign this Lease or sublet the Premises without Landlord's consent, which shall "
            "not be unreasonably withheld.",
            "**ARTICLE 6 - EARLY TERMINATION**",
            "6.1 Tenant shall have no right to terminate this Lease prior to the Expiration Date.",
        ]),
        ("text", None, [
            "**ARTICLE 7 - EXTENSION OPTIONS**",
            "7.1 Tenant shall have two (2) consecutive options to extend the Term for five (5) years each. Tenant must "
            "exercise the first option by written notice delivered to Landlord no later than March 31, 2033. Rent "
            "during any extension term shall be the prevailing market rate.",
            "**ARTICLE 8 - NOTICES**",
            "8.1 Notices shall be in writing and delivered by nationally recognized overnight courier to the "
            "addresses set out in the Basic Lease Information.",
            *SIG,
        ]),
    ],
    "lease_03_bluebird.pdf": [
        ("text", "RETAIL LEASE", [
            "This Retail Lease is dated August 1, 2022 between OAK STREET RETAIL PARTNERS LP (\"Landlord\") and "
            "BLUEBIRD BAKERY & CAFE LLC (\"Tenant\").",
            "**1. Premises.** Approximately 1,850 square feet of ground-floor retail space at 915 Oak Street, Unit B, "
            "Evanston, Illinois 60201.",
            "**2. Term.** Five (5) years beginning September 1, 2022 and ending August 31, 2027.",
            "**3. Base Rent.** $6,200.00 per month, payable monthly in advance.",
            "**4. Escalation.** Base Rent increases three percent (3%) on each anniversary of the commencement date.",
            "**5. Security Deposit.** $12,400.00.",
            "**6. Renewal.** Tenant has one (1) option to renew for five (5) years. Tenant must give Landlord written "
            "notice of exercise no later than February 28, 2027.",
            "**7. Termination.** Neither party has any right of early termination except upon default.",
            *SIG,
        ]),
        ("text", "PERSONAL GUARANTY", [
            "As an inducement to Landlord to enter into the Lease, the undersigned (\"Guarantor\") unconditionally "
            "guarantees the full and timely payment and performance of all of Tenant's obligations under the Lease.",
            "Guarantor: Maria T. Delgado",
            "Residence: 2214 Ridge Avenue, Evanston, Illinois 60201",
            "Social Security Number: 078-05-1120",
            "This Guaranty is continuing and shall survive any assignment of the Lease.",
            "GUARANTOR: ______________________________   Date: August 1, 2022",
        ]),
    ],
    "lease_04_summit.pdf": [
        ("text", "MEDICAL OFFICE LEASE", [
            "This Medical Office Lease is made as of May 20, 2025 between PRAIRIE POINT MEDICAL CENTER LLC "
            "(\"Landlord\") and SUMMIT PHYSICAL THERAPY, P.C. (\"Tenant\").",
            "**1. Premises.** Suite 105 in the medical office building at 3100 Prairie Point Drive, Suite 105, "
            "Naperville, Illinois 60564, containing approximately 3,400 rentable square feet.",
            "**2. Term.** The Term begins July 1, 2025 and ends June 30, 2032.",
            "**3. Use.** Outpatient physical therapy and rehabilitation services.",
            "Economic terms are set out on the following page (signed copy attached).",
        ]),
        ("scan", None, [
            "**4. Base Rent.** Tenant shall pay Base Rent of $9,875.00 per month.",
            "**5. Escalation.** Base Rent shall increase by three percent (3%) annually on each July 1.",
            "**6. Security Deposit.** Tenant shall deposit $19,750.00 with Landlord.",
            "**7. Option to Renew.** Tenant has one option to renew for five (5) years. Tenant must give written "
            "notice of renewal no later than June 30, 2031.",
            "**8. Termination.** Tenant has no early termination right.",
            "Initials: Landlord ____   Tenant ____",
        ]),
    ],
    "lease_05_crescent.pdf": [
        ("text", "LEASE PROPOSAL / LEASE (DRAFT - SUBJECT TO REVISION)", [
            "This draft lease is between Riverside Industrial Park Owner (or its designated affiliate) (\"Landlord\") "
            "and Crescent Logistics Group, or an entity to be formed by it (\"Tenant\").",
            "**Premises.** A portion of Building C, Riverside Industrial Park, Joliet, Illinois, approximately "
            "40,000 to 55,000 square feet, final measurement to be confirmed.",
            "**Term.** Approximately five years commencing upon substantial completion of Landlord's Work "
            "(anticipated in the second half of 2027).",
            "**Base Rent.** As set forth in Exhibit B (to be attached).",
            "**Escalation.** Rent may be adjusted from time to time by reference to CPI or as otherwise agreed.",
            "**Security Deposit.** To be determined based on Tenant's financial statements.",
            "**Renewal.** Tenant may request an extension on terms to be mutually agreed; the notice period is to be "
            "negotiated.",
            "**Termination.** Early termination rights, if any, to be discussed.",
            "THIS DRAFT IS NOT AN OFFER AND IS NOT BINDING UNTIL SIGNED BY BOTH PARTIES.",
        ]),
    ],
    "lease_06_maplegrove.pdf": [
        ("text", "RETAIL LEASE AGREEMENT", [
            "This Retail Lease Agreement (the \"Lease\") is made and entered into as of December 1, 2025 (the "
            "\"Effective Date\") by and between FOX RIVER RETAIL CENTER, LLC, an Illinois limited liability company "
            "(\"Landlord\"), and MAPLE GROVE VETERINARY CLINIC, PLLC, an Illinois professional limited liability "
            "company (\"Tenant\").",
            "**1. PREMISES.**",
            "Landlord hereby leases to Tenant approximately 3,100 rentable square feet of retail space known as "
            "Suite 4 in the Fox River Retail Center located at 2750 Randall Road, Suite 4, Geneva, Illinois 60134 "
            "(the \"Premises\").",
            "**2. TERM.**",
            "The term of this Lease shall commence on February 1, 2026 (the \"Commencement Date\") and shall expire "
            "at 11:59 p.m. on January 31, 2031 (the \"Expiration Date\").",
            "**3. BASE RENT.**",
            "Tenant shall pay Landlord monthly Base Rent of $8,400.00, in advance, on the first day of each "
            "calendar month during the first Lease Year, without demand, deduction or offset.",
            "**4. RENT ESCALATION.**",
            "On each anniversary of the Commencement Date, the monthly Base Rent shall increase by three percent "
            "(3%) over the monthly Base Rent in effect for the immediately preceding Lease Year.",
        ]),
        ("text", None, [
            "**5. SECURITY DEPOSIT.**",
            "Concurrently with the execution of this Lease, Tenant shall deposit with Landlord the sum of "
            "$16,800.00 as a security deposit for the faithful performance of Tenant's obligations.",
            "**6. USE.**",
            "Tenant shall use the Premises solely for a small-animal veterinary clinic, including boarding of "
            "animals under active treatment, and the retail sale of related pet care products.",
            "**7. COMMON AREA MAINTENANCE.**",
            "Tenant shall pay, as Additional Rent, its proportionate share (6.2%) of the Common Area Maintenance "
            "charges for the Shopping Center, payable monthly on an estimated basis and reconciled annually.",
            "**8. ASSIGNMENT.**",
            "Tenant shall not assign this Lease or sublet all or any part of the Premises without Landlord's prior "
            "written consent, which shall not be unreasonably withheld, conditioned or delayed.",
        ]),
        ("text", None, [
            "**9. OPTION TO RENEW.**",
            "Provided Tenant is not then in default, Tenant shall have one (1) option to renew the Term for one "
            "additional period of five (5) years at the then-prevailing fair market rent. To exercise the option, "
            "Tenant must deliver written notice to Landlord no later than July 31, 2030 (the \"Renewal Notice "
            "Deadline\"). Time is of the essence with respect to the Renewal Notice Deadline.",
            "**10. EARLY TERMINATION.**",
            "Tenant may terminate this Lease effective as of January 31, 2029 by delivering written notice to "
            "Landlord at least six (6) months in advance and paying a termination fee equal to four (4) months of "
            "the then-current Base Rent.",
            "**11. NOTICES.**",
            "All notices under this Lease shall be in writing and delivered by certified mail or nationally "
            "recognized overnight courier to the addresses set forth below the parties' signatures.",
            *SIG,
        ]),
    ],
    "lease_07_ironbridge.pdf": [
        ("text", "COMMERCIAL LEASE", [
            "This Commercial Lease (the \"Lease\") is dated as of February 15, 2026 by and between WESTGATE PLAZA "
            "ASSOCIATES LLC, a Delaware limited liability company (\"Landlord\"), and IRONBRIDGE FITNESS STUDIOS, "
            "INC., an Illinois corporation (\"Tenant\").",
            "**1. PREMISES.**",
            "Landlord leases to Tenant approximately 6,800 rentable square feet known as Unit 12 in Westgate Plaza, "
            "480 West Golf Road, Unit 12, Arlington Heights, Illinois 60005 (the \"Premises\").",
            "**2. TERM.**",
            "The Term of this Lease shall be five (5) years, commencing on April 1, 2026 (the \"Commencement "
            "Date\") and ending on March 31, 2031 (the \"Expiration Date\").",
            "**3. BASE RENT.**",
            "Tenant shall pay Base Rent of $14,450.00 per month, payable in advance on the first day of each month.",
            "**4. RENT ESCALATION.**",
            "Base Rent shall increase by two and three-quarters percent (2.75%) on each anniversary of the "
            "Commencement Date.",
            "**5. SECURITY DEPOSIT.**",
            "Tenant shall deposit with Landlord a security deposit in the amount of $____________ (amount to be "
            "confirmed by Landlord following review of Tenant's financial statements).",
            "**6. USE.**",
            "Boutique fitness studio, personal training and the sale of related apparel and nutrition products.",
        ]),
        ("text", None, [
            "**7. OPTION TO RENEW.**",
            "Tenant shall have one (1) option to extend the Term for an additional five (5) years at ninety-five "
            "percent (95%) of the then fair market rent. Tenant must deliver written notice of its election to "
            "extend not less than ______ (___) days prior to the Expiration Date.",
            "**8. EARLY TERMINATION.**",
            "Tenant may terminate this Lease at any time after the third (3rd) anniversary of the Commencement "
            "Date by giving Landlord twelve (12) months' prior written notice and repaying the unamortized "
            "portion of Landlord's tenant improvement allowance.",
            "**9. SIGNAGE.**",
            "Tenant may install one illuminated fascia sign subject to Landlord's approval and local ordinances.",
            *SIG,
        ]),
    ],
}

if __name__ == "__main__":
    import sys
    flt = sys.argv[1] if len(sys.argv) > 1 else ""
    for name, pages in LEASES.items():
        if flt in name:
            build(name, pages)
