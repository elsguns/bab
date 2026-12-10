import json, sys
PRE = ("window.rpc=window.rpc||((model,method,args,kwargs={},co=1)=>fetch('/web/dataset/call_kw/'+model+'/'+method,{method:'POST',headers:{'Content-Type':'application/json'},"
       "body:JSON.stringify({jsonrpc:'2.0',params:{model,method,args,kwargs:{...kwargs,context:{lang:'nl_BE',allowed_company_ids:[co],...(kwargs.context||{})}}}})})"
       ".then(r=>r.json()).then(r=>{if(r.error)throw new Error(r.error.data.message);return r.result}));"
       "window.openRec=(model,id)=>odoo.__WOWL_DEBUG__.root.env.services.action.doAction({type:'ir.actions.act_window',res_model:model,res_id:id,views:[[false,'form']]},{clearBreadcrumbs:true});"
       "window.pickOf=async(so,code)=>{const p=await rpc('stock.picking','search_read',[[['sale_id.name','=',so],['picking_type_id.sequence_code','=',code]]],{fields:['id','name','state'],order:'id desc'});return p;};")
def js(code): return {"js": PRE + code}
def open_pick(so, code, idx=0): return [js(f"(async()=>{{const p=await pickOf('{so}','{code}'); await openRec('stock.picking',p[{idx}].id); return p.map(x=>x.name+':'+x.state).join(',')}})()"), {"waitfor": ".o_form_view .o_form_sheet"}, {"wait": 1.5}]
def open_so(so): return [js(f"(async()=>{{const s=await rpc('sale.order','search_read',[[['name','=','{so}']]],{{fields:['id']}}); await openRec('sale.order',s[0].id);}})()"), {"waitfor": ".o_form_view .o_form_sheet"}, {"wait": 1.5}]
