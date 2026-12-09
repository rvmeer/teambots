import sys
sys.path.insert(0, __import__('os').path.dirname(__file__))
from drawlib import Diagram

OUT = sys.argv[1]
D = Diagram(1640, 1010, 'TeamBots architectuur')
D.title('TeamBots - architectuur (main @ 6351c6c)')

# Azure
D.zone(240, 50, 1010, 920, 'Azure - rg-teambots (westeurope)', '#f5f9ff', '#0078d4')
D.zone(265, 90, 690, 860, 'VM vm-teambots (D4as_v5, Ubuntu 24.04) - docker compose', '#ffffff', '#6c8ebf')
D.box(20, 140, 180, 70, 'Teamleden\n(browser / PWA)', 'person')
D.box(20, 260, 180, 70, 'Assistenten (Grok e.d.)\nMCP: key of OAuth', 'person')

D.zone(285, 125, 650, 95, 'netwerk tb-app (172.31/16)', '#fafafa', '#999999')
D.box(300, 150, 200, 55, 'caddy :80/:443\nTLS (Let\'s Encrypt), gzip', 'proxy')
D.box(720, 150, 200, 55, 'drawio\njgraph/drawio (zelf gehost)', 'proxy')

D.box(300, 250, 620, 150,
      'app (FastAPI, Python 3.12) :8080\n'
      'web-UI + SSE  |  projecten, chats, bots, mensen  |  goedkeuringen\n'
      'agent-loop (chat-bots)  |  coding-runner (coding-bots)  |  auto-mention router\n'
      'tools: shell, bestanden, browser/scherm, chats, schedule_*, scm_*  |  skills, MCP-client\n'
      'planner, werkitem-sync, PR-watch, kennisbank-sync, resultaten per chat\n'
      'bridge :8091 (alleen tb-sandbox): Foundry-proxy + MCP  |  /copilot/permission', 'app')
D.box(720, 425, 200, 55, 'SQLite\n/datadisk/teambots/data', 'store')
D.box(300, 420, 280, 70, 'sandboxd\nenige met Docker-socket\ngeen netwerk, Unix-socket', 'sbd')

D.zone(285, 530, 650, 400, 'netwerk tb-sandbox (172.30/16) - afgeschermd met iptables', '#fdf1f0', '#b85450')
D.zone(305, 570, 390, 230, 'tb-p<id>  projectcomputer (1 per project)', '#ffffff', '#b85450')
D.box(320, 610, 170, 110, 'chat-bot:\ntmux-sessie\nper bot per chat\n(run_command)', 'proj', size=12)
D.box(505, 610, 170, 110, 'coding-bot:\nClaude Code of\nOpenCode (Foundry)\ngit worktree per chat', 'proj', size=12)
D.note(315, 730, 370, 60, 'volume /workspace (repos/, work/chat-<id>/, uploads/, knowledge/)\nuser bot, cap-drop ALL, 2-8 GB, stopt na 120 min stilte; SSH voor VS Code;\nimage standaard of uit devcontainer.json (ACR Tasks)', size=11)
D.box(720, 585, 195, 135, 'git-worker\nkortlevend (docker run --rm)\nclone / fetch / push\ntoken via stdin\ngeen hooks of config', 'proj', size=12)
D.box(720, 730, 195, 70, 'persoonlijke computer\ntb-p<id>-u<persoon>\nCopilot CLI, eigen login', 'proj', size=12)
D.note(305, 820, 620, 100,
       'Geen verkeer tussen projectcontainers, geen Azure-metadata (managed identity),\n'
       'geen toegang tot tb-app, VNet of de VM - behalve de bridge (tcp/8091).\n'
       'Het DevOps/GitHub-token komt nooit in de projectcomputer.', size=11, color='#b85450')

# Azure resources
D.box(1000, 110, 225, 60, 'Key Vault\nadmins, secrets, GitHub App', 'azure', size=12)
D.box(1000, 200, 225, 55, 'Container Registry\napp, sandbox, devcontainer-images', 'azure', size=12)
D.box(1000, 285, 225, 60, 'Application Insights + Log\nAnalytics (OTel, gepland)', 'azure', size=12)
D.box(1000, 375, 225, 55, 'Recovery Services\nVM-backup (dagelijks)', 'azure', size=12)
D.box(1000, 460, 225, 55, 'Managed identities\nVM + id-teambots-deploy', 'azure', size=12)

# External
D.box(1300, 70, 320, 70, 'Entra ID (ICT-tenant), Google, GitHub\nOIDC-login; Entra: gedelegeerd DevOps-token', 'ext', size=12)
D.box(1300, 190, 320, 90, 'AI Foundry tandi-openai (swedencentral)\nOpenAI / Sol / Claude, gpt-live-1 (spraak)\nrouter-decision (Microsoft-Decision-1.1)', 'ext', size=12)
D.box(1300, 560, 320, 70, 'Azure DevOps (ictnv)\nREST + git  |  pipeline teambots-ci-cd\nrepo teambots-knowledge (branch per project)', 'ext', size=12)
D.box(1300, 680, 320, 70, 'GitHub\nREST + git via GitHub App (per persoon)\nCopilot CLI + GitHub Models (eigen account)', 'ext', size=12)

E = D.edge
E([(200, 175), (300, 175)], 'HTTPS')
E([(200, 295), (240, 295), (240, 190), (300, 190)], '/mcp', lpos=(240, 245))
E([(500, 178), (720, 178)], '/drawio/*', lpos=(610, 178))
E([(400, 205), (400, 250)], '/*  + SSE', lpos=(400, 228))
E([(820, 400), (820, 425)], 'SQLModel', lpos=(860, 405))
E([(400, 390), (400, 420)], 'Unix-socket', lpos=(450, 405))
E([(400, 490), (400, 610)], 'start / exec', lpos=(400, 510))
E([(560, 490), (560, 520), (815, 520), (815, 590)], 'start per git-actie', lpos=(690, 520))
E([(640, 610), (640, 560), (700, 560), (700, 390)], 'bridge\n(token per beurt)', color='#2d7d2d', lpos=(700, 503))
E([(915, 650), (1270, 650), (1270, 595), (1300, 595)], 'git (token van wie handelt)', color='#b85450', lpos=(1100, 650))
E([(915, 700), (1300, 700), (1300, 715)], '', color='#b85450', arrow=False)
E([(1290, 715), (1300, 715)], '', color='#b85450')
E([(920, 330), (960, 330), (960, 545), (1285, 545), (1285, 580), (1300, 580)], 'REST namens aanspreker', lpos=(1130, 545))
E([(920, 300), (975, 300), (975, 185), (1270, 185), (1270, 235), (1300, 235)], 'modellen (managed identity)', lpos=(1110, 185))
E([(920, 270), (985, 270), (985, 140), (1000, 140)], '', lpos=None)
E([(920, 260), (990, 260), (990, 315), (1000, 315)], '')
E([(920, 255), (950, 255), (950, 60), (1460, 60), (1460, 70)], 'OIDC', lpos=(1200, 60))
E([(1000, 228), (955, 228)], 'pull')
E([(1000, 402), (955, 402)], 'backup')
D.note(20, 975, 1500, 25, 'Groen: bridge-verkeer vanuit de projectcomputer.  Rood: git met het token van wie handelt.  Grijs gestreept: nog niet op main.', size=11, color='#888888')
D.save(OUT)
