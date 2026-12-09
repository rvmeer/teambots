import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is nodig voor de UI-helpertest")
def test_gateway_routing_keeps_local_ids_and_browser_drafts_separate():
    source = (Path(__file__).parents[1] / "app/static/app.js").read_text()
    helpers = source[source.index("function gatewayPath("):source.index("async function api(")]
    draft = source[source.index("const draftKey ="):source.index("function getDraft(")]
    script = """
const assert = require('node:assert/strict');
const S = {config: {gateway:true}, project: {org:'alpha'}};
""" + helpers + draft + """
assert.equal(projectId('alpha:12'), 'alpha:12');
assert.equal(projectId('12'), null);
assert.equal(gatewayPath('/api/projects/beta:12/doc?path=a.md'), '/f/beta/api/projects/12/doc?path=a.md');
assert.equal(gatewayPath('/api/v1/projects/beta:12/status'), '/f/beta/api/v1/projects/12/status');
assert.equal(gatewayPath('/api/chats/7/messages'), '/f/alpha/api/chats/7/messages');
assert.equal(gatewayPath('/api/v1/me/open-items'), '/api/v1/me/open-items');
assert.equal(gatewayPath('/api/projects'), '/api/projects');
assert.equal(gatewayPath('/api/fleet/alpha'), '/api/fleet/alpha');
assert.equal(gatewayPath('/auth/logout'), '/auth/logout');
assert.equal(draftKey(7), 'tb-draft-alpha-7');
S.project.org = 'beta';
assert.equal(gatewayPath('/api/chats/7/messages'), '/f/beta/api/chats/7/messages');
assert.equal(draftKey(7), 'tb-draft-beta-7');
S.config.home = true;
assert.equal(projectId('12'), 12);
assert.equal(projectId('alpha:12'), 'alpha:12');
assert.equal(gatewayPath('/api/federation/access'), '/api/federation/access');
assert.equal(gatewayPath('/api/projects/12'), '/api/projects/12');
assert.equal(gatewayPath('/api/projects/12/events'), '/api/projects/12/events');
assert.equal(gatewayPath('/api/private-instance'), '/api/private-instance');
S.project.org = '';
assert.equal(gatewayPath('/api/chats/7/messages'), '/api/chats/7/messages');
assert.equal(gatewayPath('/api/projects/12/events'), '/api/projects/12/events');
assert.equal(draftKey(7), 'tb-draft-7');
S.config.gateway = false;
assert.equal(projectId('12'), 12);
assert.equal(gatewayPath('/api/chats/7/messages'), '/api/chats/7/messages');
assert.equal(draftKey(7), 'tb-draft-7');
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is nodig voor de UI-helpertest")
def test_home_admin_leaves_remote_context_before_requesting_local_administration():
    source = (Path(__file__).parents[1] / "app/static/app.js").read_text()
    helpers = source[source.index("function gatewayPath("):source.index("async function api(")]
    admin = source[source.index("async function showAdmin("):source.index("async function adminMembers(")]
    script = """
const assert = require('node:assert/strict');
let closed = false;
const S = {config: {gateway:true, home:true}, project: {org:'alpha'},
           me: {id:99}, homeMe: {id:1}, es: {close() {closed = true;}}};
function navStart() {}
function render() {}
async function api(path) {
  assert.equal(gatewayPath(path), '/api/admin/projects');
  assert.equal(S.me.id, 1);
  assert.equal(closed, true);
  throw new Error('stop after request');
}
""" + helpers + admin + """
assert.rejects(showAdmin(), /stop after request/).catch(e => { console.error(e); process.exitCode = 1; });
"""
    subprocess.run(["node", "-e", script], check=True, capture_output=True, text=True)


def test_notification_links_use_gateway_without_changing_auth_callbacks(monkeypatch):
    from app import config
    monkeypatch.setattr(config, "PUBLIC_URL", "https://alpha.example")
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "https://gateway.example")
    monkeypatch.setenv("TEAMBOTS_INSTANCE", "alpha")
    assert config.project_url(1, 2) == "https://gateway.example/?project=alpha:1&chat=2"
    assert config.PUBLIC_URL == "https://alpha.example"
    monkeypatch.setattr(config, "PUBLIC_BASE_URL", "")
    assert config.project_url(1, 2) == "https://alpha.example/?project=1&chat=2"
