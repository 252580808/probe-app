# Dexploit 影子试跑（DeployVera）

只记账：不推 TG、不买币。纯 Python 标准库，512MB 内。

## 做什么
1. 每小时筛名单：Meteora / Raydium / Orca 官方接口，池龄 >24 小时、市值 1万–30万美元、近 24 小时成交量 ≥1,000 美元。只保存达标名单（`pools.json`），覆盖旧名单，不达标不留。Raydium/Orca 市值靠 Jupiter 补、池龄靠 DexScreener 补，查不到排除（名单是下限）。
2. Dexploit WebSocket（wss://ws.dexploit.dev/ws/swaps）只订名单池子，名单更新自动重订，断线指数退避重连。免费档只有 1 条并发流，跑这里就别在别处同时订。
3. 低频异动触发只记账：1 分钟内成交 ≥10 笔、净流入 ≥2 SOL、涨幅 ≥3%（环境变量可调），同池 10 分钟冷却。触发写 `triggers.jsonl` 并记日志，原始数字全留。
4. 接口：`/healthz`（名单数/分 dex 数/筛选时间/流状态/消息数/触发数/推送队列）、`/pools`（当前名单）、`/triggers`（最近 50 条触发）。
5. Webhook 推大阪：触发即 POST 大阪接收接口，失败本地队列（`webhook_queue.jsonl`，上限 500）指数退避重试，大阪确认（200 ok）后删队列；每分钟心跳 POST 名单/流状态。接收端按触发 id 幂等，确认丢失重推不重复入库。

## 环境变量
- `DEXPLOIT_API_KEY`（必填，部署时在 DeployVera 控制台填，不要写进代码/仓库）
- `OSAKA_WEBHOOK_URL`（大阪接收基地址，如 https://api.sheng.hidns.vip:8443/dexploit，程序 POST 其 /trigger 与 /heartbeat）
- `OSAKA_WEBHOOK_TOKEN`（与大阪接收端一致的令牌，控制台填，不进仓库）
- `PORT`（默认 3000，DeployVera 填 3000）
- `DATA_DIR`（默认 /tmp/dexploit-shadow，重启丢账本可接受；要持久改挂载路径）
- 可选：`SCREEN_INTERVAL_SEC=3600`、`TRIG_COUNT_1M=10`、`TRIG_NET_SOL_1M=2`、`TRIG_RISE_PCT_1M=3`、`TRIG_COOLDOWN_SEC=600`

## 部署步骤（DeployVera）
1. 把本目录推到 GitHub 公开/私有仓（只有 app.py、Dockerfile、README.md；确认无 Key）。
2. DeployVera 控制台新建应用：选该仓库，Dockerfile 构建，端口 3000，免费档 512MB。
3. 环境变量填 `DEXPLOIT_API_KEY` = Dexploit 控制台创建的 Key（建议单独建一把专用 Key，泄露只吊销这把）。
4. 部署后打开 `https://<应用域名>/healthz`：等首轮筛选完成（约几分钟，Meteora 全量分页最慢），看 pools 约 400 上下、ws_connected=true、ws_msgs 增长。
5. 观察几天：`/triggers` 看触发频率和质量，再定口径要不要改、要不要接大阪。

## 本地自测（无 Key、无网络）
```
python3 app.py --selftest     # 假流测筛选口径+触发+冷却+窗口过期
python3 app.py --screen-once  # 真跑一轮筛选打印名单（要网络，不要 Key）
```

## 已知保留
- 首轮筛选几分钟内 ws 不订（名单为空），healthz pools=0 是正常等待。
- 筛选失败保留旧名单，screen_error 在 healthz 可见，下一小时重试。
- swap 字段按实测：type=swap、pool_address、swap_type、sol_amount、price_sol、timestamp 秒；is_buy 兜底。
- 触发口径是原始记账口径，未验证盈利，不作买入信号。
