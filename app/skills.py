"""Skills: step-by-step instructions a bot loads when it needs them, stored per project in the knowledge base.

The knowledge base is the git repo /workspace/knowledge on the project computer; a skill is the file
skills/<name>/SKILL.md with frontmatter `name` and `description` and the steps below it. One central place per
project, so several bots can have the same skill; which bots have which skill is in the database (db.BotSkill).

Every change is a git commit with the right author (the person, or "<bot> (bot)" with the person it worked for as
`Requested-by`), so the history shows who changed what and every change can be reverted. A change states the
version it started from (sha256 of the file); when the file changed in the meantime it is refused with the last
author and the diff, so nobody silently overwrites someone else's work.

Bots that existed before skills arrived get all skills of the project once, the first time the app reads the
skills (Bot.skills_pending_all); a new bot starts without skills.
"""
import json
import re
from dataclasses import dataclass
from typing import Optional

from sqlmodel import Session, select

from . import db

KB_DIR = "knowledge"
NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
MAX_CHARS = 20_000
DESCRIPTION_LIMIT = 300

# Runs inside the project computer. argv: workspace; a JSON request on stdin; prints one JSON line.
# All changes run under one lock, so two bots or a bot and a person never commit over each other.
_KB = r'''
import fcntl, hashlib, json, os, re, shutil, subprocess, sys
ws = os.path.realpath(sys.argv[1]); kb = os.path.join(ws, "knowledge"); sk = os.path.join(kb, "skills")
req = json.loads(sys.stdin.read())
op = req["op"]

def ver(b): return hashlib.sha256(b).hexdigest()
def path(n): return os.path.join(sk, n, "SKILL.md")
def git(*a, env=None):
    return subprocess.run(["git", "-C", kb, "-c", "core.hooksPath=/dev/null", *a], capture_output=True, text=True,
                          env=env)
def fm(text):
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    out = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith((" ", "\t")):
                k, v = line.split(":", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out
def read(n):
    try:
        return open(path(n), "rb").read()
    except FileNotFoundError:
        return None
def done(**kw):
    print(json.dumps(kw)); sys.exit(0)
def last_change(n):
    rel = f"skills/{n}/SKILL.md"
    dirty = git("diff", "HEAD", "--", rel).stdout if os.path.isdir(os.path.join(kb, ".git")) else ""
    if dirty:
        return {"author": "(nog niet vastgelegd)", "diff": dirty[-6000:]}
    log = git("log", "-1", "--format=%an|%ad", "--date=iso", "-p", "--", rel).stdout
    head, _, diff = log.partition("\n")
    author, _, date = head.partition("|")
    return {"author": author, "date": date, "diff": diff[-6000:]}
def commit(paths, message, a):
    if not os.path.isdir(os.path.join(kb, ".git")):
        os.makedirs(kb, exist_ok=True)
        subprocess.run(["git", "init", "-q", "-b", "main", kb], capture_output=True)
    env = dict(os.environ, GIT_AUTHOR_NAME=a["name"], GIT_AUTHOR_EMAIL=a["email"],
               GIT_COMMITTER_NAME=a["name"], GIT_COMMITTER_EMAIL=a["email"])
    git("add", "-A", "--", *paths, env=env)
    if git("diff", "--cached", "--quiet", "--", *paths).returncode == 0:
        return ""
    r = git("commit", "-q", "-m", message, "--", *paths, env=env)
    if r.returncode:
        done(error="commit mislukt: " + (r.stderr or r.stdout)[-500:])
    return git("rev-parse", "--short", "HEAD").stdout.strip()

if op == "list":
    out = []
    if os.path.isdir(sk):
        for n in sorted(os.listdir(sk)):
            b = read(n) if os.path.isdir(os.path.join(sk, n)) else None
            if b is None:
                continue
            t = b.decode("utf-8", "replace"); f = fm(t)
            out.append({"name": n, "description": f.get("description", ""), "version": ver(b),
                        "valid": f.get("name") == n and bool(f.get("description"))})
    done(skills=out)
if op == "read":
    b = read(req["name"])
    if b is None:
        done(error="not_found")
    done(text=b.decode("utf-8", "replace"), version=ver(b))
if op == "history":
    rel = f"skills/{req['name']}"
    if not os.path.isdir(os.path.join(kb, ".git")):
        done(commits=[])
    log = git("log", "-n", str(req.get("limit", 50)), "--format=%h%x1f%an%x1f%aI%x1f%s", "--follow", "--",
              rel + "/SKILL.md").stdout
    done(commits=[dict(zip(("sha", "author", "date", "message"), l.split("\x1f"))) for l in log.splitlines() if l])
if op == "show":
    if not re.fullmatch(r"[0-9a-f]{4,40}", req["sha"]):
        done(error="not_found")
    rel = f"skills/{req['name']}/SKILL.md"
    r = git("show", "--format=%h%x1f%an%x1f%aI%x1f%s", "--patch", req["sha"], "--", rel)
    if r.returncode:
        done(error="not_found")
    head, _, diff = r.stdout.partition("\n")
    sha, author, date, message = (head.split("\x1f") + ["", "", "", ""])[:4]
    done(sha=sha, author=author, date=date, message=message, diff=diff.lstrip("\n"))

os.makedirs(os.path.join(ws, ".teambots"), exist_ok=True)
lock = open(os.path.join(ws, ".teambots", "knowledge.lock"), "w")
fcntl.flock(lock, fcntl.LOCK_EX)
a = req["author"]; msg = req["message"]; n = req["name"]
if op in ("write", "delete", "rename"):
    cur = read(n)
    cur_v = ver(cur) if cur is not None else None
    if op == "write" and req.get("create") and cur is not None:
        done(error="exists")
    if op != "write" and cur is None:
        done(error="not_found")
    if not req.get("force") and cur_v != req.get("base"):
        done(error="conflict", version=cur_v, **last_change(n))
if op == "write":
    os.makedirs(os.path.join(sk, n), exist_ok=True)
    data = req["text"].encode()
    open(path(n), "wb").write(data)
    done(version=ver(data), commit=commit([f"skills/{n}"], msg, a))
if op == "delete":
    shutil.rmtree(os.path.join(sk, n))
    done(commit=commit([f"skills/{n}"], msg, a))
if op == "rename":
    new = req["new_name"]
    if os.path.exists(os.path.join(sk, new)):
        done(error="exists")
    os.rename(os.path.join(sk, n), os.path.join(sk, new))
    t = open(path(new), encoding="utf-8").read()
    t = re.sub(r"^(---\s*\n(?:.*?\n)?)name:[^\n]*", lambda m: m.group(1) + "name: " + new, t, count=1, flags=re.S)
    open(path(new), "w", encoding="utf-8").write(t)
    done(version=ver(t.encode()), commit=commit([f"skills/{n}", f"skills/{new}"], msg, a))
done(error="unknown op")
'''


class SkillError(ValueError):
    """A refused skill operation; the message is shown to the person or the bot."""


class Conflict(SkillError):
    def __init__(self, name: str, info: dict):
        self.info = info
        super().__init__(f"skill {name} is intussen gewijzigd door {info.get('author') or 'iemand anders'}"
                         + (f" ({info['date']})" if info.get("date") else "")
                         + "; lees hem opnieuw (use_skill) en pas je wijziging daarop aan."
                         + (f"\n\nLaatste wijziging:\n{info['diff']}" if info.get("diff") else ""))


@dataclass
class Author:
    name: str
    email: str
    requested_by: str = ""  # for a bot: the person it worked for

    @staticmethod
    def person(user: db.User) -> "Author":
        return Author(user.name or user.email, user.email)

    @staticmethod
    def bot(bot: db.Bot, requester: Optional[db.User] = None) -> "Author":
        who = (requester.name or requester.email) if requester else ""
        return Author(f"{bot.name} (bot)", f"{bot.handle}@teambots.local", who)

    def message(self, text: str) -> str:
        return text + (f"\n\nRequested-by: {self.requested_by}" if self.requested_by else "")


def check_name(name: str) -> str:
    name = (name or "").strip()
    if not NAME.match(name):
        raise SkillError("naam van een skill: kleine letters, cijfers en -, max 63 tekens (bv. deploy-teambots)")
    return name


def frontmatter(text: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    out = {}
    if m:
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith((" ", "\t")):
                k, v = line.split(":", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def compose(name: str, description: str, body: str) -> str:
    """A SKILL.md from its parts; the description stays on one line."""
    description = " ".join((description or "").split())
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{(body or '').strip()}\n"


def check_text(name: str, text: str) -> str:
    if len(text) > MAX_CHARS:
        raise SkillError(f"skill is {len(text)} tekens, het maximum is {MAX_CHARS}")
    fm = frontmatter(text)
    if fm.get("name") != name:
        raise SkillError(f"SKILL.md moet beginnen met frontmatter (---) met `name: {name}`")
    if not fm.get("description"):
        raise SkillError("SKILL.md heeft in de frontmatter een `description` nodig: wanneer gebruik je deze skill")
    if len(fm["description"]) > DESCRIPTION_LIMIT:
        raise SkillError(f"description is langer dan {DESCRIPTION_LIMIT} tekens")
    return text


async def _call(sandbox, project_id: int, request: dict) -> dict:
    workspace = sandbox.workspace(project_id) if hasattr(sandbox, "workspace") else "/workspace"
    r = await sandbox.run(project_id, ["python3", "-c", _KB, workspace], json.dumps(request).encode(), {}, 60)
    lines = r.output.strip().splitlines()
    try:
        out = json.loads(lines[-1])
    except (ValueError, IndexError):
        raise SkillError(f"kennisbank niet bereikbaar: {r.output.strip()[-300:]}")
    if out.get("error") == "not_found":
        raise SkillError(f"skill {request.get('name')} bestaat niet")
    if out.get("error") == "exists":
        raise SkillError(f"skill {request.get('new_name') or request.get('name')} bestaat al")
    if out.get("error") == "conflict":
        raise Conflict(request["name"], out)
    if out.get("error"):
        raise SkillError(out["error"])
    return out


async def list_skills(sandbox, project_id: int) -> list[dict]:
    """[{name, description, version, valid}] of every skills/<name>/SKILL.md, by name."""
    return (await _call(sandbox, project_id, {"op": "list"}))["skills"]


async def read_skill(sandbox, project_id: int, name: str) -> dict:
    """{text, version}"""
    return await _call(sandbox, project_id, {"op": "read", "name": check_name(name)})


async def history(sandbox, project_id: int, name: str) -> list[dict]:
    return (await _call(sandbox, project_id, {"op": "history", "name": check_name(name)}))["commits"]


async def show(sandbox, project_id: int, name: str, sha: str) -> dict:
    return await _call(sandbox, project_id, {"op": "show", "name": check_name(name), "sha": sha})


async def write_skill(sandbox, project_id: int, name: str, text: str, base: Optional[str], author: Author,
                      create: bool = False, force: bool = False) -> dict:
    """create: the skill must not exist yet. Otherwise base is the version the change started from."""
    name = check_name(name)
    check_text(name, text)
    what = f"maakt skill {name}" if create else f"past skill {name} aan"
    return await _call(sandbox, project_id, {
        "op": "write", "name": name, "text": text, "base": base, "create": create, "force": force,
        "author": {"name": author.name, "email": author.email}, "message": author.message(f"{author.name} {what}")})


async def delete_skill(sandbox, project_id: int, name: str, base: Optional[str], author: Author,
                       force: bool = False) -> dict:
    name = check_name(name)
    return await _call(sandbox, project_id, {"op": "delete", "name": name, "base": base, "force": force,
                                             "author": {"name": author.name, "email": author.email},
                                             "message": author.message(f"{author.name} verwijdert skill {name}")})


async def rename_skill(sandbox, project_id: int, name: str, new_name: str, base: Optional[str], author: Author,
                       force: bool = False) -> dict:
    name, new_name = check_name(name), check_name(new_name)
    return await _call(sandbox, project_id, {
        "op": "rename", "name": name, "new_name": new_name, "base": base, "force": force,
        "author": {"name": author.name, "email": author.email},
        "message": author.message(f"{author.name} hernoemt skill {name} naar {new_name}")})


# ---------- which bot has which skill ---------------------------------------------------------------------------

def project_bots(session: Session, project_id: int) -> list[db.Bot]:
    return list(session.exec(select(db.Bot).where(db.Bot.project_id == project_id,
                                                  db.Bot.deleted_at == None)).all())  # noqa: E711


def migrate(session: Session, project_id: int, names: list[str]) -> None:
    """Bots from before skills existed get every skill the project has now, once."""
    changed = False
    for bot in project_bots(session, project_id):
        if bot.skills_pending_all:
            have = set(linked(session, bot.id))
            for n in names:
                if n not in have:
                    session.add(db.BotSkill(bot_id=bot.id, skill_name=n))
            bot.skills_pending_all = False
            session.add(bot)
            changed = True
    if changed:
        session.commit()


def linked(session: Session, bot_id: int) -> list[str]:
    return sorted(session.exec(select(db.BotSkill.skill_name).where(db.BotSkill.bot_id == bot_id)).all())


def link(session: Session, bot_id: int, name: str) -> None:
    if name not in linked(session, bot_id):
        session.add(db.BotSkill(bot_id=bot_id, skill_name=name))
        session.commit()


def set_linked(session: Session, bot_id: int, names: list[str]) -> None:
    rows = session.exec(select(db.BotSkill).where(db.BotSkill.bot_id == bot_id)).all()
    want = set(names)
    for r in rows:
        if r.skill_name not in want:
            session.delete(r)
    for n in want - {r.skill_name for r in rows}:
        session.add(db.BotSkill(bot_id=bot_id, skill_name=n))
    session.commit()


def bots_with(session: Session, project_id: int) -> dict[str, list[db.Bot]]:
    bots = {b.id: b for b in project_bots(session, project_id)}
    out: dict[str, list[db.Bot]] = {}
    if bots:
        for r in session.exec(select(db.BotSkill).where(db.BotSkill.bot_id.in_(list(bots)))).all():
            out.setdefault(r.skill_name, []).append(bots[r.bot_id])
    return out


def unlink_all(session: Session, project_id: int, name: str) -> None:
    ids = [b.id for b in project_bots(session, project_id)]
    for r in session.exec(select(db.BotSkill).where(db.BotSkill.skill_name == name,
                                                    db.BotSkill.bot_id.in_(ids))).all():
        session.delete(r)
    session.commit()


def rename_links(session: Session, project_id: int, name: str, new_name: str) -> None:
    ids = [b.id for b in project_bots(session, project_id)]
    for r in session.exec(select(db.BotSkill).where(db.BotSkill.skill_name == name,
                                                    db.BotSkill.bot_id.in_(ids))).all():
        r.skill_name = new_name
        session.add(r)
    session.commit()


async def bot_skills(session: Session, sandbox, bot: db.Bot) -> list[dict]:
    """The skills this bot has that exist on disk. Empty when the knowledge base cannot be read."""
    try:
        all_skills = await list_skills(sandbox, bot.project_id)
    except SkillError:
        return []
    migrate(session, bot.project_id, [s["name"] for s in all_skills])
    mine = set(linked(session, bot.id))
    return [s for s in all_skills if s["name"] in mine]


# ---------- prompt and tools ------------------------------------------------------------------------------------

MENTION = re.compile(r"@skill:([a-z0-9][a-z0-9-]*)")


def prompt_section(mine: list[dict]) -> str:
    rules = ("## Skills\nSkills are step-by-step instructions of this project, kept in /workspace/knowledge/skills. "
             "Load the full text of a skill with use_skill before you do a task it covers. A multi-step task that "
             "will come back: record it as a skill with skill_manage (it becomes one of yours). A skill that turned "
             "out wrong or incomplete: fix it right away with skill_manage. `@skill:NAME` in a message means: use "
             "that skill.")
    if not mine:
        return rules + "\nYou have no skills yet."
    return rules + "\nYour skills:\n" + "\n".join(f"- {s['name']}: {s['description']}" for s in mine)


async def mentioned(sandbox, project_id: int, text: str, mine: list[dict]) -> str:
    """The full text of the skills named as @skill:NAME in the message that the bot has, for this turn."""
    names = list(dict.fromkeys(MENTION.findall(text or "")))
    if not names:
        return ""
    have = {s["name"] for s in mine}
    parts = []
    for n in names:
        if n not in have:
            parts.append(f"(@skill:{n} gevraagd, maar die skill heb je niet"
                         + (f"; jouw skills: {', '.join(sorted(have))})" if have else ")"))
            continue
        try:
            s = await read_skill(sandbox, project_id, n)
        except SkillError as e:
            parts.append(f"(@skill:{n}: {e})")
            continue
        parts.append(f"### Skill {n} (requested with @skill:{n}; version {s['version'][:12]})\n{s['text']}")
    return "## Skills requested in this message\n" + "\n\n".join(parts)


def _fn(name, description, properties, required):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": required}}}


SKILL_DEFINITIONS = [
    _fn("use_skill", "Load the full text of one of your skills (see ## Skills in your instructions). The answer "
        "includes its version, which skill_manage update/delete needs.",
        {"name": {"type": "string"}}, ["name"]),
    _fn("skill_manage", "Create, update or delete a skill of this project. A skill you create becomes yours; you "
        "may only update or delete skills you have. For update and delete pass the version you got from use_skill: "
        "when someone changed the skill since, the change is refused and you see their change. Write steps that "
        "another bot can follow without this chat; no task progress or logs.",
        {"action": {"type": "string", "enum": ["create", "update", "delete"]},
         "name": {"type": "string", "description": "lowercase letters, digits and -, e.g. deploy-teambots"},
         "description": {"type": "string", "description": "one line: what it does and when to use it"},
         "body": {"type": "string", "description": "the steps (markdown), without frontmatter"},
         "version": {"type": "string", "description": "update/delete: the version from use_skill"}},
        ["action", "name"]),
]
SKILL_TOOLS = {"use_skill", "skill_manage"}


async def execute_skill(ctx, name: str, args: dict) -> Optional[str]:
    if name not in SKILL_TOOLS:
        return None
    from sqlmodel import Session as _Session
    with _Session(db.get_engine()) as session:
        bot = session.get(db.Bot, ctx.bot.id)
        mine = {s["name"]: s for s in await bot_skills(session, ctx.sandbox, bot)}
        try:
            skill = check_name(args.get("name", ""))
            if name == "use_skill":
                if skill not in mine:
                    return (f"fout: skill {skill} heb je niet"
                            + (f"; jouw skills: {', '.join(sorted(mine))}" if mine else "; je hebt nog geen skills"))
                s = await read_skill(ctx.sandbox, ctx.project.id, skill)
                return f"(version {s['version']})\n{s['text']}"
            action = args.get("action")
            author = Author.bot(bot, ctx.requester)
            if action == "create":
                text = compose(skill, args.get("description", ""), args.get("body", ""))
                await write_skill(ctx.sandbox, ctx.project.id, skill, text, None, author, create=True)
                link(session, bot.id, skill)
                return f"skill {skill} gemaakt en aan jou gekoppeld"
            if skill not in mine:
                return f"fout: skill {skill} heb je niet; je mag alleen je eigen skills aanpassen of verwijderen"
            if not args.get("version"):
                return "fout: geef de version mee die je van use_skill kreeg"
            if action == "update":
                current = frontmatter((await read_skill(ctx.sandbox, ctx.project.id, skill))["text"])
                text = compose(skill, args.get("description") or current.get("description", ""),
                               args.get("body", ""))
                if not (args.get("body") or "").strip():
                    return "fout: body (de stappen) is leeg"
                out = await write_skill(ctx.sandbox, ctx.project.id, skill, text, args["version"], author)
                return f"skill {skill} bijgewerkt (version {out['version']})"
            if action == "delete":
                await delete_skill(ctx.sandbox, ctx.project.id, skill, args["version"], author)
                unlink_all(session, ctx.project.id, skill)
                return f"skill {skill} verwijderd"
            return "fout: action is create, update of delete"
        except SkillError as e:
            return f"fout: {e}"
