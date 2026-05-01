# 任务：搭建 A 股量化交易系统 - 数据层 MVP

## 项目路径
/Users/daiweiwei/workbench/ai/quant-trading

## 目标
实现 A 股数据获取和本地存储模块，覆盖：
1. 股票列表管理（获取全部 A 股代码/名称/行业）
2. 日线行情数据获取和本地缓存
3. 配置管理（API key、数据路径等）

## 技术栈
- Python 3.11
- AKShare (免费数据源)
- 本地存储用 Parquet 文件（按股票代码分文件，按年分区）
- Black + ruff 代码风格
- 所有功能都要有 type hints
- 中文注释

## 约束
- 不要用数据库，MVP 阶段用 Parquet 文件即可
- 不要加实盘交易功能
- 不要加回测引擎（后续用 Backtrader）
- 所有对外 API 调用要有重试和错误处理
- 符合 macOS 环境

## 具体要实现的文件

### 1. config/settings.py
- 基于 dataclass 的配置类
- 支持从环境变量和 YAML 文件加载
- 字段：数据存储路径、AKShare 超时、代理设置等
- 默认数据路径为项目根目录下的 data/

### 2. data/fetcher.py
- `fetch_stock_list()` — 获取全部 A 股列表（代码、名称、行业、上市日期）
  - 用 AKShare: `stock_info_a_code_name()` 获取代码+名称
  - 用 `stock_board_industry_cons_em()` 获取行业分类
  - 返回 pandas DataFrame
- `fetch_daily(stock_code, start_date, end_date)` — 获取单只股票日线
  - 用 AKShare: `stock_zh_a_hist(symbol=code, adjust="qfq")`
  - 前复权数据
  - 参数中日期格式为 "YYYYMMDD"
  - 返回 pandas DataFrame，包含 columns: date, open, high, low, close, volume, amount, change_pct

### 3. data/storage.py
- 本地 Parquet 文件存储
- `save_dataframe(df, path)` — 保存 DataFrame 到 Parquet
- `load_dataframe(path)` — 从 Parquet 加载
- `get_stock_path(stock_code, data_type="daily")` — 返回标准化的文件路径
  - 格式: data/daily/{stock_code}.parquet
  - stock_code 不带市场后缀，如 "000300" 而不是 "000300.SH"
- 检查文件是否存在、文件日期等

### 4. data/pipeline.py
- 一站式数据下载入口
- `download_all_stocks(start_date, end_date, max_workers=5)` — 批量下载全部 A 股日线
  - 先用 fetch_stock_list() 获取股票列表
  - 用 ThreadPoolExecutor 并发下载（默认 5 个并发）
  - 跳过已有数据且文件日期大于等于 start_date 的股票
  - 打印进度条
  - 返回成功/失败的统计

### 5. examples/demo_data.py
- 演示脚本，展示如何使用数据层
- 下载最近 1 年的数据
- 打印股票列表
- 打印指定股票的统计信息（数据量、日期范围等）

### 6. pyproject.toml
- 项目元数据和依赖管理
- 依赖: akshare, pandas, pyarrow, pyyaml, requests, tqdm, httpx

### 7. .python-version
- Python 3.11

## 代码风格
- 所有函数要有 docstring（中文）
- 所有参数和返回值要有 type hints
- import 顺序: 标准库 → 第三方库 → 本地模块
- 用 pathlib.Path 处理路径
- 日志用 logging，不要 print

## 验收标准
1. `python -c "from data.fetcher import fetch_stock_list; df = fetch_stock_list(); print(len(df))"` 能输出 > 5000
2. `python -c "from data.fetcher import fetch_daily; df = fetch_daily('000300', '20250101', '20250331'); print(len(df))"` 能输出 > 50
3. `python -c "from data.storage import save_dataframe, load_dataframe; ..."` 能正常读写本地文件
4. 已下载过的数据再次调用 skip 机制正常工作
