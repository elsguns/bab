# odoo-bin shell -d bab18-20260807 < dit bestand
# 1) bouwt de 54 gestapelde Lonen-boekingen van productie na, 2) voert het herstelplan uit
#    met dezelfde ORM-aanroepen als het productiescript (button_draft, write (2,id), action_post),
# 3) controleert het resultaat.
import json
from collections import Counter
base = '/home/osadmin/OdooProjects/klanten/bab/18.0/$claude/loonboekingen_partena/'
d = json.load(open(base + 'input_klant/20261110_prod_lonen_boekingen.json'))
plan = json.load(open(base + 'output_claude/voor_els/20261110_herstelplan.json'))
env = env(context=dict(env.context, allowed_company_ids=[1, 2, 3], tracking_disable=True))
Acc, Move = env['account.account'], env['account.move']
acc_map = {}
for a in d['accounts']:
    loc = Acc.browse(a['id']).exists()
    acc_map[a['id']] = loc.id if loc else Acc.create({'name': a['name'], 'code': '6299%02d' % (len(acc_map) % 100),
        'account_type': 'expense', 'company_ids': [(6, 0, a['company_ids'])]}).with_company(a['company_ids'][0]).id
lines_by_move = {}
for l in d['lines']:
    lines_by_move.setdefault(l['move_id'][0], []).append(l)
prod2loc_move, prod2loc_line = {}, {}
for mv in d['moves']:
    pl = lines_by_move[mv['id']]
    m = Move.with_company(mv['company_id'][0]).create({'move_type': 'entry', 'journal_id': mv['journal_id'][0], 'date': mv['date'], 'ref': mv['ref'],
        'line_ids': [(0, 0, {'account_id': acc_map[l['account_id'][0]], 'name': l['name'], 'debit': l['debit'], 'credit': l['credit']}) for l in pl]})
    m.action_post()
    assert len(m.line_ids) == len(pl)
    prod2loc_move[mv['id']] = m.id
    for l, ll in zip(pl, m.line_ids.sorted('id')):
        prod2loc_line[l['id']] = ll.id
env.cr.commit()
print('nagebouwd:', len(prod2loc_move), 'boekingen,', len(prod2loc_line), 'lijnen')
# --- herstel, zelfde stappen als op productie ---
names_before = {}
for p in plan:
    m = Move.browse(prod2loc_move[p['move_id']])
    names_before[m.id] = m.name
    drop = [prod2loc_line[i] for i in p['drop']]
    if not drop:
        continue
    m.button_draft()
    m.write({'line_ids': [(2, i) for i in drop]})
    m.action_post()
env.cr.commit()
# --- controle ---
errs, tot = [], Counter()
for p in plan:
    m = Move.browse(prod2loc_move[p['move_id']])
    keep = sorted(prod2loc_line[i] for i in p['keep'])
    if sorted(m.line_ids.ids) != keep: errs.append((m.name, 'lijnen'))
    if m.state != 'posted': errs.append((m.name, m.state))
    if m.name != names_before[m.id]: errs.append((m.name, 'nummer gewijzigd', names_before[m.id]))
    if round(m.amount_total - p['debit_after'], 2): errs.append((m.name, m.amount_total, p['debit_after']))
    if len(m.attachment_ids) != 0 and False: pass
    tot[m.company_id.name] += m.amount_total
print({k: round(v, 2) for k, v in tot.items()}); print('fouten:', errs or 'geen')
