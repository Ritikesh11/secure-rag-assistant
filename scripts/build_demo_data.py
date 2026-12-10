"""Rebuild synthetic fixtures only. No real company or employee data."""

from pathlib import Path
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject

ROOT = Path(__file__).resolve().parents[1] / "data/sample_docs"
DOCUMENTS = {
    "company/internal/office-hours.md": (
        "Office Hours",
        "Core collaboration hours are 10 AM to 3 PM Eastern Time. Employees can schedule focus work outside these hours.",
    ),
    "company/internal/equipment-support.md": (
        "Equipment Support",
        "Employees should report broken laptops to the service desk within one business day. Standard replacement laptops ship within three business days.",
    ),
    "company/internal/travel-policy.md": (
        "Travel Policy",
        "Domestic travel requires manager approval before booking. Economy airfare and hotels up to USD 180 per night are reimbursable.",
    ),
    "finance/confidential/expense-reimbursement.md": (
        "Expense Reimbursement",
        "Expense reimbursement receipts must be submitted within 30 days of purchase. Finance pays approved expense reimbursements every Friday.",
    ),
    "finance/confidential/invoice-processing.md": (
        "Invoice Processing",
        "Approved vendor invoices are paid on net 30 terms. Invoice discrepancies must be resolved before a payment is scheduled.",
    ),
    "finance/confidential/procurement-thresholds.md": (
        "Procurement Thresholds",
        "Procurement purchases above USD 5000 require two vendor quotes. Purchases above USD 20000 additionally require the finance director's approval.",
    ),
    "hr/confidential/onboarding-checklist.md": (
        "Onboarding Checklist",
        "New employee onboarding must be completed within ten business days. HR schedules security training during the first week.",
    ),
    "hr/confidential/performance-reviews.md": (
        "Performance Reviews",
        "Employee performance reviews take place in March and September. Managers submit written feedback five business days before each review meeting.",
    ),
    "hr/restricted/payroll-calendar.md": (
        "Payroll Calendar",
        "Payroll is processed on the 15th and last business day of each month. Payroll bank details must be updated five business days before processing.",
    ),
    "marketing/confidential/campaign-approval.md": (
        "Campaign Approval",
        "Marketing campaigns need brand review before launch. Campaigns with budgets above USD 50000 also require approval from the marketing director.",
    ),
    "marketing/confidential/lead-handoff.md": (
        "Lead Handoff",
        "Marketing leads with a score of 75 or higher are handed to sales. Sales acknowledges qualified leads within one business day.",
    ),
    "marketing/confidential/brand-assets.md": (
        "Brand Assets",
        "Marketing brand assets are reviewed every quarter. Approved logos are stored in the Brand Library and must not be recolored.",
    ),
    "engineering/confidential/release-checklist.md": (
        "Release Checklist",
        "Engineering releases require two code reviewers and passing unit tests. Production releases run on Tuesdays and Thursdays.",
    ),
    "engineering/confidential/backup-retention.md": (
        "Backup Retention",
        "Engineering database backups are retained for 35 days. A restore drill is performed on the first Monday of every month.",
    ),
    "legal/restricted/data-retention.md": (
        "Data Retention",
        "Legal contract records are retained for seven years after termination. Legal holds suspend normal deletion schedules.",
    ),
    "legal/restricted/vendor-review.md": (
        "Vendor Review",
        "Legal completes standard vendor contract reviews within five business days. Nonstandard liability clauses require senior counsel approval.",
    ),
    "executive/restricted/quarterly-review.md": (
        "Quarterly Review",
        "Executive quarterly business reviews take place in the second week of each quarter. Department heads submit updates seven calendar days beforehand.",
    ),
}
PDFS = {
    "company/internal/employee-handbook.pdf": [
        (
            "Employee Handbook - Workspace",
            "Meeting rooms must be released after 15 minutes if unused.",
        ),
        (
            "Employee Handbook - Learning",
            "The employee learning allowance is USD 600 per year.",
            "Learning allowance requests require manager approval before purchase.",
        ),
    ],
    "finance/confidential/vendor-payment-guide.pdf": [
        (
            "Vendor Payment Guide - Validation",
            "Finance validates vendor bank details by a callback to the registered contact.",
        ),
        (
            "Vendor Payment Guide - Approval",
            "Emergency vendor payments require approval from two finance managers.",
            "The emergency payment cutoff is 2 PM Eastern Time.",
        ),
    ],
}


def write_pdf(path, pages):
    writer = PdfWriter()
    for lines in pages:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})}
        )
        escaped = [
            line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in lines
        ]
        stream = DecodedStreamObject()
        stream.set_data(
            (
                "BT /F1 10 Tf 50 740 Td 18 TL "
                + " T* ".join(f"({line}) Tj" for line in escaped)
                + " ET"
            ).encode("ascii")
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        writer.write(handle)


def main():
    for name, (title, text) in DOCUMENTS.items():
        path = ROOT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        content = f"# {title}\n\n{text}\n"
        if path.exists() and path.read_text() != content:
            raise ValueError(f"Refusing to overwrite modified fixture: {path}")
        path.write_text(content, encoding="utf-8")
    for name, pages in PDFS.items():
        path = ROOT / name
        if not path.exists():
            write_pdf(path, pages)
    for catalog in sorted(ROOT.rglob("document-catalog.md")):
        department = catalog.parent.parent.name
        entries = []
        for path in sorted((ROOT / department).rglob("*")):
            if not path.is_file() or path == catalog or path.suffix not in {".md", ".pdf", ".txt"}:
                continue
            title = path.stem.replace("-", " ").title()
            if path.suffix == ".md":
                title = path.read_text().splitlines()[0].removeprefix("# ")
            entries.append(f"- {title} ({path.parent.name}; {path.name})")
        catalog.write_text(
            f"# {department.title()} Document Catalog\n\nSynthetic {department} documents:\n\n"
            + "\n".join(entries)
            + "\n"
        )
    print(f"Synthetic documents: {len(list(ROOT.rglob('*.md'))) + len(list(ROOT.rglob('*.pdf')))}")


if __name__ == "__main__":
    main()
