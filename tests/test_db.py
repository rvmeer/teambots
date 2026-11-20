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
