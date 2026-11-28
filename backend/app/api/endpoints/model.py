from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.database.session import get_db
from app.models.user import User
from app.services.ml_service import ml_service
from app.services.monitoring_service import monitoring_service

router = APIRouter(prefix="/model", tags=["Model"])


@router.get("/metadata")
def model_metadata(_: User = Depends(get_current_user)):
    """Model description, historical offline metrics and limitations (raises 503 if not loaded)."""
    return ml_service.describe()


@router.get("/monitoring")
def monitoring_history(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """Configuration and persisted drift/performance snapshots; predictions are not labels."""
    return monitoring_service.history(db, limit)


@router.post("/monitoring/run")
def run_monitoring(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    """Take an idempotent snapshot of the latest available transaction window."""
    return monitoring_service.run(db, force=True)
