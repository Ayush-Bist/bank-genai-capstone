"""Generates the fictional Aurora Trust Bank policy documents in sample-docs/ (PDF, DOCX, TXT with real pages).

The assessment says teams must NOT share a fixed document set: change the bank name, numbers and wording
below to make your own set, re-run this script, then update eval/eval_set.csv expected answers.

    pip install reportlab python-docx
    python scripts/generate_sample_docs.py
"""
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "sample-docs"
BANK = "Aurora Trust Bank"
FOOT = f"{BANK} - fictional document created for the EY AI Training capstone. Version 2026.1"

DOCS = {
    "savings-account-terms.pdf": [
        ("Savings Account - Terms and Conditions", [
            ("1. Eligibility", f"Any resident individual aged 18 years or above may open a {BANK} Regular Savings Account. "
             "Minors aged 10 years and above may open a Junior Savings Account operated jointly with a parent or legal guardian. "
             "A completed KYC (Know Your Customer) process is mandatory before the account is activated."),
            ("2. Minimum balance requirement", "Customers must maintain a Monthly Average Balance (MAB). The MAB required is "
             "INR 7,500 for accounts held at metro and urban branches, INR 3,000 for semi-urban branches and INR 1,500 for rural branches. "
             "Basic Savings Bank Deposit Accounts (BSBDA) have no minimum balance requirement."),
            ("3. Charges for not maintaining the minimum balance", "If the MAB falls below the required level, a non-maintenance "
             "charge of INR 350 plus GST is levied per quarter for metro and urban branches, INR 175 plus GST for semi-urban branches "
             "and INR 90 plus GST for rural branches. The charge is never allowed to make the balance negative."),
        ]),
        ("Savings Account - Interest", [
            ("4. Interest rates", "Interest is calculated on the end-of-day balance. Balances up to INR 10 lakh earn 3.50% per annum. "
             "The portion of the balance above INR 10 lakh earns 4.10% per annum. Rates may be revised by the bank with 30 days notice."),
            ("5. Interest credit", "Interest is credited to the account quarterly, on the last working day of June, September, December and March. "
             "Tax is deducted at source where required by the Income Tax Act."),
            ("6. Sweep-in facility", "Customers may opt for the Auto Sweep facility. Any balance above INR 40,000 is moved into a fixed deposit "
             "in multiples of INR 10,000 for a tenure of one year and is swept back automatically when the savings balance is insufficient."),
        ]),
        ("Savings Account - Dormancy and Closure", [
            ("7. Inactive and dormant accounts", "An account with no customer-induced transaction for 12 months is classified as inactive. "
             "If there is still no customer-induced transaction for a total of 24 months, the account becomes dormant. A dormant account can be "
             "reactivated free of charge by submitting updated KYC documents at any branch or through video KYC."),
            ("8. Account closure", "There is no charge for closing an account within 14 days of opening. Accounts closed after 14 days but within "
             "12 months of opening attract a closure charge of INR 450 plus GST. No charge applies to accounts closed after 12 months, or on the "
             "death of the account holder."),
            ("9. Nomination", "Nomination facility is available for all individual savings accounts. A customer may nominate up to four "
             "persons and specify the share of each nominee."),
        ]),
    ],
    "fees-and-charges-schedule.pdf": [
        ("Schedule of Fees and Charges - Cards", [
            ("1. Debit card annual fee", "Classic debit card: INR 299 plus GST per year. Platinum debit card: INR 799 plus GST per year. "
             "The annual fee is waived for the first year."),
            ("2. Overseas card transactions", "A foreign currency markup fee of 2.99% of the transaction amount plus GST applies to every "
             "international purchase or ATM withdrawal made with a debit card. An additional ATM access fee of INR 175 plus GST is charged for "
             "each cash withdrawal at an overseas ATM."),
            ("3. Card replacement", "Replacement of a lost, stolen or damaged debit card costs INR 300 plus GST. Replacement is free if the card "
             "is replaced because of a bank-side security event."),
        ]),
        ("Schedule of Fees and Charges - ATM and Cash", [
            ("4. ATM transactions", f"Customers get 6 free transactions per month at {BANK} ATMs and 3 free transactions per month at other "
             "banks' ATMs in metro cities (5 in non-metro cities). Beyond the free limit a charge of INR 23 plus GST applies per financial "
             "transaction and INR 10 plus GST per non-financial transaction such as a balance enquiry."),
            ("5. Cash deposits at branches", "The first 5 cash deposits in a calendar month are free. Each additional cash deposit costs INR 50 plus GST. "
             "Cash deposits above INR 2 lakh in a single day require the customer's PAN."),
            ("6. Declined ATM transaction due to insufficient balance", "A charge of INR 30 plus GST applies when an ATM or point-of-sale "
             "transaction is declined because of insufficient balance."),
        ]),
        ("Schedule of Fees and Charges - Payments and Services", [
            ("7. Fund transfers", "NEFT and RTGS transfers made through internet or mobile banking are free. UPI payments are free. IMPS transfers "
             "through digital channels are free up to INR 1,000; above INR 1,000 a charge of INR 5 plus GST applies per transfer. Branch-initiated "
             "NEFT costs INR 25 plus GST per transfer."),
            ("8. Cheques", "The first cheque book of 25 leaves each financial year is free; further cheque books cost INR 4 plus GST per leaf. "
             "A cheque returned for insufficient funds attracts a charge of INR 600 plus GST."),
            ("9. Statements and alerts", "Electronic statements are free. A duplicate physical statement costs INR 100 plus GST. SMS alerts cost "
             "INR 15 plus GST per quarter."),
        ]),
    ],
    "privacy-policy.pdf": [
        ("Customer Privacy Policy", [
            ("1. Information we collect", "We collect identity and contact details, KYC documents, account and transaction data, device and "
             "log information from our digital channels, and records of your interactions with our branches, contact centre and AI assistant."),
            ("2. How we use your information", "We use personal data to open and operate your accounts, meet legal and regulatory obligations, "
             "prevent fraud, and improve our services. We do not sell customer personal data to anyone."),
            ("3. Sharing", "We share data only with credit information companies, regulators and law-enforcement agencies when required by law, "
             "and with service providers bound by confidentiality contracts. Data may be processed by our cloud providers in data centres located in India."),
        ]),
        ("Customer Privacy Policy - Your Rights", [
            ("4. Retention", "We retain account and transaction records for 10 years after the end of the customer relationship, or longer when "
             "a law or an ongoing investigation requires it. AI assistant audit records store masked text only and are retained for 1 year."),
            ("5. Your rights", "You may request access to your data, correction of inaccurate data, and withdrawal of consent for marketing. "
             "Marketing opt-out requests are processed within 7 working days."),
            ("6. Grievance officer", "Privacy complaints can be sent to the Grievance Officer at privacy@aurora-trust.example. We acknowledge "
             "complaints within 2 working days and resolve them within 30 days."),
        ]),
    ],
}

LOAN_DOCX = ("loan-eligibility-policy.docx", "Personal Loan Eligibility Policy", [
    [("1. Who can apply", "Salaried employees of private companies, public sector undertakings and government bodies, and self-employed "
      f"professionals, may apply for an {BANK} personal loan."),
     ("2. Eligibility criteria", None),  # table follows
     ],
    [("3. Loan amount and tenure", "Personal loans are available from INR 50,000 up to INR 25 lakh. The repayment tenure is 12 to 60 months. "
      "The total of all EMIs (including the new loan) must not exceed 50% of the applicant's net monthly income."),
     ("4. Documents required", "Applicants must submit: PAN card; proof of identity and address (Aadhaar, passport or voter ID); salary slips "
      "for the last 3 months; bank statements for the last 6 months; and Form 16 or income tax returns for the last 2 years. Self-employed "
      "applicants must submit income tax returns for the last 2 years with audited financial statements."),
     ],
    [("5. Fees and prepayment", "A processing fee of up to 2% of the loan amount, subject to a minimum of INR 1,999 plus GST, is charged. "
      "Part-prepayment is allowed after 12 EMIs have been paid. A foreclosure charge of 4% of the outstanding principal applies if the loan "
      "is closed before 12 EMIs; after 12 EMIs the foreclosure charge is 2%."),
     ("6. Decision time", "Complete applications are decided within 3 working days. The bank's decision is based on its credit policy; "
      "the AI assistant cannot approve, reject or pre-approve a loan."),
     ],
])
LOAN_TABLE = [("Criterion", "Requirement"), ("Age", "21 to 60 years at the time of application"),
              ("Minimum net monthly income", "INR 28,000 (INR 40,000 in metro cities)"),
              ("Employment", "At least 2 years of total work experience and 1 year with the current employer"),
              ("Credit score", "CIBIL score of 740 or above")]

DISPUTE_TXT = ("card-dispute-procedure.txt", [
    f"""CARD DISPUTE AND CHARGEBACK PROCEDURE
{BANK} - Debit Card Operations

1. WHEN TO RAISE A DISPUTE
You can dispute a debit card transaction if it was not made by you, if you were charged twice, if the amount is wrong,
or if goods or services were not received. A dispute must be raised within 75 days from the date of the statement
on which the transaction first appears. Disputes raised after 75 days cannot be processed through the card network.

2. HOW TO RAISE A DISPUTE
Disputes can be raised in the mobile app (Cards > Dispute a transaction), at any branch, or by calling the 24x7
helpline. Keep the transaction date, amount and merchant name ready. Never share your card PIN or OTP with anyone,
including bank staff.

3. LOST OR STOLEN CARDS
Block the card immediately in the mobile app or through the helpline. Your liability for unauthorised transactions is
zero if you report within 3 working days of receiving the transaction alert. If you report within 4 to 7 working days,
your maximum liability is INR 12,500. Reports made after 7 working days are handled according to the board-approved
customer protection policy.""",
    """4. WHAT HAPPENS AFTER YOU RAISE A DISPUTE
The bank acknowledges every dispute with a reference number by SMS and email. For unauthorised electronic transactions
reported on time, a provisional (shadow) credit is given to your account within 10 working days. The bank then raises a
chargeback with the card network and the merchant's bank.

5. RESOLUTION TIMELINES
Most disputes are resolved within 45 days. The maximum resolution time is 90 days from the date the dispute was raised.
If the dispute is decided in your favour the provisional credit becomes permanent; otherwise it is reversed with
notice and the reasons are explained.

6. ESCALATION
If you are not satisfied with the resolution, you may escalate to the Principal Nodal Officer. If the complaint is not
resolved within 30 days of escalation, you may approach the RBI Integrated Ombudsman.""",
])

DEMO_PDF = ("demo-upload/golden-years-fd-scheme.pdf", [
    ("Golden Years Fixed Deposit Scheme (New - for senior citizens)", [
        ("1. Who can invest", "Resident individuals aged 60 years or above can open a Golden Years Fixed Deposit. Customers aged 80 years "
         "or above are classified as super senior citizens."),
        ("2. Additional interest", "Senior citizens earn an additional 0.55% per annum over the bank's standard fixed deposit rate. "
         "Super senior citizens earn an additional 0.80% per annum. A special 555-day tenure offers 7.55% per annum to senior citizens."),
        ("3. Deposit amount and tenure", "The minimum deposit is INR 10,000 and the maximum is INR 2 crore. Tenure ranges from 1 year to 5 years."),
    ]),
    ("Golden Years Fixed Deposit Scheme - Withdrawals", [
        ("4. Premature withdrawal", "Premature withdrawal is allowed after 7 days. A penalty of 1% is deducted from the applicable interest rate. "
         "The penalty is waived for withdrawals made to meet medical emergencies on submission of hospital bills."),
        ("5. Loan against deposit", "Customers may take an overdraft of up to 90% of the deposit amount at 1% above the deposit rate."),
        ("6. Interest payout", "Interest can be paid monthly, quarterly or on maturity. Form 15H can be submitted to avoid tax deduction at source where eligible."),
    ]),
])


def make_pdf(path: Path, pages):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    styles = getSampleStyleSheet()
    story = []
    for i, (title, sections) in enumerate(pages):
        story.append(Paragraph(BANK, styles["Title"]))
        story.append(Paragraph(title, styles["Heading1"]))
        for heading, body in sections:
            story += [Paragraph(heading, styles["Heading3"]), Paragraph(body, styles["BodyText"]), Spacer(1, 6)]
        story.append(Spacer(1, 18))
        story.append(Paragraph(f"{FOOT} - page {i + 1} of {len(pages)}", styles["Italic"]))
        if i < len(pages) - 1:
            story.append(PageBreak())
    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=A4, title=f"{BANK} - {pages[0][0]}", author=BANK).build(story)


def make_docx(path: Path, title: str, pages):
    import docx

    d = docx.Document()
    d.core_properties.title = f"{BANK} - {title}"
    for i, sections in enumerate(pages):
        d.add_heading(BANK, level=0) if i == 0 else None
        if i == 0:
            d.add_heading(title, level=1)
        for heading, body in sections:
            d.add_heading(heading, level=3)
            if body:
                d.add_paragraph(body)
            else:
                t = d.add_table(rows=0, cols=2)
                t.style = "Table Grid"
                for a, b in LOAN_TABLE:
                    cells = t.add_row().cells
                    cells[0].text, cells[1].text = a, b
        d.add_paragraph(f"{FOOT} - page {i + 1} of {len(pages)}").italic = True
        if i < len(pages) - 1:
            d.add_page_break()
    d.save(str(path))


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for name, pages in DOCS.items():
        make_pdf(OUT / name, pages)
    make_docx(OUT / LOAN_DOCX[0], LOAN_DOCX[1], LOAN_DOCX[2])
    (OUT / DISPUTE_TXT[0]).write_text("\f".join(DISPUTE_TXT[1]) + "\n" + FOOT + "\n", encoding="utf-8")
    make_pdf(OUT / DEMO_PDF[0], DEMO_PDF[1])
    for p in sorted(OUT.rglob("*.*")):
        print(f"{p.relative_to(OUT)}  {p.stat().st_size} bytes")


if __name__ == "__main__":
    main()
