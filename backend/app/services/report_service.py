import csv
import html
import io
from datetime import date
from typing import Any, Dict, Optional

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
from reportlab.platypus.flowables import Flowable
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.transaction import Transaction
from app.services import analytics_service as an
from app.utils.helpers import date_bounds, utcnow

MAX_EXPORT_ROWS = 50_000


def summary_report(db: Session, date_from: Optional[date], date_to: Optional[date]) -> Dict[str, Any]:
    return {
        "generated_at": utcnow().isoformat().replace("+00:00", "Z"),
        "period": {"date_from": date_from, "date_to": date_to},
        "overview": an.overview(db, date_from, date_to),
        "transaction_types": an.transaction_types(db, date_from, date_to)["types"],
        "investigations": an.investigations_analytics(db, date_from, date_to),
        "exports_available": ["csv", "pdf"],
    }


def transactions_csv(db: Session, date_from: Optional[date], date_to: Optional[date]) -> str:
    start, end = date_bounds(date_from, date_to)
    stmt = select(Transaction).order_by(Transaction.created_at.desc()).limit(MAX_EXPORT_ROWS)
    if start:
        stmt = stmt.where(Transaction.created_at >= start)
    if end:
        stmt = stmt.where(Transaction.created_at < end)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["transaction_id", "created_at_utc", "step", "transaction_type", "amount", "oldbalanceOrg",
                "oldbalanceDest", "fraud_score", "threshold", "prediction", "risk_level", "investigation_status"])
    for t in db.scalars(stmt):
        w.writerow([t.transaction_reference, t.created_at.isoformat(), t.step, t.transaction_type, t.amount,
                    t.oldbalanceOrg, t.oldbalanceDest, t.fraud_score, t.threshold, t.prediction,
                    t.risk_level, t.investigation_status])
    return buf.getvalue()


class _TypeBarChart(Flowable):
    """Small vector chart for transaction volume and model flags by type."""

    def __init__(self, rows: list[dict[str, Any]], width: float, height: float = 72 * mm):
        super().__init__()
        self.rows = rows
        self.width = width
        self.height = height

    def draw(self):
        canvas = self.canv
        left, right = 35 * mm, 4 * mm
        label_width = 27 * mm
        chart_width = self.width - left - right - label_width
        top = self.height - 9 * mm
        row_height = min(13 * mm, (self.height - 16 * mm) / max(1, len(self.rows)))
        maximum = max([int(row["total"]) for row in self.rows] + [1])
        for index, row in enumerate(self.rows):
            y = top - (index + 1) * row_height
            canvas.setFillColor(colors.HexColor("#33413A"))
            canvas.setFont("Helvetica", 8)
            canvas.drawString(0, y + 3, str(row["transaction_type"])[:18])
            total_width = chart_width * int(row["total"]) / maximum
            flagged_width = chart_width * int(row["suspicious"]) / maximum
            canvas.setFillColor(colors.HexColor("#DCE9E2"))
            canvas.roundRect(left + label_width, y, total_width, 6 * mm, 1.5 * mm, fill=1, stroke=0)
            canvas.setFillColor(colors.HexColor("#DC725E"))
            canvas.roundRect(left + label_width, y, flagged_width, 6 * mm, 1.5 * mm, fill=1, stroke=0)
            canvas.setFillColor(colors.HexColor("#33413A"))
            canvas.drawRightString(self.width, y + 2, f"{int(row['total']):,} total · {int(row['suspicious']):,} flagged")


def transactions_pdf(db: Session, date_from: Optional[date], date_to: Optional[date]) -> bytes:
    """Build a branded PDF from the same analytics summary used by the JSON report."""
    from app.services import analytics_service as an

    report = summary_report(db, date_from, date_to)
    overview = report["overview"]
    type_rows = report["transaction_types"]
    start, end = date_bounds(date_from, date_to)
    stmt = select(Transaction).order_by(Transaction.created_at.desc(), Transaction.id.desc()).limit(30)
    if start:
        stmt = stmt.where(Transaction.created_at >= start)
    if end:
        stmt = stmt.where(Transaction.created_at < end)
    transactions = list(db.scalars(stmt).all())
    fraud = an.fraud_trends(db, date_from, date_to)
    overview["confirmed_fraud_cases"] = sum(int(item["confirmed_fraud"]) for item in fraud["trend"])
    buffer = io.BytesIO()
    page_size = landscape(A4)
    doc = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        rightMargin=16 * mm,
        leftMargin=16 * mm,
        topMargin=18 * mm,
        bottomMargin=17 * mm,
        title="FraudShield AI Transaction Risk Report",
        author="FraudShield AI",
        subject="Date-filtered transaction and fraud summary",
        pageCompression=0,
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="FSBrand", parent=styles["Title"], fontName="Helvetica-Bold", fontSize=22, leading=25, textColor=colors.HexColor("#16372B"), alignment=TA_LEFT, spaceAfter=2))
    styles.add(ParagraphStyle(name="FSSub", parent=styles["Normal"], fontSize=9, leading=13, textColor=colors.HexColor("#65746C"), spaceAfter=7))
    styles.add(ParagraphStyle(name="FSSection", parent=styles["Heading2"], fontSize=13, leading=16, textColor=colors.HexColor("#18392D"), spaceBefore=10, spaceAfter=7))
    styles.add(ParagraphStyle(name="FSSmall", parent=styles["Normal"], fontSize=8, leading=11, textColor=colors.HexColor("#44534B")))
    styles.add(ParagraphStyle(name="FSRight", parent=styles["Normal"], fontSize=8, leading=11, textColor=colors.HexColor("#65746C"), alignment=TA_RIGHT))
    story = []
    story.append(Paragraph('FRAUDSHIELD <font color="#61A77D">AI</font>', styles["FSBrand"]))
    period_start = date_from.isoformat() if date_from else "All available dates"
    period_end = date_to.isoformat() if date_to else "Present"
    generated = report["generated_at"].replace("T", " ").replace("Z", " UTC")
    story.append(Paragraph(f"TRANSACTION RISK REPORT · {html.escape(period_start)} to {html.escape(period_end)}", styles["FSSub"]))
    story.append(Paragraph(f"Generated {html.escape(generated)} · Transaction records and analyst-confirmed outcomes are reported separately.", styles["FSSub"]))

    money = overview.get("average_amount")
    score = overview.get("average_fraud_score")
    kpis = [
        ["TRANSACTIONS", "MODEL FLAGGED", "CONFIRMED FRAUD", "AVERAGE AMOUNT", "AVERAGE MODEL SCORE"],
        [f"{overview.get('total_transactions', 0):,}", f"{overview.get('suspicious_transactions', 0):,}", f"{overview.get('confirmed_fraud_cases', 0):,}", f"{money:,.2f}" if money is not None else "Unavailable", f"{score:.4f}" if score is not None else "Unavailable"],
    ]
    kpi_table = Table(kpis, colWidths=[doc.width / 5] * 5, rowHeights=[8 * mm, 13 * mm])
    kpi_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EAF1EC")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#527060")),
        ("TEXTCOLOR", (0, 1), (-1, 1), colors.HexColor("#17271F")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 7),
        ("FONTSIZE", (0, 1), (-1, 1), 12),
        ("BOX", (0, 0), (-1, -1), .5, colors.HexColor("#D6E1D9")),
        ("INNERGRID", (0, 0), (-1, -1), .35, colors.HexColor("#D6E1D9")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
    ]))
    story.extend([Spacer(1, 3 * mm), kpi_table, Paragraph("Fraud and transaction statistics", styles["FSSection"])])
    story.append(Paragraph(f"Model-flag rate: {overview.get('suspicious_rate'):.2%}" if overview.get("suspicious_rate") is not None else "Model-flag rate: unavailable", styles["FSSmall"]))
    story.append(Paragraph("A model flag is a risk estimate, not a confirmed fraud finding. Confirmed fraud is counted from analyst investigation outcomes.", styles["FSSmall"]))
    if type_rows:
        story.extend([Paragraph("Transaction volume by type (bars show total; red segment shows model-flagged)", styles["FSSection"]), _TypeBarChart(type_rows, doc.width, height=min(72 * mm, max(35 * mm, (len(type_rows) * 14 + 15) * mm)))])
        table_data = [["Type", "Transactions", "Flagged by model", "Confirmed fraud", "Total amount"]]
        for row in type_rows:
            table_data.append([row["transaction_type"], f"{row['total']:,}", f"{row['suspicious']:,}", f"{row['confirmed_fraud']:,}", f"{row['total_amount']:,.2f}"])
        type_table = Table(table_data, colWidths=[doc.width * .20, doc.width * .16, doc.width * .18, doc.width * .18, doc.width * .28], repeatRows=1)
        type_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#173A2E")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F7F4")]),
            ("GRID", (0, 0), (-1, -1), .35, colors.HexColor("#D7E0D9")),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(type_table)

    performance = overview.get("verified_performance") or {}
    offline = overview.get("model_offline_metrics", {}).get("metrics")
    story.append(Paragraph("Model performance", styles["FSSection"]))
    if offline:
        fields = [("precision", "Precision"), ("recall", "Recall"), ("f1_score", "F1 score"), ("roc_auc", "ROC-AUC"), ("pr_auc", "PR-AUC")]
        offline_values = [f"{label}: {float(offline[key]):.2%}" for key, label in fields if key in offline]
        story.append(Paragraph("Historical offline evaluation (model artifact metadata): " + " · ".join(offline_values), styles["FSSmall"]))
    else:
        story.append(Paragraph("Historical offline evaluation metrics are unavailable.", styles["FSSmall"]))
    if performance.get("verified_cases", 0):
        story.append(Paragraph(
            f"Verified operational outcomes ({performance['verified_cases']} labelled investigations): "
            f"precision {performance['precision']:.2%}" if performance.get("precision") is not None else f"Verified operational outcomes: {performance['verified_cases']} labelled investigations; precision unavailable",
            styles["FSSmall"],
        ))
        story.append(Paragraph(
            f"Recall {performance['recall']:.2%}" if performance.get("recall") is not None else "Recall unavailable", styles["FSSmall"]
        ))
        story.append(Paragraph(html.escape(performance.get("caveat", "Verified investigations are a selected, non-random sample.")), styles["FSSmall"]))
    else:
        story.append(Paragraph("Verified operational performance is unavailable until analyst-confirmed outcomes are recorded.", styles["FSSmall"]))

    if transactions:
        story.append(Paragraph("Recent transaction records (up to 30)", styles["FSSection"]))
        tx_data = [["Reference", "Created (UTC)", "Type", "Amount", "Risk score", "Model result"]]
        for tx in transactions:
            tx_data.append([
                html.escape(tx.transaction_reference),
                tx.created_at.strftime("%Y-%m-%d %H:%M"),
                tx.transaction_type,
                f"{tx.amount:,.2f}",
                f"{tx.fraud_score:.2%}",
                tx.prediction,
            ])
        tx_table = Table(tx_data, colWidths=[doc.width * p for p in (.18, .20, .15, .17, .14, .16)], repeatRows=1)
        tx_table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#173A2E")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F4F7F4")]),
            ("GRID", (0, 0), (-1, -1), .35, colors.HexColor("#D7E0D9")),
            ("ALIGN", (3, 1), (4, -1), "RIGHT"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]))
        story.append(tx_table)
    if fraud.get("trend"):
        flagged = sum(int(item["suspicious"]) for item in fraud["trend"])
        confirmed = sum(int(item["confirmed_fraud"]) for item in fraud["trend"])
        story.extend([Spacer(1, 4 * mm), Paragraph(f"Period trend totals: {flagged:,} model-flagged transactions · {confirmed:,} transactions with confirmed-fraud outcomes.", styles["FSSmall"])])

    def footer(canvas, _doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#D6E1D9"))
        canvas.line(16 * mm, 13 * mm, page_size[0] - 16 * mm, 13 * mm)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#65746C"))
        canvas.drawString(16 * mm, 8 * mm, "FraudShield AI · Confidential operational report")
        canvas.drawRightString(page_size[0] - 16 * mm, 8 * mm, f"Page {_doc.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buffer.getvalue()
