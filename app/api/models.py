"""The chat models a bot can use: deployments of the AI Foundry."""
from fastapi import APIRouter, Depends, HTTPException

from .. import db, llm
from ..auth import current_user

router = APIRouter(prefix="/api")


@router.get("/models")
async def models(_: db.User = Depends(current_user)):
    try:
        return [{"name": m.name, "model": m.model, "format": m.format} for m in await llm.list_deployments()]
    except Exception as e:
        raise HTTPException(502, f"Kon de modellen niet ophalen: {e}")
