"""Skills of a project (skills.py) and which bots have them. Every member may read, create, change and delete
skills and choose the skills of a bot, like everything else about bots."""
import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session

from .. import access, db, events, knowledge, skills
from ..auth import current_user
from ..sandbox import get_sandbox

router = APIRouter(prefix="/api")


def _fail(e: skills.SkillError):
    if isinstance(e, skills.Conflict):
        raise HTTPException(409, {"message": "De skill is intussen gewijzigd", "version": e.info.get("version"),
                                  "author": e.info.get("author", ""), "date": e.info.get("date", ""),
                                  "diff": e.info.get("diff", "")})
    msg = str(e)
    raise HTTPException(404 if msg.endswith("bestaat niet") else 400, msg)


def _bot_ref(b: db.Bot) -> dict:
    return {"id": b.id, "name": b.name, "handle": b.handle}


def _body(text: str) -> str:
    return re.sub(r"^---\s*\n.*?\n---\s*\n", "", text, count=1, flags=re.S).strip()


async def _all(session: Session, project_id: int) -> list[dict]:
    try:
        rows = await skills.list_skills(get_sandbox(), project_id)
    except skills.SkillError as e:
        raise HTTPException(502, str(e))
    skills.migrate(session, project_id, [s["name"] for s in rows])
    return rows


@router.get("/projects/{project_id}/skills")
async def list_skills(project_id: int, user: db.User = Depends(current_user),
                      session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    rows = await _all(session, project_id)
    users = skills.bots_with(session, project_id)
    return [s | {"bots": [_bot_ref(b) for b in sorted(users.get(s["name"], []), key=lambda b: b.name)]}
            for s in rows]


@router.get("/projects/{project_id}/skills/{name}")
async def read_skill(project_id: int, name: str, user: db.User = Depends(current_user),
                     session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        s = await skills.read_skill(get_sandbox(), project_id, name)
    except skills.SkillError as e:
        _fail(e)
    users = skills.bots_with(session, project_id).get(name, [])
    fm = skills.frontmatter(s["text"])
    return {"name": name, "description": fm.get("description", ""), "body": _body(s["text"]), "text": s["text"],
            "version": s["version"], "bots": [_bot_ref(b) for b in users]}


class SkillIn(BaseModel):
    name: str
    description: str = ""
    body: str = ""
    bots: list[int] = []  # bots that get the new skill right away


class SkillPut(BaseModel):
    description: str
    body: str
    base_version: str
    force: bool = False


class RenameIn(BaseModel):
    new_name: str
    base_version: str


def _changed(project_id: int, user_id: int | None = None) -> None:
    events.publish(project_id, {"type": "skills"})
    if user_id:  # a skill file changed: back up the knowledge base (as this person)
        knowledge.schedule(project_id, user_id)


@router.post("/projects/{project_id}/skills")
async def create_skill(project_id: int, body: SkillIn, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    bots = {b.id: b for b in skills.project_bots(session, project_id)}
    if any(i not in bots for i in body.bots):
        raise HTTPException(400, "Onbekende bot")
    try:
        name = skills.check_name(body.name)
        out = await skills.write_skill(get_sandbox(), project_id, name,
                                       skills.compose(name, body.description, body.body), None,
                                       skills.Author.person(user), create=True)
    except skills.SkillError as e:
        _fail(e)
    for i in body.bots:
        skills.link(session, i, name)
    _changed(project_id, user.id)
    return {"name": name, "version": out["version"]}


@router.put("/projects/{project_id}/skills/{name}")
async def update_skill(project_id: int, name: str, body: SkillPut, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        out = await skills.write_skill(get_sandbox(), project_id, name,
                                       skills.compose(name, body.description, body.body), body.base_version,
                                       skills.Author.person(user), force=body.force)
    except skills.SkillError as e:
        _fail(e)
    _changed(project_id, user.id)
    return {"name": name, "version": out["version"]}


@router.delete("/projects/{project_id}/skills/{name}")
async def delete_skill(project_id: int, name: str, base_version: str, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        await skills.delete_skill(get_sandbox(), project_id, name, base_version, skills.Author.person(user))
    except skills.SkillError as e:
        _fail(e)
    skills.unlink_all(session, project_id, name)
    _changed(project_id, user.id)
    return {"ok": True}


@router.post("/projects/{project_id}/skills/{name}/rename")
async def rename_skill(project_id: int, name: str, body: RenameIn, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        new = skills.check_name(body.new_name)
        out = await skills.rename_skill(get_sandbox(), project_id, name, new, body.base_version,
                                        skills.Author.person(user))
    except skills.SkillError as e:
        _fail(e)
    skills.rename_links(session, project_id, name, new)
    _changed(project_id, user.id)
    return {"name": new, "version": out["version"]}


@router.get("/projects/{project_id}/skills/{name}/history")
async def skill_history(project_id: int, name: str, user: db.User = Depends(current_user),
                        session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        return await skills.history(get_sandbox(), project_id, name)
    except skills.SkillError as e:
        _fail(e)


@router.get("/projects/{project_id}/skills/{name}/history/{sha}")
async def skill_change(project_id: int, name: str, sha: str, user: db.User = Depends(current_user),
                       session: Session = Depends(db.get_session)):
    access.member_project(session, user, project_id)
    try:
        return await skills.show(get_sandbox(), project_id, name, sha)
    except skills.SkillError as e:
        _fail(e)


class BotSkillsIn(BaseModel):
    skills: list[str]


@router.get("/bots/{bot_id}/skills")
async def bot_skills(bot_id: int, user: db.User = Depends(current_user), session: Session = Depends(db.get_session)):
    b, p = access.member_bot(session, user, bot_id)
    await _all(session, p.id)  # runs the one-time migration of existing bots first
    return {"skills": skills.linked(session, b.id)}


@router.put("/bots/{bot_id}/skills")
async def set_bot_skills(bot_id: int, body: BotSkillsIn, user: db.User = Depends(current_user),
                         session: Session = Depends(db.get_session)):
    b, p = access.member_bot(session, user, bot_id)
    existing = {s["name"] for s in await _all(session, p.id)}
    unknown = sorted(set(body.skills) - existing)
    if unknown:
        raise HTTPException(400, f"Onbekende skill: {', '.join(unknown)}")
    skills.set_linked(session, b.id, body.skills)
    _changed(p.id)
    return {"skills": skills.linked(session, b.id)}
