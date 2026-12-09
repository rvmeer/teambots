from sqlmodel import select

from app import db
from app.secrets import decrypt, encrypt, get_secret


def test_models_roundtrip():
    with db.Session(db.get_engine()) as s:
        u = db.User(oid="o1", tid="t1", email="a@ict.nl", name="A")
        s.add(u); s.commit(); s.refresh(u)
        p = db.Project(name="P", owner_id=u.id)
        s.add(p); s.commit(); s.refresh(p)
        s.add(db.Membership(project_id=p.id, user_id=u.id, role="owner"))
        b = db.Bot(project_id=p.id, name="Dev", handle="dev", model="gpt-4o")
        c = db.Chat(project_id=p.id, name="algemeen")
        s.add(b); s.add(c); s.commit(); s.refresh(b); s.refresh(c)
        s.add(db.Message(chat_id=c.id, author_user_id=u.id, kind="text", content="hoi"))
        s.commit()
    with db.Session(db.get_engine()) as s:
        bot = s.exec(select(db.Bot)).one()
        assert bot.scm_enabled is False and bot.auto_approve is False
        assert s.exec(select(db.Membership)).one().role == "owner"
        assert s.exec(select(db.Message)).one().content == "hoi"


def test_secret_env_fallback(monkeypatch):
    monkeypatch.setenv("TB_SECRET_TEAMBOTS_ADMINS", "a@x.nl")
    assert get_secret("teambots-admins") == "a@x.nl"
    assert decrypt(encrypt("geheim")) == "geheim"
    assert encrypt("geheim") != "geheim"


def test_init_db_gives_projects_without_owner_membership_their_creator_as_owner():
    """Ownership moved from Project.owner_id to Membership.role; old data without an owner membership is fixed."""
    with db.Session(db.get_engine()) as s:
        a = db.User(oid="o1", tid="t", email="a@ict.nl"); b = db.User(oid="o2", tid="t", email="b@ict.nl")
        s.add(a); s.add(b); s.commit(); s.refresh(a); s.refresh(b)
        old = db.Project(name="oud", owner_id=a.id); ok = db.Project(name="goed", owner_id=a.id)
        s.add(old); s.add(ok); s.commit(); s.refresh(old); s.refresh(ok)
        s.add(db.Membership(project_id=old.id, user_id=a.id, role="member"))
        s.add(db.Membership(project_id=old.id, user_id=b.id, role="member"))
        s.add(db.Membership(project_id=ok.id, user_id=a.id, role="member"))  # creator, demoted later
        s.add(db.Membership(project_id=ok.id, user_id=b.id, role="owner"))
        s.commit()
        ids = (old.id, ok.id, a.id)
    db.init_db()
    db.init_db()  # runs at every start
    with db.Session(db.get_engine()) as s:
        roles = {(m.project_id, m.user_id): m.role for m in s.exec(select(db.Membership)).all()}
    old_id, ok_id, a_id = ids
    assert roles[(old_id, a_id)] == "owner"
    assert [r for (pid, _), r in roles.items() if pid == old_id].count("owner") == 1
    assert roles[(ok_id, a_id)] == "member"
