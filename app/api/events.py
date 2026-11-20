"""SSE stream of a project's live events."""
import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlmodel import Session

from .. import access, db, events
from ..auth import current_user

router = APIRouter(prefix="/api")


@router.get("/projects/{project_id}/events")
def project_events(project_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)

    async def stream():
        yield ": connected\n\n"
        async for event in events.subscribe(project_id):
            with Session(db.get_engine()) as s:  # a removed member or an archived project stops the stream
                p = s.get(db.Project, project_id)
                if p is None or p.archived_at is not None or access.membership(s, user, project_id) is None:
                    return
            yield f"data: {json.dumps(event, default=str)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
