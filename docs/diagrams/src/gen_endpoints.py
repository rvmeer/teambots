"""Overzicht van alle HTTP-endpoints van TeamBots. PNG + drawio uit dezelfde lijst.
Draai met: /tmp/tb-venv/bin/python gen-endpoints.py (Pillow nodig). Alleen ASCII-tekst (default font).
Bron: app/main.py, app/auth.py, app/github_auth.py, app/api/*.py, app/bridge.py, app/sandboxd.py, deploy/Caddyfile."""
from xml.sax.saxutils import escape as _e
from PIL import Image, ImageDraw, ImageFont

def escape(t): return _e(t, {'"': '&quot;'})

import os
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'endpoints')
REV = 'main @ 6351c6c'
W, H = 2340, 1030
LH = 17          # regelhoogte
HEAD = 44        # ruimte voor titel + subtitel in een box

C = {  # fill, stroke
    'ext': ('#fff2cc', '#d6b656'), 'proxy': ('#dae8fc', '#6c8ebf'), 'app': ('#d5e8d4', '#82b366'),
    'grp': ('#ffffff', '#82b366'), 'bridge': ('#e1d5e7', '#9673a6'), 'sbd': ('#ffe6cc', '#d79b00'),
    'proj': ('#f8cecc', '#b85450'), 'frame': ('#f3f9f1', '#82b366'),
}

# (id, x, y, w, titel, subtitel, regels, kleur)  -- hoogte volgt uit het aantal regels
BOXES = []
def box(bid, x, y, w, title, sub, lines, color, h=None):
    h = h or HEAD + len(lines) * LH + 10
    BOXES.append(dict(id=bid, x=x, y=y, w=w, h=h, title=title, sub=sub, lines=lines, color=color))
    return y + h

# links: browser, caddy, drawio
box('browser', 30, 130, 220, 'Browser', 'teamlid, web-UI / PWA', [], 'ext', h=70)
box('caddy', 30, 270, 220, 'caddy :80/:443', 'TLS (Let\'s Encrypt), gzip', [
    '/drawio/*  ->  drawio:8080', 'al het andere  ->  app:8080', '  (SSE: flush_interval -1)',
    '502/503/504: "wordt bijgewerkt"'], 'proxy')
box('drawio', 30, 470, 220, 'drawio :8080', 'jgraph/drawio, zelf gehost', [
    'GET /drawio/?embed=1&proto=json', 'alleen in iframe van de app', '(frame-ancestors \'self\')'], 'proxy')

# midden: de app met groepen endpoints
FX, FY, FW = 350, 115, 1435
CW, G = 340, 15
X1, X2, X3, X4 = FX + 15, FX + 15 + CW + G, FX + 15 + 2 * (CW + G), FX + 15 + 3 * (CW + G)
Y0 = FY + 50

y = box('g_auth', X1, Y0, CW, 'Login & pagina\'s', 'app/auth.py, github_auth.py, main.py', [
    'GET    /auth/login              Entra OIDC', 'GET    /auth/callback', 'POST   /auth/dev-login          alleen dev',
    'POST   /auth/logout', 'GET    /auth/github/login  /callback  (koppelen)', 'GET    /auth/login/{provider}  google, github',
    'GET    /auth/login/{provider}/callback', 'GET    /api/me',
    'GET    /api/config', 'GET    /healthz', 'GET    /novnc/*  (VNC-viewer)', 'GET    /   /sw.js   /manifest.webmanifest', 'GET    /static/*',
    'GET    /p/{id}/c/{cid}/resultaten'], 'grp')
y = box('g_proj', X1, y + G, CW, 'Projecten, leden & uitnodigingen', 'app/api/projects.py', [
    'GET    /api/projects', 'POST   /api/projects', 'GET    /api/projects/{id}', 'PATCH  /api/projects/{id}',
    'GET    /api/projects/{id}/members', 'PATCH  /api/projects/{id}/members/{uid}',
    'DELETE /api/projects/{id}/members/{uid}', 'PUT    /api/projects/{id}/members/{uid}/owner',
    'GET    /api/projects/{id}/invites', 'POST   /api/projects/{id}/invites',
    'DELETE /api/projects/{id}/invites/{inv}', 'POST   /api/invites/{code}/accept'], 'grp')
box('g_docs', X1, y + G, CW, 'Documenten (md-editor)', 'app/api/docs.py', [
    'GET    /api/projects/{id}/docs', 'GET    /api/projects/{id}/doc', 'PUT    /api/projects/{id}/doc   (versie)',
    'GET    /api/projects/{id}/doc-comments', 'POST   /api/projects/{id}/doc-comments',
    'POST   /api/doc-comments/{tid}/replies', 'PATCH  /api/doc-comments/{tid}',
    'POST   /api/doc-snapshots/{sid}/restore', 'POST   /api/projects/{id}/doc/worktree'], 'grp')

y = box('g_chat', X2, Y0, CW, 'Chats, berichten & beurten', 'app/api/chats.py', [
    'GET    /api/projects/{id}/chats', 'POST   /api/projects/{id}/chats', 'PATCH  /api/chats/{cid}',
    'DELETE /api/chats/{cid}', 'POST   /api/chats/{cid}/read', 'POST   /api/chats/{cid}/archive',
    'DELETE /api/chats/{cid}/archive', 'GET    /api/chats/{cid}/messages', 'POST   /api/chats/{cid}/messages',
    'POST   /api/messages/{mid}/mention', 'PUT    /api/projects/{id}/chats/order', 'GET    /api/chats/{cid}/settings',
    'GET/POST /api/chats/{cid}/deliverables', 'PUT/DELETE .../deliverables/{did}', 'GET    .../deliverables/{did}/content',
    'GET    /api/chats/{cid}/turns', 'POST   /api/approvals/{aid}',
    'POST   /api/turns/{tid}/stop'], 'grp')
y = box('g_bots', X2, y + G, CW, 'Bots & modellen', 'app/api/bots.py, models.py', [
    'GET    /api/projects/{id}/bots', 'POST   /api/projects/{id}/bots', 'PATCH  /api/bots/{bid}',
    'PUT    /api/bots/{bid}/push-auto', 'DELETE /api/bots/{bid}', 'GET    /api/models'], 'grp')
y = box('g_events', X2, y + G, CW, 'Live-updates (SSE)', 'app/api/events.py', [
    'GET    /api/projects/{id}/events', '  stream; ping houdt verbinding open'], 'grp')
box('g_ext', X2, y + G, CW, 'Externe API & MCP (assistenten)', 'app/api/v1.py, discovery.py, mcp/*', [
    'GET    /api/v1/...   read-only, 13 routes', '  projects, status, chats, search, tasks,',
    '  pull-requests, me/open-items, ...', 'POST   /mcp   key tbk_... of OAuth tbo_... (GET/DELETE: 405),',
    '       9 tools (8 read, chat_post write)',
    'GET/POST/DELETE /api/me/api-keys  (sessie)', 'GET/DELETE /api/me/oauth-grants  (sessie)',
    'POST   /oauth/register /token /revoke', 'GET/POST /oauth/authorize  (toestemming)',
    'GET    /.well-known/oauth-*', 'GET    /api/v1/openapi.json  /llms.txt  (open)',
    'GET    /.well-known/api-catalog  /robots.txt'], 'grp')

y = box('g_files', X3, Y0, CW, 'Bestanden, afbeeldingen & diagrammen', 'app/api/files.py', [
    'GET    /api/projects/{id}/files', 'POST   /api/projects/{id}/files', 'GET    /api/projects/{id}/files/{name}',
    'DELETE /api/projects/{id}/files/{name}', 'GET    /api/projects/{id}/workspace  (img)',
    'GET    /api/projects/{id}/diagram    (ETag)', 'PUT    /api/projects/{id}/diagram    (If-Match)'], 'grp')
y = box('g_tree', X3, y + G, CW, 'Werkruimte-browser', 'app/api/tree.py', [
    'GET    /api/projects/{id}/tree', 'GET    /api/projects/{id}/tree/file', 'GET    /api/projects/{id}/worktrees'],
    'grp')
y = box('g_scm', X3, y + G, CW, 'Broncode-koppeling (SCM)', 'app/api/scm.py, github_auth.py', [
    'GET    /api/scm/providers', 'GET    /api/scm/github/accounts', 'DELETE /api/scm/github/link',
    'GET    /api/scm/projects', 'PUT    /api/projects/{id}/scm', 'GET    /api/projects/{id}/scm/check', 'GET    /api/projects/{id}/scm/members-check',
    'DELETE /api/projects/{id}/scm'], 'grp')
box('g_admin', X3, y + G, CW, 'Beheer (alleen admins)', 'app/api/admin.py', [
    'GET    /api/admin/projects', 'GET    /api/admin/projects/{id}/members',
    'PUT    /api/admin/projects/{id}/members/{uid}/owner', 'PATCH  /api/admin/projects/{id}',
    'POST   /api/admin/projects/{id}/archive', 'POST   /api/admin/projects/{id}/restore'], 'grp')

y = box('g_sched', X4, Y0, CW, 'Gepland', 'app/api/schedules.py', [
    'GET    /api/projects/{id}/schedules', 'GET    /api/schedules/preview', 'POST   /api/chats/{cid}/schedules',
    'PATCH  /api/schedules/{sid}', 'DELETE /api/schedules/{sid}', 'POST   /api/schedules/{sid}/run'], 'grp')
y = box('g_secr', X4, y + G, CW, 'Projectgeheimen', 'app/api/project_secrets.py', [
    'GET    /api/projects/{id}/secrets', 'PUT    /api/projects/{id}/secrets/{name}',
    'DELETE /api/projects/{id}/secrets/{name}', 'POST   /api/messages/{mid}/secret'], 'grp')
y = box('g_wi', X4, y + G, CW, 'Werkitems & overzicht', 'app/api/chats.py, overview.py', [
    'POST   /api/chats/{cid}/work-items', 'DELETE /api/chats/{cid}/work-items/{item}',
    'POST   /api/projects/{id}/work-item-chat', 'GET    /api/projects/{id}/overview',
    'GET    /api/projects/{id}/overview/scm'], 'grp')
y = box('g_know', X4, y + G, CW, 'Kennisbank, skills & MCP-servers', 'api/knowledge.py, skills.py, mcp_servers.py', [
    'GET    /api/projects/{id}/knowledge', 'GET/PUT/DELETE .../knowledge/file',
    'GET/POST .../skills', 'GET/PUT/DELETE .../skills/{name}', 'POST   .../skills/{name}/rename',
    'GET    .../skills/{name}/history[/{sha}]', 'GET/PUT /api/bots/{bid}/skills',
    'GET    .../mcp-servers', 'PUT/DELETE .../mcp-servers/{name}', 'POST   .../mcp-servers/{name}/refresh',
    'PATCH  .../mcp-servers/{name}/tools/{tool}', 'GET    .../mcp-calls'], 'grp')
y = box('g_pers', X4, y + G, CW, 'SSH-sleutels & Copilot (persoonlijk)', 'api/ssh_keys.py, copilot_login.py', [
    'GET/POST .../ssh-keys', 'DELETE .../ssh-keys/{kid}', 'GET    /api/projects/{id}/copilot',
    'GET    .../copilot/models', 'POST/DELETE .../copilot/{host}/login'], 'grp')
y = box('g_screen', X4, y + G, CW, 'Scherm, computer & spraak', 'app/api/screen.py, voice.py', [
    'GET    /api/projects/{id}/screen', 'POST   /api/projects/{id}/screen', 'POST   /api/projects/{id}/screen/show',
    'WS     /api/projects/{id}/screen/ws', 'GET    /api/projects/{id}/computer',
    'POST   /api/projects/{id}/computer/restart', 'WS     /api/chats/{cid}/voice/ws  (beta)'], 'grp')

FH = max(b['y'] + b['h'] for b in BOXES if b['id'].startswith('g_')) + 15 - FY
H = max(H, FY + FH + 40)
BOXES.insert(0, dict(id='app', x=FX, y=FY, w=FW, h=FH, title='app :8080  (FastAPI)',
                     sub='/api/* vraagt een sessie (behalve openapi.json); projectroutes controleren lidmaatschap',
                     lines=[], color='frame'))

# rechts: bridge, sandboxd, projectcontainers
RX, RW = 1905, 390
box('bridge', RX, 130, RW, 'bridge :8091  (in het app-proces)', 'alleen vanuit tb-sandbox; token per beurt', [
    'POST   /anthropic/v1/messages   proxy naar Claude', '         (AI Foundry, managed identity)',
    'POST   /openai/v1/chat/completions  /responses  (OpenCode)',
    'POST   /copilot/permission      toestemming Copilot CLI',
    'POST   /opencode/permission     toestemming OpenCode',
    'POST   /mcp   approve, browser_*, screen, drawio_render,', '         list/read/post_chat, request_secret, schedule_*,', '         scm_*, link_work_item, work_item_note/_report'], 'bridge')
box('sbd', RX, 340, RW, 'sandboxd  (Unix-socket)', 'enige met Docker-socket; app/sandboxd.py', [
    'GET    /health', 'POST   /ensure        container starten', 'POST   /memory', 'POST   /stop',
    'POST   /interrupt', 'POST   /exec_session  tmux-sessie per bot', 'POST   /run', 'POST   /git           git-worker',
    'POST   /read', 'POST   /write', 'POST   /list', 'POST   /delete', 'POST   /outdated      oud image?', 'WS     /vnc/{id}      scherm (VNC)'], 'sbd')
box('proj', RX, 720, RW, 'Projectcomputers tb-p<id>', 'netwerk tb-sandbox, /workspace', [
    'coding-agent (Claude Code, OpenCode) praat met de bridge', 'persoonlijke computer tb-p<id>-u<persoon>: Copilot CLI'], 'proj')

B = {b['id']: b for b in BOXES}
def bot(i): b = B[i]; return b['y'] + b['h']
# (van, naar, label, (x1,y1,x2,y2) voor PNG, drawio exit/entry)
EDGES = [
    ('browser', 'caddy', 'HTTPS', (140, bot('browser'), 140, B['caddy']['y']), (0.5, 1, 0.5, 0)),
    ('caddy', 'drawio', '/drawio/*', (140, bot('caddy'), 140, B['drawio']['y']), (0.5, 1, 0.5, 0)),
    ('caddy', 'app', '/api, /auth, /', (250, 330, FX, 330), (1, 0.4, 0, 0.29)),
    ('app', 'sbd', 'Unix-socket', (FX + FW, 470, RX, 470), (1, 0.48, 0, 0.42)),
    ('sbd', 'proj', 'docker exec', (RX + RW // 2, bot('sbd'), RX + RW // 2, B['proj']['y']), (0.5, 1, 0.5, 0)),
    ('proj', 'bridge', 'tb-sandbox', (RX + RW, B['proj']['y'] + 35, RX + RW, B['bridge']['y'] + 60), (1, 0.5, 1, 0.6)),
    ('app', 'bridge', 'zelfde proces', (FX + FW, 180, RX, 180), (1, 0.09, 0, 0.35)),
]

# ---------- PNG ----------
img = Image.new('RGB', (W, H), 'white')
d = ImageDraw.Draw(img)
font = lambda s: ImageFont.load_default(size=s)
F_T, F_S, F_B, F_L = font(26), font(13), font(15), font(12)
d.text((30, 25), 'TeamBots: alle HTTP-endpoints', font=F_T, fill='#222')
d.text((30, 62), 'Bron: app/main.py, auth.py, github_auth.py, api/*.py, mcp/*, bridge.py, sandboxd.py, deploy/Caddyfile (' + REV + ')',
       font=F_S, fill='#555')

for b in BOXES:
    fill, stroke = C[b['color']]
    x, y, w, h = b['x'], b['y'], b['w'], b['h']
    d.rounded_rectangle((x, y, x + w, y + h), 8, fill=fill, outline=stroke, width=2)
    d.text((x + 10, y + 8), b['title'], font=F_B, fill='#111')
    d.text((x + 10, y + 27), b['sub'], font=F_L, fill='#555')
    for i, line in enumerate(b['lines']):
        d.text((x + 10, y + HEAD + i * LH), line, font=F_L, fill='#222')

def head(x1, y1, x2, y2):
    import math
    a = math.atan2(y2 - y1, x2 - x1)
    pts = [(x2, y2), (x2 - 10 * math.cos(a - 0.4), y2 - 10 * math.sin(a - 0.4)),
           (x2 - 10 * math.cos(a + 0.4), y2 - 10 * math.sin(a + 0.4))]
    d.polygon(pts, fill='#333')

for src, dst, label, (x1, y1, x2, y2), _ in EDGES:
    if src == 'proj':
        xo = x1 + 18
        d.line((x1, y1, xo, y1, xo, y2, x2 + 1, y2), fill='#333', width=2, joint='curve')
        head(xo, y2, x2, y2)
        tw = d.textlength(label, font=F_L)
        d.rectangle((xo - tw - 6, 640, xo - 3, 656), fill='white')
        d.text((xo - tw - 4, 641), label, font=F_L, fill='#333')
        continue
    d.line((x1, y1, x2, y2), fill='#333', width=2)
    head(x1, y1, x2, y2)
    tw = d.textlength(label, font=F_L)
    if x1 == x2:
        d.text((x1 + 8 if src != 'proj' else x1 - tw - 8, (y1 + y2) / 2 - 7), label, font=F_L, fill='#333')
    else:
        d.text(((x1 + x2) / 2 - tw / 2, y1 - 18), label, font=F_L, fill='#333')

img.save(OUT + '.png')

# ---------- drawio ----------
cells = []
for b in BOXES:
    fill, stroke = C[b['color']]
    body = ''.join('<br>' + escape(l).replace(' ', '&nbsp;') for l in b['lines'])
    val = f'<b>{escape(b["title"])}</b><br><font color="#555555" style="font-size:11px">{escape(b["sub"])}</font>' \
          f'<font face="Courier New" style="font-size:11px">{body}</font>'
    style = (f'rounded=1;arcSize=4;whiteSpace=wrap;html=1;align=left;verticalAlign=top;spacingLeft=8;spacingTop=4;'
             f'fillColor={fill};strokeColor={stroke};strokeWidth=2;fontSize=13;')
    cells.append(f'<mxCell id="{b["id"]}" value="{escape(val)}" style="{style}" vertex="1" parent="1">'
                 f'<mxGeometry x="{b["x"]}" y="{b["y"]}" width="{b["w"]}" height="{b["h"]}" as="geometry"/></mxCell>')
for i, (src, dst, label, _, (ex, ey, nx, ny)) in enumerate(EDGES):
    style = (f'edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;endArrow=block;strokeWidth=2;fontSize=11;'
             f'exitX={ex};exitY={ey};entryX={nx};entryY={ny};labelBackgroundColor=#ffffff;')
    cells.append(f'<mxCell id="e{i}" value="{escape(label)}" style="{style}" edge="1" parent="1" source="{src}" '
                 f'target="{dst}"><mxGeometry relative="1" as="geometry"/></mxCell>')
cells.append('<mxCell id="title" value="&lt;b style=&quot;font-size:22px&quot;&gt;TeamBots: alle HTTP-endpoints&lt;/b&gt;'
             f'&lt;br&gt;&lt;font color=&quot;#555555&quot;&gt;Bron: app/main.py, auth.py, github_auth.py, api/*.py, '
             f'bridge.py, sandboxd.py, deploy/Caddyfile ({REV})&lt;/font&gt;" '
             'style="text;html=1;align=left;verticalAlign=top;" vertex="1" parent="1">'
             '<mxGeometry x="30" y="20" width="1200" height="60" as="geometry"/></mxCell>')
xml = ('<mxfile host="teambots"><diagram id="endpoints" name="Endpoints"><mxGraphModel dx="1960" dy="870" grid="1" '
       'gridSize="10" page="1" pageWidth="1960" pageHeight="870"><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
       + ''.join(cells) + '</root></mxGraphModel></diagram></mxfile>')
open(OUT + '.drawio', 'w').write(xml)
print('ok', OUT)
