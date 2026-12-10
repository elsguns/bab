"""Bouwt per boeking het herstelplan: welke lijnen blijven (= regels uit de eigen SODA-xml), welke weg.
Invoer: JSON-momentopname van productie. Uitvoer: plan-JSON met per move de te wissen line-id's."""
import json, base64, sys
from collections import Counter
from lxml import etree
src, out = sys.argv[1], sys.argv[2]
d = json.load(open(src))
acc = {a['id']: a for a in d['accounts']}
mapping = {(m['company_id'][0], m['code']): m['account_id'] and m['account_id'][0] for m in d['maps']}
att_by_move = {a['res_id']: a for a in d['atts']}
lines_by_move = {}
for l in d['lines']:
    lines_by_move.setdefault(l['move_id'][0], []).append(l)
key = lambda acc_id, name, debit, credit: (acc_id, name, round(debit, 2), round(credit, 2))
plan, problems, tot = [], [], {}
for mv in d['moves']:
    comp = mv['company_id'][0]
    x = etree.fromstring(base64.b64decode(att_by_move[mv['id']]['datas']))
    expected = Counter()
    for e in x.findall('.//Accounting'):
        code = e.findtext('./Account')
        acc_id = mapping.get((comp, code))
        if not acc_id:
            problems.append((mv['name'], 'geen mapping', code))
        expected[key(acc_id, e.findtext('./Label'), float(e.findtext('./Amount/Debit')), float(e.findtext('./Amount/Credit')))] += 1
    want = expected.copy()
    keep, drop = [], []
    # eigen lijnen staan achteraan (laatst toegevoegd): van achter naar voor matchen
    for l in reversed(lines_by_move[mv['id']]):
        k = key(l['account_id'][0], l['name'], l['debit'], l['credit'])
        if want[k] > 0:
            want[k] -= 1; keep.append(l['id'])
        else:
            drop.append(l['id'])
    if +want:
        problems.append((mv['name'], 'xml-regels niet gevonden', dict(+want)))
    kd = sum(l['debit'] for l in lines_by_move[mv['id']] if l['id'] in set(keep))
    kc = sum(l['credit'] for l in lines_by_move[mv['id']] if l['id'] in set(keep))
    if round(kd - kc, 2):
        problems.append((mv['name'], 'blijvend deel niet in evenwicht', kd - kc))
    t = tot.setdefault(mv['company_id'][1], {'boekingen': 0, 'lijnen_nu': 0, 'blijven': 0, 'weg': 0, 'debet_nu': 0, 'debet_na': 0})
    t['boekingen'] += 1; t['lijnen_nu'] += len(lines_by_move[mv['id']]); t['blijven'] += len(keep); t['weg'] += len(drop)
    t['debet_nu'] += mv['amount_total']; t['debet_na'] += kd
    plan.append({'move_id': mv['id'], 'name': mv['name'], 'ref': mv['ref'], 'company_id': comp,
                 'keep': sorted(keep), 'drop': sorted(drop), 'debit_after': round(kd, 2)})
for t in tot.values():
    t['debet_nu'] = round(t['debet_nu'], 2); t['debet_na'] = round(t['debet_na'], 2)
json.dump(plan, open(out, 'w'), indent=1)
print(json.dumps(tot, indent=1)); print('problemen:', problems or 'geen')
