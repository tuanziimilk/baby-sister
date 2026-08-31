# Google 搜索算法更新监控

监控 [Google Search Status Dashboard](https://status.search.google.com/products/rGHU1u87FJnkP6W2GwMi/history) 的 Ranking（排名）更新，
有新的核心更新 / 垃圾内容更新 / Discover 更新时推送飞书，并维护一个本地可直接打开的看板。

## 文件

| 文件 | 作用 |
|---|---|
| `collect.py` | 采集器。抓取 → 过滤 Ranking → diff → 归档 → 写 `data.json` → 推飞书 |
| `dashboard.html` | 看板。双击即可打开，自动读取同目录 `data.json` |
| `data.json` | 看板数据，采集器每次运行覆盖写入 |
| `state.json` | 上次快照，仅用于 diff，不用管 |
| `history.jsonl` | 全量归档。**Google 官方只保留最近 10 条，这个文件是唯一的长期记录，不要删** |
| `.github/workflows/monitor.yml` | 定时任务，每天 09:00（北京时间）扫一次 |

## 部署（约 10 分钟）

### 1. 建仓库

把本目录整个作为一个 GitHub 仓库推上去（**建议设为 private**，公开仓库任何人都能看到你的监控记录）：

```bash
git init && git add -A && git commit -m "init: Google 算法更新监控" && git branch -M main
```

然后在 GitHub 新建一个空仓库，按页面提示 `git remote add origin ... && git push -u origin main`。

### 2. 配飞书机器人

飞书目标群 → 右上角设置 → 群机器人 → 添加机器人 → 自定义机器人 → 复制 Webhook 地址。
安全设置建议勾「签名校验」并复制密钥（不勾也能用）。

到 GitHub 仓库 → Settings → Secrets and variables → Actions → New repository secret，添加：

- `LARK_WEBHOOK` = 刚才的 Webhook 地址（必填）
- `LARK_SECRET` = 签名校验密钥（没勾签名校验就不用加）

### 3. 开启 Actions

仓库 → Actions 标签页 → 启用 workflow → 点 `Run workflow` 手动跑一次验证。

> 首次运行只建立基线**不会推送**（否则会一次性发 8 条历史更新）。第二次起才推送真实变化。
> 想立刻验证飞书通道是否通，在 workflow 里临时加 `FORCE_NOTIFY: 1` 环境变量跑一次。

### 4. 看板（可选，想在手机上看就配）

仓库 → Settings → Pages → Source 选 `Deploy from a branch` → `main` / `/ (root)` → Save。
一两分钟后访问 `https://<你的用户名>.github.io/<仓库名>/dashboard.html`。

私有仓库的 Pages 需要 GitHub Pro。不想付费就用本地方式：定期 `git pull`，然后双击 `dashboard.html`。

## 本地手动跑

```bash
python collect.py
```

无第三方依赖，Python 3.9+ 即可。想连带推送飞书就先设环境变量：

```bash
set LARK_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/xxxx
```

## 常见改动

**改扫描频率** — `.github/workflows/monitor.yml` 里的 cron：

- 每天一次（当前）：`'0 1 * * *'`
- 每周一一次：`'0 1 * * 1'`
- 每 6 小时：`'0 */6 * * *'`

**改成监控全部 4 个产品**（连 Crawling / Indexing / Serving 的故障一起监控）——
`collect.py` 顶部把 `PRODUCT = "Ranking"` 改成 `PRODUCT = None`。

**看板显示的是历史归档全量**，比 Google 官网那 10 条更全，跑得越久越有价值。

## 数据源说明

| 接口 | 说明 |
|---|---|
| `https://status.search.google.com/incidents.json` | 官方 JSON，最近 10 条事件，含每次进展原文。本项目唯一数据源 |
| `https://status.search.google.com/products.json` | 4 个产品 ID，`rGHU1u87FJnkP6W2GwMi` = Ranking |
| `https://status.search.google.com/en/feed.atom` | 官方 Atom 订阅，内容较简，可做兜底 |

单条数据里 `end` 为空表示**更新仍在滚动中**；`status_impact = SERVICE_DISRUPTION` 表示是服务故障而非算法更新。
