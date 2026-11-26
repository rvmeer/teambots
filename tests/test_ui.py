def test_index_served_and_assets(client):
    r = client.get("/")
    assert r.status_code == 200 and "<title>TeamBots</title>" in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/docs.js").status_code == 200 and "docs.js" in r.text
    assert client.get("/static/icon.svg").status_code == 200


def test_invite_link_serves_index(client):
    assert "<title>TeamBots</title>" in client.get("/?invite=abc").text


def test_dev_login_flag_exposed_for_sign_in_screen(client):
    assert client.get("/api/config").json() == {"dev_login": True}


def test_static_files_revalidate_so_a_release_shows_up(client):
    r = client.get("/static/app.js")
    assert r.headers["cache-control"] == "no-cache" and r.headers["etag"]
    assert client.get("/static/app.js", headers={"If-None-Match": r.headers["etag"]}).status_code == 304
