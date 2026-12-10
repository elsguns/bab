from odoo import Command
from odoo.exceptions import UserError
import traceback
R = []
def log(*a): R.append(' '.join(str(x) for x in a))
def run(code):
    wh = env['stock.warehouse'].search([('code', '=', code)]); co = wh.company_id
    e = env(context=dict(env.context, allowed_company_ids=[co.id], lang='nl_BE'))
    Q = e['stock.quant']
    prods = e['product.product'].search([('is_storable','=',True),('tracking','=','none'),('sale_ok','=','True'),('company_id','in',[False,co.id])], limit=2)
    P, P2 = prods
    for p in prods: Q._update_available_quantity(p, wh.lot_stock_id, 50)
    cust = e['res.partner'].create({'name': 'Testklant'})
    def so(qty=1, prod=P):
        s = e['sale.order'].with_company(co).create({'partner_id': cust.id, 'warehouse_id': wh.id, 'order_line': [Command.create({'product_id': prod.id, 'product_uom_qty': qty})]})
        s.action_confirm(); return s
    def pk(s): return s.picking_ids.filtered(lambda p: p.picking_type_id == wh.pick_type_id)
    def out(s): return s.picking_ids.filtered(lambda p: p.picking_type_id == wh.out_type_id)
    def val(p, qty=None, extra=None):
        p.action_assign()
        for m in p.move_ids:
            if qty is not None:
                m.quantity = qty
            m.picked = True
        if extra:
            e['stock.move'].create({'picking_id': p.id, 'product_id': extra.id, 'product_uom_qty': 0, 'quantity': 1, 'picked': True,
                                    'location_id': p.location_id.id, 'location_dest_id': p.location_dest_id.id, 'name': extra.name})
        res = p.button_validate()
        return res if isinstance(res, dict) else True
    def ret(p, qty, how='action_create_returns'):
        w = e['stock.return.picking'].with_context(active_id=p.id, active_model='stock.picking').create({})
        for l in w.product_return_moves: l.quantity = qty
        a = getattr(w, how)()
        r = e['stock.picking'].browse(a['res_id'])
        return r
    def desc(p): return f"{p.name} [{p.picking_type_id.name}] {p.location_id.complete_name}>{p.location_dest_id.complete_name} {p.state}"
    def free_out(prod=P): return Q._get_available_quantity(prod, wh.wh_output_stock_loc_id)
    def scen(name, fn):
        sp = env.cr.savepoint()
        try:
            log(f'--- {code} {name}'); fn()
        except Exception as ex:
            log('FOUT', type(ex).__name__, str(ex)[:300])
        sp.close(rollback=True)
    def a1():
        s = so(3); p = pk(s); r = val(p, 3); log('pick 3/3 gewijzigd en gevalideerd:', r, desc(p), '| out', desc(out(s)))
    def a2():
        s = so(1); p = pk(s); val(p, 2); o = out(s); o.action_assign()
        log('pick 2 voor vraag 1:', desc(p), '| out', desc(o), 'out reserveert', o.move_ids.quantity, '| vrij in output', free_out())
        r = ret(p, 1); log('retour pick:', desc(r)); val(r); log('na validatie: vrij in output', free_out(), '| out', o.state, o.move_ids.quantity, '| SO geleverd', s.order_line.qty_delivered)
    def a3():
        s = so(3); p = pk(s); r = val(p, 1)
        log('pick 1 van 3:', 'wizard' if isinstance(r, dict) else 'geen wizard', r.get('res_model') if isinstance(r, dict) else '', '| bonnen', ', '.join(desc(x) for x in s.picking_ids))
        if isinstance(r, dict):
            w = e[r['res_model']].with_context(r['context']).create({}); w.process()
            log('na backorder maken:', ', '.join(desc(x) for x in s.picking_ids))
        o = out(s); o.action_assign(); log('out', ', '.join(f"{x.name} {x.state} {x.move_ids.quantity}/{x.move_ids.product_uom_qty}" for x in o))
    def b1():
        s = so(1); p = pk(s); r = val(p, 0, extra=P2)
        if isinstance(r, dict):
            w = e[r['res_model']].with_context(r['context']).create({}); w.process()
        log('pick: fout artikel gescand, juist niet:', ', '.join(desc(x) for x in s.picking_ids), '| vrij P2 in output', free_out(P2))
        r2 = ret(p, 0)
        for l in r2.move_ids: pass
        w = e['stock.return.picking'].with_context(active_id=p.id, active_model='stock.picking').create({})
        log('retourlijnen in venster:', [(l.product_id == P2 and 'fout' or 'juist', l.quantity) for l in w.product_return_moves])
    def b1b():
        s = so(1); p = pk(s); r = val(p, 0, extra=P2)
        if isinstance(r, dict):
            w = e[r['res_model']].with_context(r['context']).create({}); w.process()
        w = e['stock.return.picking'].with_context(active_id=p.id, active_model='stock.picking').create({})
        for l in w.product_return_moves: l.quantity = 1 if l.product_id == P2 else 0
        rr = e['stock.picking'].browse(w.action_create_returns()['res_id'])
        log('retour fout artikel:', desc(rr)); val(rr); log('vrij P2 in output', free_out(P2), '| bonnen', ', '.join(desc(x) for x in s.picking_ids))
    def b2():
        s = so(1); p = pk(s); val(p); o = out(s); val(o)
        rr = ret(o, 1, 'action_create_exchanges')
        log('omruiling:', desc(rr), '| alle bonnen', ', '.join(desc(x) for x in s.picking_ids), '| SO geleverd', s.order_line.qty_delivered)
    def c1():
        s = so(1); p = pk(s); val(p); o = out(s)
        s._action_cancel() if hasattr(s, '_action_cancel') else s.action_cancel()
        log('SO geannuleerd na pick:', s.state, '|', ', '.join(desc(x) for x in s.picking_ids), '| vrij in output', free_out())
        r = ret(p, 1); log('retour pick:', desc(r))
    def c1b():
        s = so(1); p = pk(s); val(p); o = out(s)
        s.order_line.product_uom_qty = 0
        log('SO-aantal op 0 na pick:', ', '.join(desc(x) for x in s.picking_ids))
    def c1c():
        s = so(1); p = pk(s); val(p); o = out(s)
        o.move_ids.product_uom_qty = 0
        log('levering-vraag op 0 na pick:', ', '.join(desc(x) for x in s.picking_ids))
    def c2():
        s = so(1); s._action_cancel(); log('SO geannuleerd voor pick:', ', '.join(desc(x) for x in s.picking_ids))
    def c2b():
        s = so(1); out(s).action_cancel(); log('enkel levering geannuleerd voor pick:', ', '.join(desc(x) for x in s.picking_ids))
    def c2c():
        s = so(1); pk(s).action_cancel(); log('enkel pick geannuleerd:', ', '.join(desc(x) for x in s.picking_ids))
    def d1():
        s = so(2); p = pk(s); val(p); o = out(s); val(o)
        w = e['stock.return.picking'].with_context(active_id=o.id, active_model='stock.picking').create({})
        log('retourvenster: standaardaantal', [l.quantity for l in w.product_return_moves], 'to_refund', [l.to_refund for l in w.product_return_moves])
        for l in w.product_return_moves: l.quantity = 1
        rr = e['stock.picking'].browse(w.action_create_returns()['res_id']); log('klantretour:', desc(rr), 'SO geleverd voor validatie', s.order_line.qty_delivered)
        val(rr); log('na validatie SO geleverd', s.order_line.qty_delivered)
    def d3():
        s = so(1); p = pk(s); val(p); o = out(s); val(o); rr = ret(o, 1); val(rr)
        act = rr.button_scrap(); sc = e['stock.scrap'].with_context(act.get('context', {})).create({'product_id': P.id, 'scrap_qty': 1})
        sc.action_validate(); log('afkeuren op retour:', sc.name, sc.location_id.complete_name, '>', sc.scrap_location_id.complete_name, '| SO geleverd', s.order_line.qty_delivered)
    def e1():
        s1 = so(1); s2 = so(1)
        for s in (s1, s2): val(pk(s))
        o1, o2 = out(s1), out(s2)
        val(o1, 2); o2.do_unreserve(); o2.action_assign()
        log('te veel gescand op levering 1:', o1.state, o1.move_ids.quantity, '| levering 2', o2.state, '| SO1 geleverd', s1.order_line.qty_delivered)
        rr = ret(o1, 1); log('standaard klantretour:', desc(rr))
        rr.location_dest_id = wh.wh_output_stock_loc_id; val(rr); o2.action_assign()
        log('retour naar output:', desc(rr), rr.move_ids.location_dest_id.complete_name, '| levering 2', o2.state, '| SO1 geleverd', s1.order_line.qty_delivered)
    def f1():
        s = so(1); p = pk(s); val(p); o = out(s)
        try:
            e['stock.return.picking'].with_context(active_id=o.id, active_model='stock.picking').create({}); log('retour op niet-gevalideerde levering: KAN')
        except UserError as ex: log('retour op niet-gevalideerde levering: geweigerd:', str(ex)[:80])
    for n, f in [('A1',a1),('A2',a2),('A3',a3),('B1',b1b),('B2',b2),('C1',c1),('C1b',c1b),('C1c',c1c),('C2',c2),('C2b',c2b),('C2c',c2c),('D1',d1),('D3',d3),('E',e1),('F',f1)]:
        scen(n, f)
for c in ('WH', 'VAS'):
    run(c)
env.cr.rollback()
print('\n'.join(R))
