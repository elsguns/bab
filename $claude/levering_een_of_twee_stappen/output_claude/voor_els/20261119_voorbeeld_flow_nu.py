import json
from unittest.mock import patch
OUT='/tmp/claude-1001/-home-osadmin-OdooProjects-klanten-bab-18-0/e6c00f2c-bd2b-407a-b099-23ece13c9781/scratchpad/vb/'
env = env(context=dict(env.context, allowed_company_ids=[2], lang='nl_BE', tracking_disable=True))
env = env(user=env.ref('base.user_admin').id)
Rep = type(env['report.bab_stock_delivery.report_deliveryslip_matrix'])
orig = Rep._get_report_values
def noguard(self, docids, data=None):
    p = self.env['stock.picking'].browse(docids)
    return {'doc_ids': docids, 'doc_model': 'stock.picking', 'docs': p, 'data': data}
report = env.ref('bab_stock_delivery.action_report_delivery_matrix')
def pdf(picks, name, guard=True):
    if guard:
        content, _ = report._render_qweb_pdf(report.report_name, picks.ids)
    else:
        with patch.object(Rep, '_get_report_values', noguard):
            content, _ = report._render_qweb_pdf(report.report_name, picks.ids)
    open(OUT+name+'.pdf','wb').write(content)
log = {}
def state(tag, so):
    rows=[]
    for p in (so.picking_ids | so._get_purchase_orders().picking_ids).sorted('id'):
        rows.append([p.name, p.picking_type_id.name, p.state, sum(p.move_ids.mapped('product_uom_qty')), sum(p.move_ids.mapped('quantity'))])
    log[tag]=rows
P = env['res.partner']
cust = P.create({'name': 'Voorbeeldklant C', 'company_id': False, 'country_id': env.ref('base.be').id})
dlv = P.create({'name': 'Magazijnadres', 'type': 'delivery', 'parent_id': cust.id, 'stock_location': 200, 'country_id': env.ref('base.be').id})
tmpl = env['product.template'].browse(38687)
if not tmpl.seller_ids:
    tmpl.route_ids = [(4,1),(4,5)]
    tmpl.seller_ids = [(0,0,{'partner_id':5354,'price':5,'company_id':2})]
var = {v.product_template_attribute_value_ids.filtered(lambda a: len(a.attribute_line_id.value_ids)>1).name: v for v in tmpl.product_variant_ids}
log['variants']=list(var)
qty = {'92/98':2,'104/110':4,'116/122':2,'128/134':2}
so = env['sale.order'].create({'partner_id': cust.id, 'partner_shipping_id': dlv.id, 'company_id': 2,
    'order_line': [(0,0,{'product_id': var[k].id, 'product_uom_qty': q}) for k,q in qty.items()]})
so.action_confirm()
po = so._get_purchase_orders()
log['po']=po.mapped('name')
po.button_confirm()
state('1_na_bevestigen', so)
pick = so.picking_ids.filtered(lambda p: p.picking_type_id == p.picking_type_id.warehouse_id.pick_type_id)
receipt = po.picking_ids
# Ontvangst 1: van elke regel de helft (M blauw 2 van 4, rest volledig behalve L blauw 0)
first = {'92/98':2,'104/110':2,'116/122':0,'128/134':2}
for m in receipt.move_ids:
    k=[k for k,v in var.items() if v==m.product_id][0]
    m.quantity = first[k]
    m.picked = True
receipt.with_context(skip_backorder=False).button_validate()
bo_wiz = env['stock.backorder.confirmation'].with_context(button_validate_picking_ids=receipt.ids).create({'pick_ids':[(4,receipt.id)]})
bo_wiz.process()
state('2_na_ontvangst_1', so)
pdf(pick, 'B_open_pick_na_ontvangst_1', guard=False)
# Huidige flow: pick valideren voor wat er is
for m in pick.move_ids: m.picked = True
res = pick.button_validate()
if isinstance(res, dict) and res.get('res_model')=='stock.backorder.confirmation':
    env['stock.backorder.confirmation'].with_context(res['context']).create({'pick_ids':[(4,pick.id)]}).process()
state('3_na_pick_1', so)
pdf(pick, 'A_pick1_gereed')
bo_pick = so.picking_ids.filtered(lambda p: p.backorder_id == pick)
receipt2 = po.picking_ids - receipt
for m in receipt2.move_ids:
    m.quantity = m.product_uom_qty; m.picked=True
receipt2.button_validate()
state('4_na_ontvangst_2', so)
pdf(bo_pick, 'A_pick2_open_geweigerd_check', guard=False)
for m in bo_pick.move_ids: m.picked=True
bo_pick.button_validate()
state('5_na_pick_2', so)
pdf(bo_pick, 'A_pick2_gereed')
log['names']={'so':so.name,'pick':pick.name,'bo_pick':bo_pick.name,'receipt':receipt.name,'receipt2':receipt2.name}
try:
    report._render_qweb_pdf(report.report_name, so.picking_ids.filtered(lambda p:p.state!='done').ids or so.picking_ids.ids[-1:])
except Exception as e:
    log['guard']=str(e)
env.cr.commit()
open(OUT+'log.json','w').write(json.dumps(log, indent=1, default=str))
