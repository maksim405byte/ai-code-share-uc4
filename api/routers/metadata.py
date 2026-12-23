from fastapi import APIRouter, Depends

from api.config import settings
from api.dependencies import get_snapshot, get_settings
from api.schemas.report import Meta
from api.services import report_service as svc
from core.repository import RepositorySnapshot

router = APIRouter(tags=["meta"])


@router.get("/meta", response_model=Meta)
def meta(snapshot: RepositorySnapshot = Depends(get_snapshot)):
    return svc.get_meta(snapshot)