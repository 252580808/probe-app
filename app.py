import json, os, threading, time, urllib.request, ssl, hashlib, re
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

bench={"checked_at":None,"docs_hash":None,"bio":None,"changes":[],"error":None}
def bench_watch():
 base={}
 while True:
  try:
   docs=urllib.request.urlopen(urllib.request.Request("https://bench.markets/docs.md",headers={"User-Agent":"probe/1.0"}),timeout=15).read().decode("utf-8","ignore")
   h=hashlib.sha256(docs.encode()).hexdigest()[:12]
   cas=sorted(set(re.findall(r"[1-9A-HJ-NP-Za-km-z]{32,44}",docs)))
   bio=""
   try:
    u=json.loads(urllib.request.urlopen(urllib.request.Request("https://api.vxtwitter.com/benchdotmarkets",headers={"User-Agent":"probe/1.0"}),timeout=15).read())
    bio=u.get("description","")
   except Exception: pass
   now=time.strftime("%Y-%m-%d %H:%M:%S 北京时间",time.gmtime(time.time()+8*3600))
   if base:
    if h!=base.get("h"): bench["changes"].append(now+" docs.md 变化 "+str(base.get("h"))+"→"+h)
    if bio and bio!=base.get("bio"): bench["changes"].append(now+" 官方号简介变化: "+bio[:120])
    newca=[c for c in cas if c not in base.get("cas",[])]
    if newca: bench["changes"].append(now+" docs 新出现疑似CA: "+",".join(newca[:3]))
   else:
    bench["changes"].append(now+" 基线建立 docs="+h+" 简介="+bio[:80])
   base={"h":h,"bio":bio,"cas":cas}
   bench.update(checked_at=now,docs_hash=h,bio=bio,error=None)
   bench["changes"]=bench["changes"][-20:]
  except Exception as e:
   bench["error"]=str(e)[:120]
  time.sleep(120)
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path.startswith("/healthz"):
   body=json.dumps({**state,"bench":bench},ensure_ascii=False).encode(); ct="application/json"
  else:
   rows="".join(f"<tr><td>{r['name']}</td><td>{'✅ 活着' if r['ok'] else '❌ 异常'}</td><td>{r['code'] or '-'}</td><td>{r['ms']}ms</td></tr>" for r in state["results"]) or "<tr><td>首次检查中…</td></tr>"
   body=f"<!doctype html><meta charset=utf-8><title>外部探活</title><body style='font-family:sans-serif;max-width:640px;margin:40px auto;padding:0 16px'><h2>外部探活小站</h2><p>外部视角，每分钟只读检查。最近检查：{state['checked_at'] or '…'}</p><table border=1 cellspacing=0 cellpadding=8>{rows}</table><h3>Bench 影子盯守</h3><p>最近检查：{bench['checked_at'] or '…'}<br>docs 哈希：{bench['docs_hash'] or '-'}<br>官方号简介：{bench['bio'] or '-'}</p><ul>{"".join(f"<li>{c}</li>" for c in bench['changes'][-10:])}</ul></body>".encode(); ct="text/html; charset=utf-8"
  self.send_response(200); self.send_header("Content-Type",ct); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
 def log_message(self,*a): pass
threading.Thread(target=check,daemon=True).start()
threading.Thread(target=bench_watch,daemon=True).start()
HTTPServer(("0.0.0.0",int(os.environ.get("PORT","8080"))),H).serve_forever()
