"""The chat models a bot can use: deployments of the AI Foundry, plus the asking person's GitHub models."""
from fastapi import APIRouter, Depends, HTTPException

from .. import db, llm
from ..auth import current_user

router = APIRouter(prefix="/api")


@router.get("/models")
async def models(user: db.User = Depends(current_user)):
    try:
        return [{"name": m.name, "model": m.model, "format": m.format} for m in await llm.models_for(user.id)]
    except Exception as e:
        raise HTTPException(502, f"Kon de modellen niet ophalen: {e}")
