"""Desktop Odoo session with numbered red marks in headless Chrome: odoo_shots.py OUTDIR STEPSFILE
Steps (json list): {"login": [db, login, pwd]} | {"nav": url} | {"waitfor": css} | {"js": code}
| {"tap": css, "text": optional inner text filter} | {"wait": s} | {"shot": name, "clip": css optional} | {"log": js}"""
import base64, json, os, subprocess, sys, time, urllib.request
import websocket

PORT = 9335
BASE = os.environ.get("BASE", "http://localhost:8069")
HIDE = "#oe_neutralize_banner, #oe_neutralize_ribbon, .o_notification_manager {display:none !important}"
MARK_JS = """(()=>{const R=x=>{let r=x.getBoundingClientRect(); if(r.width>0) return r; const c=[...x.children].map(k=>k.getBoundingClientRect()).filter(k=>k.width>0); if(!c.length) return r; const l=Math.min(...c.map(k=>k.left)),t=Math.min(...c.map(k=>k.top)),rr=Math.max(...c.map(k=>k.right)),b=Math.max(...c.map(k=>k.bottom)); return {x:l,y:t,width:rr-l,height:b-t};};
const e=[...document.querySelectorAll(%s)].filter(x=>!%s||x.innerText.includes(%s)).filter(x=>R(x).width>0)[%d]; if(!e) return 'NIET GEVONDEN';
const r=R(e); const x=r.x+scrollX-5, y=r.y+scrollY-5;
const b=document.createElement('div'); b.className='cla-mark';
b.style.cssText='position:absolute;z-index:99999;pointer-events:none;border:3px solid #d0021b;border-radius:6px;left:'+x+'px;top:'+y+'px;width:'+(r.width+10)+'px;height:'+(r.height+10)+'px';
const l=document.createElement('div'); l.className='cla-mark'; l.textContent=%s;
l.style.cssText='position:absolute;z-index:100000;background:#d0021b;color:#fff;font:bold 13px/1 sans-serif;padding:4px 7px;border-radius:11px;white-space:nowrap;left:'+(x+r.width-6)+'px;top:'+Math.max(0,y-12)+'px';
document.body.appendChild(b); document.body.appendChild(l); return [Math.round(x),Math.round(y)];})()"""
outdir, steps = sys.argv[1], json.load(open(sys.argv[2]))
os.makedirs(outdir, exist_ok=True)
prof = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), ".chromeprof")
chrome = subprocess.Popen(["google-chrome", "--headless=new", "--disable-gpu", "--hide-scrollbars",
    f"--remote-debugging-port={PORT}", "--user-data-dir=" + prof, "about:blank"],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(50):
        try:
            tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/json")); break
        except Exception:
            time.sleep(.2)
    ws = websocket.create_connection([t for t in tabs if t["type"] == "page"][0]["webSocketDebuggerUrl"], suppress_origin=True)
    n = [0]

    def cmd(method, **params):
        n[0] += 1
        ws.send(json.dumps({"id": n[0], "method": method, "params": params}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") == n[0]:
                return msg.get("result", {})
            if msg.get("method") == "Runtime.exceptionThrown":
                print("EXC", json.dumps(msg["params"]["exceptionDetails"])[:800])

    def ev(expr):
        r = cmd("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)
        if r.get("exceptionDetails"):
            print("JSERR", r["exceptionDetails"].get("exception", {}).get("description", "")[:800])
        return r.get("result", {}).get("value")

    def waitfor(css, timeout=40):
        for _ in range(timeout * 4):
            if ev("!!document.querySelector(%s)" % json.dumps(css)):
                time.sleep(.6); return True
            time.sleep(.25)
        print("TIMEOUT", css); return False

    def style():
        ev("var s=document.createElement('style');s.textContent=%s;document.head.appendChild(s);" % json.dumps(HIDE))

    cmd("Page.enable"); cmd("Runtime.enable")
    cmd("Emulation.setDeviceMetricsOverride", width=int(os.environ.get("VW", 1400)), height=int(os.environ.get("VH", 900)), deviceScaleFactor=1, mobile=False)
    for s in steps:
        if "login" in s:
            db, login, pwd = s["login"]
            cmd("Page.navigate", url=BASE + "/web/login"); time.sleep(3)
            print("login", ev("fetch('/web/session/authenticate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',params:{db:%s,login:%s,password:%s}})}).then(r=>r.json()).then(r=>r.result?r.result.uid:JSON.stringify(r.error))" % (json.dumps(db), json.dumps(login), json.dumps(pwd))))
        elif "nav" in s:
            cmd("Page.navigate", url=s["nav"] if s["nav"].startswith("http") else BASE + s["nav"])
            time.sleep(2); waitfor(s.get("until", ".o_action_manager > *")); style()
        elif "waitfor" in s:
            waitfor(s["waitfor"], s.get("timeout", 40)); style()
        elif "js" in s:
            v = ev(s["js"])
            if v is not None: print("JS", str(v)[:1500])
        elif "tap" in s:
            pos = ev("""(()=>{const t=%s;const row=%s;let els=row?[...document.querySelectorAll('.o_data_row')].filter(r=>r.innerText.includes(row)).map(r=>r.querySelector(%s)).filter(Boolean):[...document.querySelectorAll(%s)];if(t)els=els.filter(e=>e.innerText.trim()===t);
                const e=els[0]; if(!e) return null; e.scrollIntoView({block:'center'}); const r=e.getBoundingClientRect(); return [r.x+r.width/2,r.y+r.height/2];})()"""
                     % (json.dumps(s.get("text")), json.dumps(s.get("row")), json.dumps(s["tap"]), json.dumps(s["tap"])))
            if not pos:
                print("NOTFOUND", s); continue
            x, y = pos
            for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
                cmd("Input.dispatchMouseEvent", type=typ, x=x, y=y, button="left", clickCount=1)
            time.sleep(s.get("after", 2))
        elif "fill" in s:
            # {"fill": "td[name=quantity]", "row": "...", "value": "1", "scope": ".modal"}
            for attempt in range(3):
                pos = ev("""(()=>{const sc=document.querySelector(%s)||document;const row=%s;let rows=[...sc.querySelectorAll('.o_data_row')];if(row)rows=rows.filter(r=>r.innerText.includes(row));
                    const c=rows[0]&&rows[0].querySelector(%s); if(!c) return null; const r=c.getBoundingClientRect(); return [r.x+r.width/2,r.y+r.height/2];})()"""
                         % (json.dumps(s.get("scope", "body")), json.dumps(s.get("row")), json.dumps(s["fill"])))
                if not pos: print("NOTFOUND", s); break
                for typ in ("mouseMoved", "mousePressed", "mouseReleased"):
                    cmd("Input.dispatchMouseEvent", type=typ, x=pos[0], y=pos[1], button="left", clickCount=1)
                time.sleep(1)
                if ev("document.activeElement && document.activeElement.tagName==='INPUT' && !!document.activeElement.closest(%s)" % json.dumps(s["fill"].split("[")[0] + "[" + s["fill"].split("[")[1] if "[" in s["fill"] else s["fill"])):
                    ev("document.activeElement.select()")
                    cmd("Input.insertText", text=s["value"]); time.sleep(.8)
                    print("filled", s.get("row"), s["value"]); break
            else:
                print("FILLFAIL", s)
        elif "type" in s:
            cmd("Input.insertText", text=s["type"]); time.sleep(.5)
        elif "key" in s:
            for typ in ("keyDown", "keyUp"):
                cmd("Input.dispatchKeyEvent", type=typ, key=s["key"], code=s["key"], windowsVirtualKeyCode={"Enter": 13, "Tab": 9, "Escape": 27}.get(s["key"], 0))
            time.sleep(1)
        elif "mark" in s:
            # {"mark": [css, label, text filter (optional), nth (optional)]}
            m = s["mark"]; txt = m[2] if len(m) > 2 else ""; nth = m[3] if len(m) > 3 else 0
            print("MARK", m[1], ev(MARK_JS % (json.dumps(m[0]), json.dumps(txt), json.dumps(txt), nth, json.dumps(m[1]))))
        elif "clear" in s:
            ev("document.querySelectorAll('.cla-mark').forEach(e=>e.remove())")
        elif "wait" in s:
            time.sleep(s["wait"])
        elif "log" in s:
            print("LOG", ev(s["log"]))
        elif "shot" in s:
            style(); time.sleep(.4)
            kw = {}
            if s.get("clip"):
                b = ev("(()=>{const r=document.querySelector(%s).getBoundingClientRect();return [r.x,r.y,r.width,r.height]})()" % json.dumps(s["clip"]))
                kw["clip"] = {"x": b[0], "y": b[1], "width": b[2], "height": b[3], "scale": 1}
            shot = cmd("Page.captureScreenshot", format="png", **kw)
            open(f"{outdir}/{s['shot']}.png", "wb").write(base64.b64decode(shot["data"])); print("ok", s["shot"])
finally:
    chrome.kill()
