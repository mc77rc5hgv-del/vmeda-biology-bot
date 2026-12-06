"""Маршруты состояния подписки, доступа и пробного просмотра Mini App."""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from services.content_access import ANATOMY_MAINTENANCE_NOTICE, EXAM_TRIAL_SUBJECTS, enter
from services.miniapp_policy import full_content_access, public_launch
from services.study_preview import ANATOMY_SAMPLES, HISTOLOGY_SAMPLE, HISTOLOGY_SAMPLE_IMAGE

from ..access_status import (
    MAINTENANCE_REASON, require_known_subject, subject_access, subject_is_open, subject_under_maintenance, subscription_summary,
)
from ..deps import get_current_user_id, get_fresh_bot_module
from ..schemas import AccessStatusResponse

router = APIRouter(prefix="/api/v1", tags=["access"])

PREVIEW_IMAGE_URL = "/api/v1/study-preview/micrograph"


@router.get("/study-preview")
def study_preview(_user_id: int = Depends(get_current_user_id)):
    from services.access import ANATOMY_HISTOLOGY_TIER_ID, ANATOMY_TEST_TIER_ID, SUBSCRIPTION_TIERS

    def offer(tier_id):
        cfg = SUBSCRIPTION_TIERS[tier_id]
        return {"id": tier_id, "price_rub": cfg["price_rub"], "price_stars": cfg["price_stars"]}

    return {
        "anatomy": ANATOMY_SAMPLES,
        "histology": {**HISTOLOGY_SAMPLE, "image_url": PREVIEW_IMAGE_URL},
        "bundle": offer(ANATOMY_HISTOLOGY_TIER_ID),
        "test_pass": offer(ANATOMY_TEST_TIER_ID),
    }


@router.get("/study-preview/micrograph")
def study_preview_micrograph(_user_id: int = Depends(get_current_user_id)):
    image = Path(__file__).resolve().parents[2] / "images" / "histology" / HISTOLOGY_SAMPLE_IMAGE
    if not image.is_file():
        raise HTTPException(status_code=404, detail="Учебное изображение не найдено")
    return FileResponse(image, media_type="image/jpeg")


@router.get("/subscription", response_model=AccessStatusResponse)
def get_subscription_summary(
    user_id: int = Depends(get_current_user_id),
    tb=Depends(get_fresh_bot_module),
) -> AccessStatusResponse:
    return subscription_summary(user_id, tb)


@router.get("/access/{subject_id}", response_model=AccessStatusResponse)
def get_subject_access(
    subject_id: str,
    user_id: int = Depends(get_current_user_id),
    tb=Depends(get_fresh_bot_module),
) -> AccessStatusResponse:
    return subject_access(subject_id, user_id, tb)


@router.post("/access/{subject_id}/enter")
async def enter_subject(subject_id: str, user_id: int = Depends(get_current_user_id), tb=Depends(get_fresh_bot_module)):
    require_known_subject(subject_id)
    if subject_under_maintenance(tb, user_id, subject_id):
        raise HTTPException(status_code=503, detail=ANATOMY_MAINTENANCE_NOTICE if subject_id == 'anatomy' else MAINTENANCE_REASON)
    if full_content_access(tb, user_id) or (public_launch() and subject_id not in EXAM_TRIAL_SUBJECTS):
        decision = {'allowed': subject_is_open(tb, user_id, subject_id), 'warning': False, 'trial_started': False}
    else:
        decision = enter(tb, user_id, subject_id)
    return {**decision, 'access': subject_access(subject_id, user_id, tb).model_dump()}
