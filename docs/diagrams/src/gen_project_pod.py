import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from drawlib import Diagram
D = Diagram(1200, 570, 'Project-pod (besluit 001)')
D.title('Doelbeeld project-pod (besluit 001) - nog niet gebouwd')
D.zone(20, 50, 820, 500, 'Host (VM, later GPU-node / laptop / AKS) - sandboxd start/stopt de pod als geheel', '#f5f9ff', '#0078d4')
D.zone(40, 90, 780, 330, 'pod tb-p<id> - gedeeld netwerk-namespace, geen nesting', '#fdf1f0', '#b85450')
D.box(60, 130, 230, 150, 'tb-p<id>-net\nTailscale (of Brev)\nNET_ADMIN + /dev/net/tun\nauth key eenmalig, ephemeral\nstate op eigen volume', 'proxy', size=12)
D.box(310, 130, 230, 150, 'tb-p<id>-harness\nagent-loop + bridge naar app\nLLM-keys, app-token\n(open: centraal of per project)', 'app', size=12)
D.box(560, 130, 240, 150, 'tb-p<id>  (agent)\ncap-drop ALL, geen geheimen\nalleen /workspace\ntmux, Claude Code, git worktrees', 'proj', size=12)
D.note(60, 300, 740, 100, 'Afspraken: geen proxy-, metrics- of healthpoorten op de gedeelde localhost; --shields-up, --accept-routes=false;\n'
       'Tailscale-ACL\'s zijn de grens (tag:tb-p<id> alleen naar gekoppelde machines); projecten zien elkaar niet;\n'
       'idle-stop stopt de hele pod; nesten alleen met Sysbox, nooit --privileged.', size=11, color='#b85450')
D.box(60, 450, 250, 70, 'App TeamBots\nmaakt per start een auth key\n(OAuth-client in Key Vault)', 'app', size=12)
D.box(900, 100, 260, 70, 'Tailnet / Brev-mesh', 'ext')
D.box(900, 220, 260, 70, 'GPU-node\nOllama / vLLM', 'ext')
D.box(900, 340, 260, 70, 'Home Assistant\n(gateway, whitelist)', 'ext')
D.edge([(175, 450), (175, 280)], 'auth key (eenmalig)', color='#2d7d2d', lpos=(235, 430))
D.edge([(175, 130), (175, 116), (860, 116), (860, 135), (900, 135)], 'tailscale0 (ACL-grens)', lpos=(600, 116))
D.edge([(1030, 170), (1030, 220)], '')
D.edge([(1100, 170), (1100, 340)], '')
D.save(sys.argv[1])
