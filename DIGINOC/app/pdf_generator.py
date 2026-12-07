"""Digital No Due Certificate PDF & QR code generator using ReportLab."""

from __future__ import annotations

import io
from typing import Any

import qrcode
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

COLLEGE_NAME = "KS SCHOOL OF ENGINEERING AND MANAGEMENT"
COLLEGE_SUBTITLE = "Approved by AICTE | Affiliated to Visvesvaraya Technological University"
CERT_STATEMENT = (
    "This is to certify that the above-mentioned student has cleared all the required "
    "academic, library, and financial dues of the institution and is eligible for Hall Ticket issuance."
)


def _draw_wrapped_text(
    c: canvas.Canvas,
    text: str,
    x: float,
    y: float,
    max_width: float,
    font_name: str,
    font_size: int,
    line_height: float,
) -> float:
    """Draw word-wrapped text and return the final Y baseline."""
    c.setFont(font_name, font_size)
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if c.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)

    cur_y = y
    for line in lines:
        c.drawString(x, cur_y, line)
        cur_y -= line_height
    return cur_y


def _draw_emblem(c: canvas.Canvas, cx: float, cy: float) -> None:
    """Draw an institutional shield emblem directly in PDF vector graphics."""
    c.saveState()
    c.setFillColor(colors.HexColor("#0F294A"))
    c.setStrokeColor(colors.HexColor("#3B82F6"))
    c.setLineWidth(1.5)
    c.circle(cx, cy, 26, stroke=1, fill=1)
    c.setStrokeColor(colors.HexColor("#DBEAFE"))
    c.setLineWidth(0.8)
    c.circle(cx, cy, 22, stroke=1, fill=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(cx, cy + 2, "KSSEM")
    c.setFont("Helvetica", 6.5)
    c.setFillColor(colors.HexColor("#BFDBFE"))
    c.drawCentredString(cx, cy - 9, "EST. 1998")
    c.restoreState()


def generate_certificate_pdf(cert_data: dict[str, Any], verify_url: str) -> bytes:
    """Render a formal Digital No Due Certificate PDF with embedded QR code."""
    buffer = io.BytesIO()
    width, height = A4
    c = canvas.Canvas(buffer, pagesize=A4)
    c.setTitle(f"Digital No Due Certificate - {cert_data['usn']}")

    navy = colors.HexColor("#0F294A")
    blue = colors.HexColor("#1E40AF")
    light_blue_bg = colors.HexColor("#EFF6FF")
    border_blue = colors.HexColor("#93C5FD")
    green = colors.HexColor("#15803D")
    green_bg = colors.HexColor("#DCFCE7")
    slate = colors.HexColor("#334155")

    # Outer double border
    c.setStrokeColor(navy)
    c.setLineWidth(3)
    c.rect(24, 24, width - 48, height - 48, stroke=1, fill=0)
    c.setStrokeColor(border_blue)
    c.setLineWidth(1)
    c.rect(32, 32, width - 64, height - 64, stroke=1, fill=0)

    # Top Navy Banner
    c.setFillColor(navy)
    c.rect(32, height - 132, width - 64, 100, stroke=0, fill=1)
    _draw_emblem(c, 78, height - 82)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 15)
    c.drawCentredString(width / 2 + 16, height - 68, COLLEGE_NAME)
    c.setFont("Helvetica", 9.5)
    c.setFillColor(colors.HexColor("#DBEAFE"))
    c.drawCentredString(width / 2 + 16, height - 86, COLLEGE_SUBTITLE)
    c.setFont("Helvetica-Bold", 9.5)
    c.setFillColor(colors.HexColor("#93C5FD"))
    c.drawCentredString(width / 2 + 16, height - 104, "OFFICE OF THE REGISTRAR & EXAMINATION CELL")

    # Title Ribbon
    c.setFillColor(light_blue_bg)
    c.setStrokeColor(border_blue)
    c.setLineWidth(1)
    c.roundRect(70, height - 184, width - 140, 36, 6, stroke=1, fill=1)
    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 17)
    c.drawCentredString(width / 2, height - 172, "DIGITAL NO DUE CERTIFICATE")

    # Metadata bar: Certificate ID & Date of Issue
    c.setFillColor(slate)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(52, height - 212, f"Certificate ID: {cert_data['certificate_number']}")
    c.drawRightString(width - 52, height - 212, f"Date of Issue: {cert_data['issued_at'][:10]}")

    # Student Information Card
    box_top = height - 230
    box_height = 135
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.roundRect(52, box_top - box_height, width - 104, box_height, 6, stroke=1, fill=1)

    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(68, box_top - 22, "STUDENT DETAILS")
    c.setStrokeColor(border_blue)
    c.line(68, box_top - 28, width - 68, box_top - 28)

    rows = [
        ("Student Name", cert_data["student_name"]),
        ("USN / Student ID", cert_data["usn"]),
        ("Department", f"{cert_data['department_name']} ({cert_data['department_code']})"),
        ("Semester / Academic Year", f"Semester {cert_data['semester']}  |  {cert_data['academic_year']}"),
    ]
    row_y = box_top - 50
    for label, val in rows:
        c.setFont("Helvetica-Bold", 10)
        c.setFillColor(slate)
        c.drawString(68, row_y, f"{label}:")
        c.setFont("Helvetica", 10.5)
        c.setFillColor(navy)
        c.drawString(225, row_y, str(val))
        row_y -= 22

    # Certification Statement Box
    stmt_top = box_top - box_height - 20
    c.setFillColor(light_blue_bg)
    c.setStrokeColor(blue)
    c.setLineWidth(1)
    c.roundRect(52, stmt_top - 64, width - 104, 64, 6, stroke=1, fill=1)
    c.setFillColor(navy)
    _draw_wrapped_text(c, CERT_STATEMENT, 68, stmt_top - 24, width - 136, "Helvetica-Bold", 10.5, 16)

    # Department Clearance Table
    tbl_top = stmt_top - 86
    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(52, tbl_top, "DEPARTMENTAL CLEARANCE SUMMARY")

    header_y = tbl_top - 28
    c.setFillColor(navy)
    c.rect(52, header_y, width - 104, 24, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(64, header_y + 8, "Department / Authority")
    c.drawString(255, header_y + 8, "Status")
    c.drawString(345, header_y + 8, "Verified By & Timestamp")

    clearance_rows = [
        (
            "Faculty Approval Status",
            cert_data.get("faculty_status", "APPROVED"),
            f"{cert_data.get('faculty_approver', 'Assigned Faculty')} ({cert_data.get('faculty_date', cert_data['issued_at'][:10])})",
        ),
        (
            "Library Clearance Status",
            cert_data.get("library_status", "APPROVED"),
            f"{cert_data.get('library_approver', 'Library Dept.')} ({cert_data.get('library_date', cert_data['issued_at'][:10])})",
        ),
        (
            "Office / Accounts Clearance Status",
            cert_data.get("office_status", "APPROVED"),
            f"{cert_data.get('office_approver', 'Accounts Office')} ({cert_data.get('office_date', cert_data['issued_at'][:10])})",
        ),
    ]

    cur_y = header_y - 28
    for idx, (dept_label, status_text, verifier) in enumerate(clearance_rows):
        bg = colors.white if idx % 2 == 0 else colors.HexColor("#F8FAFC")
        c.setFillColor(bg)
        c.setStrokeColor(colors.HexColor("#CBD5E1"))
        c.rect(52, cur_y, width - 104, 28, stroke=1, fill=1)

        c.setFillColor(navy)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(64, cur_y + 10, dept_label)

        # Green Approved Pill
        c.setFillColor(green_bg)
        c.setStrokeColor(green)
        c.roundRect(252, cur_y + 6, 74, 16, 4, stroke=1, fill=1)
        c.setFillColor(green)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawCentredString(289, cur_y + 11, status_text)

        c.setFillColor(slate)
        c.setFont("Helvetica", 8.8)
        c.drawString(345, cur_y + 10, verifier[:38])
        cur_y -= 28

    # Hall Ticket Eligibility Stamp
    elig_y = cur_y - 34
    c.setFillColor(green_bg)
    c.setStrokeColor(green)
    c.setLineWidth(1.5)
    c.roundRect(52, elig_y, width - 104, 30, 6, stroke=1, fill=1)
    c.setFillColor(green)
    c.setFont("Helvetica-Bold", 11)
    c.drawCentredString(width / 2, elig_y + 10, "HALL TICKET STATUS: ELIGIBLE FOR HALL TICKET ISSUANCE")

    # QR Code & Authorized Verification Footer
    qr = qrcode.QRCode(version=2, box_size=6, border=2)
    qr.add_data(verify_url)
    qr.make(fit=True)
    qr_img = qr.make_image(fill_color="#0F294A", back_color="white").convert("RGB")
    qr_buf = io.BytesIO()
    qr_img.save(qr_buf, format="PNG")
    qr_buf.seek(0)

    footer_y = 74
    c.drawImage(ImageReader(qr_buf), 54, footer_y, width=96, height=96)

    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(164, footer_y + 76, "AUTHORIZED DIGITAL VERIFICATION")
    c.setFillColor(slate)
    c.setFont("Helvetica", 8.5)
    c.drawString(164, footer_y + 60, "Scan the QR code or visit the institutional verification portal to validate authenticity.")
    c.drawString(164, footer_y + 45, f"Certificate ID: {cert_data['certificate_number']}")
    c.drawString(164, footer_y + 30, f"Verification Token: {cert_data['verification_token']}")
    c.setFont("Helvetica-Oblique", 8)
    c.drawString(164, footer_y + 12, "This is a system-generated digital certificate and does not require a physical signature.")

    c.setStrokeColor(navy)
    c.line(width - 190, footer_y + 28, width - 52, footer_y + 28)
    c.setFillColor(navy)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawCentredString(width - 121, footer_y + 14, "Controller of Examinations")

    c.showPage()
    c.save()
    return buffer.getvalue()
