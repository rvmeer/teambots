import sys, os
sys.path.insert(0, os.path.dirname(__file__))
from drawlib import Seq
S = Seq('Uitrol', [('dev', 'Persoon / bot', 'person'), ('ado', 'Azure DevOps\n(PR + pipeline)', 'ext'),
    ('acr', 'ACR', 'azure'), ('vm', 'vm-teambots\n(run-command)', 'app'), ('own', 'Owner\n(lokaal)', 'person')],
    'Van PR naar productie (besluit 013)', colw=210)
S.section('1. Pull request')
S.msg('dev', 'ado', 'PR naar main (branch policy: tests verplicht)')
S.msg('ado', 'ado', 'teambots-ci-cd: pytest')
S.msg('ado', 'dev', 'autocomplete: merge als tests slagen')
S.section('2. Na merge op main')
S.msg('ado', 'ado', 'infra/ gelijk aan tag teambots-infra-tree?')
S.msg('ado', 'acr', 'ja: az acr build (app; sandbox/sandboxd alleen als gewijzigd)')
S.msg('ado', 'vm', 'TB_APP_ONLY=1 deploy.sh: caddy reload, compose up', color='#b85450')
S.note('vm', 'browser toont deploy-overlay tot /healthz weer antwoordt', 300)
S.section('3. infra/ gewijzigd')
S.msg('ado', 'dev', 'deploy gestopt (pipeline mag geen rollen uitdelen)', color='#b85450')
S.msg('own', 'vm', './scripts/deploy.sh (Bicep, app-registratie, Key Vault)', color='#b85450')
S.build('Identiteit pipeline: id-teambots-deploy (workload identity federation, Contributor op rg-teambots).').save(sys.argv[1])
