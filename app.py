import json, os, threading, time, urllib.request, ssl
from http.server import BaseHTTPRequestHandler, HTTPServer
TARGETS=[("看板","https://board.sheng.hidns.vip/"),("华为网关门","https://gw-sg.sheng.hidns.vip/v1/models"),("大阪网关","https://api.sheng.hidns.vip:8443/"),("GMGN首页","https://gmgn.ai/"),("GMGN轻接口","https://gmgn.ai/defi/quotation/v1/rank/sol/swaps/1h?orderby=swaps&direction=desc&filters[]=not_honeypot")]
state={"checked_at":None,"results":[]}
def check():
 while True:
  res=[]
  for name,url in TARGETS:
   t=time.time()
   try:
    req=urllib.request.Request(url,headers={"User-Agent":"botkeep-probe/1.0"})
    with urllib.request.urlopen(req,timeout=15) as r: code=r.status
    res.append({"name":name,"url":url,"ok":code<500,"code":code,"ms":round((time.time()-t)*1000)})
   except Exception as e:
    code=getattr(e,"code",None)
    res.append({"name":name,"url":url,"ok":bool(code and code<500),"code":code,"ms":round((time.time()-t)*1000),"error":str(e)[:120]})
  state.update(checked_at=time.strftime("%Y-%m-%d %H:%M:%S 北京时间",time.gmtime(time.time()+8*3600)),results=res)
  time.sleep(60)
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path.startswith("/healthz"):
   body=json.dumps(state,ensure_ascii=False).encode(); ct="application/json"
  else:
   rows="".join(f"<tr><td>{r['name']}</td><td>{'✅ 活着' if r['ok'] else '❌ 异常'}</td><td>{r['code'] or '-'}</td><td>{r['ms']}ms</td></tr>" for r in state["results"]) or "<tr><td>首次检查中…</td></tr>"
   body=f"<!doctype html><meta charset=utf-8><title>外部探活</title><body style='font-family:sans-serif;max-width:640px;margin:40px auto;padding:0 16px'><h2>外部探活小站</h2><p>外部视角，每分钟只读检查。最近检查：{state['checked_at'] or '…'}</p><table border=1 cellspacing=0 cellpadding=8>{rows}</table></body>".encode(); ct="text/html; charset=utf-8"
  self.send_response(200); self.send_header("Content-Type",ct); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
 def log_message(self,*a): pass
threading.Thread(target=check,daemon=True).start()
HTTPServer(("0.0.0.0",int(os.environ.get("PORT","8080"))),H).serve_forever()
