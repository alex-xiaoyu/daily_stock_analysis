# 同花顺 7×24 实时快讯

## 数据源

- 页面：https://news.10jqka.com.cn/realtimenews.html
- API：`GET https://news.10jqka.com.cn/tapp/news/push/stock?page=1&tag=&track=website`
- 实现：`data_provider/ths_realtime_news.py`、`src/services/ths_realtime_news_store.py`

## 落盘

- 路径：`data/ths_realtime_news.json`
- 默认最多保留 **800** 条（按 `seq` 去重，按发布时间倒序）
- 体积约数百 KB，常驻内存仅在使用时读取

## 命令

```bash
# 手动拉取并合并入库
python main.py --fetch-ths-news
```

## 自动刷新（默认开启，无需手跑 CLI）

与 [同花顺 7×24 页面](https://news.10jqka.com.cn/realtimenews.html) 类似，**默认每 10 秒**拉取 API 第 1 页并合并落盘：

- 启动 **Web/API**（`python main.py --serve-only` / `--serve` / `uvicorn server:app`）时，FastAPI `lifespan` 会起后台线程 `ths-realtime-news-poller`
- 启动 **定时模式**（`python main.py --schedule`）时同样自动起轮询
- 轮询只打 **第 1 页**（`THS_REALTIME_NEWS_POLL_PAGES=1`），减轻压力；手动 `python main.py --fetch-ths-news` 仍可用多页深拉

未起 API/schedule 的**单次命令**（如只跑 `--short-term-review`）会在复盘前补拉一轮或临时启动轮询（见 `THS_REALTIME_NEWS_AUTO_ON_SHORT_TERM_REVIEW`）。

读取个股新闻时：若后台轮询已在跑，一般**直接读本地 JSON**，不再额外请求外网。

## 新闻兜底顺序（A 股）

1. 在线搜索（SearXNG / 付费 API，若已配置）
2. **同花顺本地库**（`ths_realtime`，按关联股票或标题含名称匹配）
3. 东财个股新闻 AkShare（`akshare_em`）

编排入口：`src/services/stock_news_fallback.py`

## Web 短线助手

`build_short_term_chat_memory_snapshot()` 会附带 `ths_realtime_headlines`（最近 8 条全市场快讯）注入对话快照。

大盘第三节「板块新闻」：`get_sector_news_drivers` **优先**读 `data/ths_realtime_news.json`（与后台轮询同源），个别板块无命中时再补东财全球快讯。运行慢/失败/数据缺口写入 `data/analysis_diagnostics/` 供后续优化。

## 环境变量

| 变量 | 默认 | 说明 |
|------|------|------|
| `THS_REALTIME_NEWS_ENABLED` | true | 总开关 |
| `THS_REALTIME_NEWS_AUTO_FETCH` | true | 读库时过期则拉取 |
| `THS_REALTIME_NEWS_MAX_ITEMS` | 800 | 库内最大条数 |
| `THS_REALTIME_NEWS_FETCH_PAGES` | 2 | 手动 `--fetch-ths-news` 拉取页数 |
| `THS_REALTIME_NEWS_POLL_PAGES` | 1 | 后台轮询每次页数 |
| `THS_REALTIME_NEWS_BACKGROUND_POLL` | true | API/schedule 启动时后台轮询 |
| `THS_REALTIME_NEWS_POLL_INTERVAL_SECONDS` | 10 | 轮询间隔（秒），对齐网页约 10s |
| `THS_REALTIME_NEWS_STALE_MINUTES` | 5 | 无后台轮询时，按需拉取的过期阈值 |
| `THS_REALTIME_NEWS_AUTO_ON_SHORT_TERM_REVIEW` | true | 短线复盘前确保轮询/补拉 |
