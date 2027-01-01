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

# 影子盯守轮转清单（2027-01-01 大阪只读拉取）：精选库当前仅 Bench（手动精选，自动精选0）；
# 新平台置顶(confirmed 13)未发平台币且有官网/官方号的仅 POGO，其余未识别无官网官方号无法盯。
WATCHLIST=[
 {"name":"Bench","domain":"bench.markets","handle":"benchdotmarkets","group":"精选库"},
 {"name":"POGO","domain":"pogo.family","handle":"pogofam","group":"新平台置顶未发币"},
]
rotation={"checked_at":None,"count":len(WATCHLIST),"items":[],"changes":[],"error":None}
def _now(): return time.strftime("%Y-%m-%d %H:%M:%S 北京时间",time.gmtime(time.time()+8*3600))
def rotation_watch():
 base={}
 while True:
  items=[]
  for w in WATCHLIST:
   entry=dict(w,site_hash=None,bio=None,error=None)
   try:
    html=urllib.request.urlopen(urllib.request.Request("https://"+w["domain"]+"/",headers={"User-Agent":"probe/1.0"}),timeout=15).read().decode("utf-8","ignore")
    _t=re.sub(r"(?is)<(script|style|noscript).*?</\1>"," ",html); _t=re.sub(r"(?s)<[^>]+>"," ",_t); _t=re.sub(r"[0-9][0-9,.]*","#",_t); _t=re.sub(r"\s+"," ",_t).strip()
    entry["site_hash"]=hashlib.sha256(_t.encode()).hexdigest()[:12]  # 可见文本归一化哈希，防动态页假变化
    cas=sorted(set(re.findall(r"0x[0-9a-fA-F]{40}|[1-9A-HJ-NP-Za-km-z]{32,44}",html)))
   except Exception as e:
    entry["error"]="官网:"+str(e)[:80]; cas=[]
   time.sleep(5)  # 推特慢查防限流
   for _try in range(2):
    try:
     u=json.loads(urllib.request.urlopen(urllib.request.Request("https://api.vxtwitter.com/"+w["handle"],headers={"User-Agent":"probe/1.0"}),timeout=15).read())
     entry["bio"]=u.get("description",""); break
    except Exception as e:
     if _try==1: entry["error"]=(entry["error"] or "")+" 推特:"+str(e)[:80]
     time.sleep(5)
   now=_now(); key=w["name"]; old=base.get(key)
   if old:
    if entry["site_hash"] and old.get("site_hash") and entry["site_hash"]!=old["site_hash"]:
     rotation["changes"].append(now+" "+key+" 官网首页变化 "+old["site_hash"]+"→"+entry["site_hash"])
    if entry["bio"] and old.get("bio") and entry["bio"]!=old["bio"]:
     rotation["changes"].append(now+" "+key+" 官方号简介变化: "+entry["bio"][:120])
    newca=[c for c in cas if c not in old.get("cas",[])]
    if newca: rotation["changes"].append(now+" "+key+" 官网新出现疑似CA: "+",".join(newca[:3]))
    base[key]={"site_hash":entry["site_hash"] or old.get("site_hash"),"bio":entry["bio"] or old.get("bio"),"cas":cas or old.get("cas",[])}
   else:
    rotation["changes"].append(now+" "+key+" 基线建立 官网="+(entry["site_hash"] or "-")+" 简介="+(entry["bio"] or "-")[:80])
    base[key]={"site_hash":entry["site_hash"],"bio":entry["bio"],"cas":cas}
   items.append(entry)
   time.sleep(5)
  rotation.update(checked_at=_now(),items=items,error=None)
  rotation["changes"]=rotation["changes"][-30:]
  time.sleep(120)
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  if self.path.startswith("/healthz"):
   body=json.dumps({**state,"bench":bench,"rotation":rotation},ensure_ascii=False).encode(); ct="application/json"
  else:
   rows="".join(f"<tr><td>{r['name']}</td><td>{'✅ 活着' if r['ok'] else '❌ 异常'}</td><td>{r['code'] or '-'}</td><td>{r['ms']}ms</td></tr>" for r in state["results"]) or "<tr><td>首次检查中…</td></tr>"
   body=f"<!doctype html><meta charset=utf-8><title>外部探活</title><body style='font-family:sans-serif;max-width:640px;margin:40px auto;padding:0 16px'><h2>外部探活小站</h2><p>外部视角，每分钟只读检查。最近检查：{state['checked_at'] or '…'}</p><table border=1 cellspacing=0 cellpadding=8>{rows}</table><h3>Bench 影子盯守</h3><p>最近检查：{bench['checked_at'] or '…'}<br>docs 哈希：{bench['docs_hash'] or '-'}<br>官方号简介：{bench['bio'] or '-'}</p><ul>{"".join(f"<li>{c}</li>" for c in bench['changes'][-10:])}</ul><h3>影子盯守轮转（精选+新平台置顶未发币）</h3><p>清单 {rotation['count']} 个，最近轮转：{rotation['checked_at'] or '…'}</p><ul>{"".join(f"<li>{i['name']}（{i['group']}）{i['domain']} @{i['handle']} 官网哈希 {i['site_hash'] or '-'} 简介 {(i['bio'] or '-')[:80]}</li>" for i in rotation['items'])}</ul><p>最近变化：</p><ul>{"".join(f"<li>{c}</li>" for c in rotation['changes'][-10:])}</ul></body>".encode(); ct="text/html; charset=utf-8"
  self.send_response(200); self.send_header("Content-Type",ct); self.send_header("Content-Length",str(len(body))); self.end_headers(); self.wfile.write(body)
 def log_message(self,*a): pass
threading.Thread(target=check,daemon=True).start()
threading.Thread(target=bench_watch,daemon=True).start()
threading.Thread(target=rotation_watch,daemon=True).start()
HTTPServer(("0.0.0.0",int(os.environ.get("PORT","8080"))),H).serve_forever()
