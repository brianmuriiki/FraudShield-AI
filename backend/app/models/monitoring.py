from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.database import Base
from app.utils.helpers import utcnow


class ModelMonitoringRun(Base):
    """Aggregate drift/performance snapshot for one prediction window."""

    __tablename__ = "model_monitoring_runs"
    __table_args__ = (UniqueConstraint("window_end_transaction_id", name="uq_monitoring_window_end"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    window_number: Mapped[int] = mapped_column(Integer, index=True)
    reference_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    window_start_transaction_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    window_end_transaction_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )
    sample_size: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), index=True)
    feature_drift_json: Mapped[str] = mapped_column(Text, default="{}")
    prediction_drift_json: Mapped[str] = mapped_column(Text, default="{}")
    performance_json: Mapped[str] = mapped_column(Text, default="{}")
    window_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    window_ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
