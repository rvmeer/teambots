import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from drawlib import Seq
S = Seq('Beurt van een bot', [
    ('p', 'Persoon\n(browser)', 'person'), ('app', 'app\n(chats API + agent)', 'app'),
    ('r', 'router\n(Decision-1.1)', 'azure'), ('llm', 'AI Foundry\n(model)', 'ext'),
    ('sb', 'sandboxd +\nprojectcomputer', 'sbd'), ('scm', 'DevOps / GitHub', 'ext')],
    'Een beurt: bericht -> bot -> tools -> goedkeuring -> antwoord', colw=200)
S.section('1. Bericht en adressering')
S.msg('p', 'app', 'POST bericht (met of zonder @handle)')
S.msg('app', 'r', 'geen @ en project auto-mention aan: wie bedoeld?', dashed=True)
S.msg('r', 'app', 'kansen per handle (>=0,75 mens / 0,85 bot)', dashed=True)
S.note('app', 'twijfel: keuzebalk "Bedoelde je @...?" alleen voor schrijver', 380)
S.msg('app', 'app', 'beurt in wachtrij (lock per bot per chat)')
S.section('2. Tool-loop (chat-bot) of Claude Code (coding-bot via bridge)')
S.msg('app', 'llm', 'chat + team, rollen, AGENTS.md, tools')
S.msg('llm', 'app', 'tool-aanroep, bijv. run_command')
S.msg('app', 'p', 'goedkeuringskaart (policy default/always)', color='#b85450')
S.msg('p', 'app', 'Een keer / Altijd toestaan / Weigeren', color='#b85450')
S.msg('app', 'sb', 'exec in tmux-sessie bot+chat')
S.msg('sb', 'app', 'uitvoer')
S.msg('app', 'sb', 'scm_push: kortlevende git-worker, token van wie handelt')
S.msg('sb', 'scm', 'git push (token via stdin)', color='#b85450')
S.section('3. Antwoord')
S.msg('llm', 'app', 'eindantwoord (evt. @bot -> nieuwe beurt, max 5 in keten)')
S.msg('app', 'p', 'SSE: bericht, badges voor @persoon')
S.build('Rood: acties die op naam van de aanspreker lopen en goedkeuring kunnen vragen.').save(sys.argv[1])
