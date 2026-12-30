# 学苑集市 CampusMart —— 校园跨店集市（前后端 + MongoDB / Redis）

面向高校校园的跨店集市系统：买家一次下单结算多个店铺的商品、按店铺拆分子单并分别交付（校园自提核销 / 送货到楼）、缺货按行撤销退款、交付后申请退货售后、商家审核与验收退款、平台运营争议复核与分店对账；全局业务时钟与库存盘点支持跨日退款、截止时点对账与「期初 + 期间变动 = 当前账面」的台账核验。

- **后端**：Python 3.10+ · FastAPI · Uvicorn · PyMongo · redis-py · PyJWT（`backend/`）
- **数据库**：**已有 MongoDB**（文档数据库：订单、子单、订单行、退款、售后、库存台账等）+ **已有 Redis**（键值数据库：邮箱验证码、可售状态缓存）
- **前端**：原生 ES Module 单页应用（无构建工具，Hash 路由，自研 CSS 设计系统）（`fronted/`，由后端同源托管）
- **角色**：买家 / 商家（店铺）/ 平台运营，三种工作台与权限裁剪

---

## 1. Ubuntu 部署步骤（连接已有的 MongoDB 与 Redis）

> 适用：Ubuntu 20.04 / 22.04 / 24.04，已安装并运行 MongoDB 与 Redis，**无需重新安装数据库**。

### 1.1 环境准备

```bash
sudo apt-get update
sudo apt-get install -y python3 python3-venv python3-pip
```

确认已有数据库可达（按实际地址/端口/账号替换）：

```bash
# MongoDB（建议单节点副本集 rs0，以支持多文档事务；单机模式也能运行，见 §7）
mongosh --quiet --eval 'db.runCommand({ping:1})'            # 或：mongosh "mongodb://127.0.0.1:27017/?replicaSet=rs0" --eval 'rs.status().ok'
redis-cli -h 127.0.0.1 -p 6379 ping                          # 期望 PONG
```

### 1.2 上传代码并安装依赖

```bash
# 将项目目录（含 backend/ 与 fronted/）放到 e.g. /opt/campusmart
cd /opt/campusmart/backend
python3 -m venv .venv
source .venv/bin/activate
pip install -U pip
pip install -r requirements.txt
```

### 1.3 配置环境变量

```bash
cp .env.example .env
vim .env      # 至少确认：CM_MONGO_URI / CM_MONGO_DB / CM_REDIS_URL / CM_JWT_SECRET
```

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `CM_MONGO_URI` | `mongodb://127.0.0.1:27017/?replicaSet=rs0` | 已有 MongoDB 连接串（单机可去掉 `?replicaSet=rs0`） |
| `CM_MONGO_DB` | `campusmart` | 数据库名（`--reset` 只会清空该库中本系统使用的集合） |
| `CM_REDIS_URL` | `redis://127.0.0.1:6379/0` | 已有 Redis 连接串 |
| `CM_JWT_SECRET` | 开发默认值 | **生产务必修改**：`openssl rand -hex 32` |
| `CM_JWT_HOURS` | `168` | 登录令牌有效小时数 |
| `CM_CODE_TTL` | `300` | 邮箱验证码有效期（秒），默认 5 分钟，验证成功即删除 |
| `CM_STOCK_CACHE_TTL` | `120` | 热门规格可售状态缓存（Redis）有效期（秒） |
| `CM_UPLOAD_DIR` | `backend/uploads` | 商品图 / 售后凭证 / 开箱记录落盘目录 |
| `CM_MAX_UPLOAD_BYTES` | `31457280` | 单文件上传上限（字节，默认 30MB） |
| `CM_HOST` / `CM_PORT` | `0.0.0.0` / `8000` | 监听地址与端口（`start_backend.sh` 使用） |
| `CM_FRONTEND_DIR` | 自动定位 `../fronted` | 前端静态目录（后端同源托管） |

### 1.4 初始化数据（建索引 + 演示账号/店铺/规格 + 历史订单）

```bash
source .venv/bin/activate
bash scripts/seed.sh --reset --history 100000      # 首次部署推荐：清空本系统集合后重建并生成 10 万笔历史订单
# 数据量大时：增加 --students 2000（默认）；只想要演示数据：--history 0
```

脚本会打印数据库连接、演示账号、历史批次统计与各集合文档数。**警告：`--reset` 会清空 `CM_MONGO_DB` 中本系统使用的全部集合。**

### 1.5 启动后端（同时托管前端）

```bash
bash scripts/start_backend.sh
# 浏览器访问：http://<服务器IP>:8000/        （前端页面）
# 接口文档：  http://<服务器IP>:8000/api/docs （Swagger UI，OpenAPI 在 /api/openapi.json）
# 健康检查：  http://<服务器IP>:8000/api/health
```

启动日志会输出 MongoDB / Redis 连接状态、索引创建结果；`/api/health` 返回 `{"ok":true,"mongo":true,"redis":true,...}` 表示两个数据库均正常。

**后台常驻（可选）**：仓库提供 `backend/scripts/campusmart.service` 作为 systemd 模板：

```bash
sudo cp backend/scripts/campusmart.service /etc/systemd/system/campusmart.service
sudo vim /etc/systemd/system/campusmart.service     # 按实际路径/用户修改
sudo systemctl daemon-reload && sudo systemctl enable --now campusmart
sudo systemctl status campusmart
```

**Nginx 反向代理（可选）**：后端已同源托管前端与接口，直接反代 8000 即可：

```nginx
server {
    listen 80;
    server_name your.domain.com;
    client_max_body_size 30m;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### 1.6 演示账号

| 账号 | 口令 | 身份 |
| --- | --- | --- |
| `buyer1` | `Buyer@123` | 买家（东校区） |
| `shopA` / `shopB` / `shopC` | `Shop@123` | 商家（知行书店 / 文具铺 / 数码小站，分属不同校区） |
| `ops` | `Ops@123` | 平台运营 |
| `multi` | `Multi@123` | 同时拥有买家 + 商家身份，可在右上角头像菜单「切换身份」 |

---

## 2. 目录结构

```
大作业/
├── README.md                    本文档
├── 项目背景.txt / 项目要求.txt / 技术选型.txt / 验收要求.txt
├── 数据库设计与应用说明书.docx   数据库设计说明（MongoDB 集合 / Redis 键 / 设计取舍）
├── backend/
│   ├── requirements.txt / requirements-dev.txt
│   ├── .env.example             环境变量示例
│   ├── app/
│   │   ├── main.py              应用入口：异常处理、路由注册、同源托管 fronted/
│   │   ├── config.py            环境变量配置
│   │   ├── db.py                Mongo/Redis 连接、索引、事务封装 run_tx、业务时钟 biz_now/set_clock
│   │   ├── security.py          PBKDF2 口令哈希、JWT 签发校验、角色依赖 require_role
│   │   ├── utils.py             时区（UTC+8）、业务日、错误类型 BizError、ID 生成
│   │   ├── seed_data.py         演示数据与历史订单生成（可复现随机种子）
│   │   ├── routers/             auth / catalog / cart / orders / media / notifications / merchant / after_sales / ops
│   │   └── services/            quotes 核价分摊、order_service 交易主流程、aftersale_service、reconcile_service、stock 台账与缓存、stocktake_service、sku_service、audit、notify
│   ├── scripts/
│   │   ├── seed.py              数据初始化 CLI
│   │   ├── seed.sh              初始化脚本（加载 .env）
│   │   ├── start_backend.sh     Ubuntu 启动脚本
│   │   ├── acceptance.sh        自动化验收脚本入口
│   │   ├── acceptance_test.py   AT01–AT10 / S1–S6 / 权限 / 媒体缓存 / 对账规模 共 15 组用例
│   │   ├── campusmart.service   systemd 模板
│   │   └── run_memory.py        内存演示模式启动器（mongomock + fakeredis，仅无库环境预览）
│   ├── uploads/                 媒体文件落盘（sku / after_sale / unboxing / seed）
│   └── reports/                 验收报告、接口样例、OpenAPI、浏览器冒烟测试
└── fronted/                     前端单页应用（目录名为 fronted）
    ├── index.html
    └── assets/
        ├── css/app.css          设计系统（变量、布局、组件、响应式）
        └── js/
            ├── app.js           外壳（顶栏/侧栏/通知/身份切换）与 Hash 路由表
            ├── store.js / api.js / ui.js   会话与状态、请求封装、UI 工具
            └── pages/
                ├── login.js
                ├── buyer/        catalog · sku · cart · checkout · orders · order · after_sales · after_sale_detail
                ├── merchant/     dashboard · skus · sku_edit · orders · suborder · after_sales · after_sale_detail · refunds · stocktakes · stocktake_detail
                └── ops/          overview · stores · reconcile · reconcile_order · disputes · dispute_detail · clock · stats
```

---

## 3. 前端页面（`fronted/`，由后端在 `/` 同源托管）

- **买家**：商品大厅（搜索/校区/店铺/分类/排序/分页）→ 商品详情（图集、可售状态缓存来源）→ 购物车（勾选行、改数量）→ 结算台（重新核价、交付方式、优惠选择、按店显示优惠分摊）→ 收银台（模拟支付成功/失败，库存不足整单关闭）→ 我的订单/订单详情（取货凭证码、时间线、开箱记录上传、按行申请售后）→ 售后与退款（进度、举证、申请平台复核、标记寄回）
- **商家**：店铺工作台 → 商品与规格（发布/编辑、上下架、乐观锁版本冲突提示、图集上传、库存台账、开始盘点）→ 订单与交付（按支付日筛选、子单交付清单：取货凭证核验、勾选行交付、缺货撤销行并可模拟退款失败）→ 售后处理（同意/拒绝、确认收货验收 完好/破损、退款并可模拟失败重试）→ 退款记录（失败重试）→ 库存盘点（期初 + 期间变动 = 当前账面、账面变化 409 刷新）
- **平台运营**：平台总览（规模、金额、店铺、演示场景一键生成、业务时钟）→ 店铺管理（暂停/恢复营业）→ 分店对账（校区/支付日期区间/统计时点，分店汇总与支付批次明细，行级追溯）→ 争议复核（待复核/已复核，改判同意退货 / 维持拒绝）→ 业务时钟（固定时刻 / 偏移小时 / 恢复真实）→ 数据与统计（数据规模、导入批次、履约统计、审计日志）

登录页可直接点演示账号快速填充；右上角头像菜单支持 `multi` 账号切换身份（重新签发令牌），设置按钮可修改后端接口地址（默认同源，无需配置）。

---

## 4. 数据库设计

### 4.1 MongoDB 集合（文档数据库）

| 集合 | 说明 | 关键字段 / 约束 |
| --- | --- | --- |
| `users` | 用户（买家/商家/运营，可多身份） | `username` 唯一、`email` 唯一；`password_hash` 为 PBKDF2-HMAC-SHA256 加盐哈希（`pbkdf2_sha256$迭代$盐$哈希`），**不存明文口令** |
| `stores` | 店铺 | `status`（open/suspended）、`campus`、`pickup_point`、`delivery_modes` |
| `skus` | 商品规格（SPU 由名称 + 属性表达） | `(store_id, attrs_key)` 唯一；`price`/`stock` 为整数（分/件）；`version` 乐观锁；`status` on_sale/off_shelf/draft |
| `promotions` | 满减优惠 | `threshold`/`reduce`（分）、`active`、`start_at`/`end_at`，由买家结算时主动选择 |
| `carts` | 购物车（每买家一条文档，内嵌 items） | 选中状态、数量；结算时按最新价格库存核价 |
| `orders` | 交易主单（一次结算） | `(buyer_id, submit_id)` 唯一实现幂等；`request_hash` 冲突 → 409 `SUBMIT_ID_CONFLICT`；`paid_amount = total_original − discount_total`；保留 `promo`、`stores` 快照；`pay_time/pay_date/batch` |
| `sub_orders` | 店铺子单（按店铺拆分） | `pickup_code`（6 位自提码）、`fulfill_status`、`checklist_version`（交付清单版本）、`paid_amount`、`version` |
| `order_lines` | 订单行（成交快照） | `name_snapshot`/`unit_price`/`original_amount`/`discount_share`/`paid_amount`、`fulfill_status`、`after_sale_status`；行序 `seq` 固定（店铺号、规格号升序） |
| `refunds` | 退款记录 | `line_id` 唯一（**同一订单行至多一条退款记录**，重试复用）；`idem_key` 唯一；`status` success/failed；失败不冲减净额 |
| `after_sales` | 售后单 | `line_id` 唯一（同一行至多一张）；状态机 `pending_review → approved → received → refunded`，拒绝 `rejected → reviewing → approved(改判) / rejected_final(维持)`；`refund_amount` 按原实付整行；`history[]`、`appeal`、`review` |
| `stock_movements` | 库存变动台账 | `idem_key` 唯一（`sale:{line_id}`、`restock_cancel:{line_id}`、`restock_return:{line_id}`、`damage:{line_id}`、`count:{stake_id}`、`init:{sku_id}`）；全局单调 `seq` 用于盘点期间变动圈定 |
| `stocktakes` | 盘点单 | `start_stock`、`start_seq`、`based_on_book_qty`、`physical_qty`、`diff`、`status` |
| `payments` | 支付尝试（成功/失败审计） | 订单、买家、结果 |
| `deliveries` | 交付记录 | 子单、行、操作人、取货凭证核验标记 |
| `media` | 媒体元数据（商品图/售后凭证/开箱记录） | 文件落盘 `uploads/`；`visibility` 与 ACL（买家本人 / 本店商家 / 运营） |
| `notifications` | 站内通知 | 收件人可为用户、店铺或角色；已读状态 |
| `audit_logs` | 审计与状态流转 | `obj_type/obj_id/action/from_status/to_status/operator/role/reason/extra/at` |
| `settings` | 系统设置 | `_id="clock"` 业务时钟：`fixed_at` / `offset_seconds` / `updated_by` / `updated_at` |
| `counters` | 计数器 | `_id="stock_movement_seq"` 台账全局序号 |
| `import_batches` | 历史数据导入批次 | `expected/inserted/rejected/reasons/duration_ms` |
| `mock_emails` | 开发模式验证码记录（仅内存/演示模式） | 生产环境验证码只存 Redis，接口不回显验证码 |

**主要索引**（`app/db.py::ensure_indexes()` 启动时自动创建）：`users.username`、`users.email` 唯一；`skus(store_id, attrs_key)` 唯一；`orders(buyer_id, submit_id)` 唯一；`orders(pay_status, pay_time)`、`orders(campus, pay_time)`、`orders(pay_date)`；`sub_orders(store_id, pay_date, fulfill_status)`；`order_lines(order_id)`、`order_lines(sub_id)`；`refunds.line_id` 唯一、`refunds.idem_key` 唯一；`after_sales.line_id` 唯一；`stock_movements.idem_key` 唯一稀疏；`stock_movements(sku_id, created_at)`；`audit_logs(obj_type, obj_id, at)`；`notifications` 收件人索引等。

### 4.2 Redis 键（键值数据库）

| 键 | 类型 | TTL | 用途 |
| --- | --- | --- | --- |
| `verify:email:{email}` | string(JSON) | **300 秒（5 分钟）** | 邮箱验证码；**校验成功后立即删除**（一次性），过期自动失效 |
| `verify:attempts:{email}` | string(计数) | 随验证码 TTL | 验证码错误次数限制（防爆破） |
| `verify:cooldown:{email}` | string | 30 秒 | 发送冷却，防止重复发送 |
| `stock:sku:{sku_id}` | string(JSON) | 120 秒 | 热门规格可售状态缓存；库存/状态/价格变化后主动删除，下次读取按 MongoDB 主记录回填。**交易一律以 MongoDB 条件更新为准，不读缓存** |

### 4.3 关键设计要点

- **金额一律用「分」整数**存储与计算，前端展示时转元。
- **优惠分摊**：按行原价占比分摊优惠总额，前三行向下取整到分、余数归最后一行（如 3 行 10 元满 30 减 1 元 → `[33, 33, 34]` 分）；行序固定（店铺号、规格号升序），保证结果可复现。
- **幂等**：下单 `(buyer_id, submit_id)` + `request_hash`；退款 `line_id` 唯一；台账 `idem_key` 唯一；重复请求返回原结果。
- **并发**：库存用条件更新 `find_one_and_update({status:"on_sale", stock:{$gte:qty}}, $inc:{stock:-qty})`；SKU 编辑用 `version` 乐观锁（409 `STALE_VERSION` 带 `data.current`）；多文档写操作通过 `run_tx()` 在副本集事务内执行（单机/内存模式自动退化为条件更新 + 补偿）。
- **业务时钟**：`biz_now()` 统一取当前业务时间（固定时刻 / 真实+偏移 / 真实）；业务日为 UTC+8 自然日；`/api/ops/clock` 可调整并写审计。
- **权限裁剪**：买家仅本人订单与售后；商家仅本店子单/售后与 `store_summary`（不返回主单实付、其他店铺金额与取货凭证码）；运营只读全量（可复核争议、对账、调时钟、改店铺状态），不代买卖双方操作。
- **台账一致性**：库存每次变动写 `stock_movements`（带 `seq`）；盘点期间变动按 `seq > start_seq` 圈定；`based_on_book_qty != 当前账面` → 409 `STOCK_CHANGED` 并返回最新盘点视图；账面 = 期初 + 期间变动。
- **对账口径**：原始实收（统计范围内已支付主单实付，按行归属店铺）；期内退款（退款发生时间落在支付日期范围内的成功退款）；累计退款（截至统计时点已成功的全部退款）；净额 = 原始实收 − 累计退款；失败退款、被拒绝/复核中的售后不冲减净额；改判同意不立即退款、不新建售后单。

---

## 5. 接口清单（共 66 个路径，完整定义见 `/api/docs`、`/api/openapi.json`）

统一响应 `{code, message, data}`；时间均为 UTC ISO 字符串（前端按 UTC+8 展示）。

- **元信息**：`GET /api/health` · `GET /api/meta`
- **认证**：`POST /api/auth/send-code`（验证码写 Redis 300s）· `POST /api/auth/register` · `POST /api/auth/login` · `POST /api/auth/switch-role` · `GET /api/auth/me`
- **目录**：`GET /api/catalog/skus` · `GET /api/catalog/skus/{sku_id}` · `GET /api/catalog/stores` · `GET /api/catalog/promotions`
- **购物车 / 结算**：`GET|DELETE /api/cart` · `POST /api/cart/items` · `PATCH|DELETE /api/cart/items/{sku_id}` · `POST /api/checkout/preview`
- **订单**：`POST /api/orders/submit` · `GET /api/orders/by-submit/{submit_id}` · `PATCH /api/orders/{order_id}/pay` · `POST /api/orders/{order_id}/close` · `POST /api/orders/{order_id}/confirm` · `GET /api/orders` · `GET /api/orders/{order_id}`
- **媒体**：`POST /api/media/upload` · `GET /api/media/{media_id}` · `GET /api/media/{media_id}/meta` · `GET /api/orders/{order_id}/media`
- **通知**：`GET /api/notifications` · `POST /api/notifications/{id}/read` · `POST /api/notifications/read-all`
- **商家**：`GET /api/merchant/dashboard` · `GET|POST /api/merchant/skus` · `PUT /api/merchant/skus/{sku_id}` · `GET /api/merchant/skus/{sku_id}/inventory` · `GET /api/merchant/orders` · `GET /api/merchant/suborders/{sub_id}` · `POST /api/merchant/suborders/{sub_id}/deliver` · `POST /api/merchant/lines/{line_id}/cancel` · `GET /api/merchant/refunds` · `POST /api/merchant/refunds/{refund_id}/retry` · `GET /api/merchant/after-sales` · `GET /api/merchant/after-sales/{as_id}` · `POST /api/merchant/after-sales/{as_id}/review|receive|refund` · `GET|POST /api/merchant/stocktakes` · `GET /api/merchant/stocktakes/{st_id}` · `POST /api/merchant/stocktakes/{st_id}/confirm`
- **买家售后**：`POST /api/after-sales/apply` · `GET /api/after-sales` · `GET /api/after-sales/{as_id}` · `POST /api/after-sales/{as_id}/appeal` · `POST /api/after-sales/{as_id}/return-ship`
- **平台运营**：`GET /api/ops/overview` · `GET /api/ops/stores` · `POST /api/ops/stores/{store_id}/status` · `GET /api/ops/reconcile` · `GET /api/ops/reconcile/orders/{order_id}` · `GET|POST /api/ops/clock` · `GET /api/ops/stats/fulfillment` · `GET /api/ops/stats/data-scale` · `GET /api/ops/import-batches` · `POST /api/ops/demo/scenario` · `GET /api/ops/audit` · `GET /api/ops/disputes` · `GET /api/ops/after-sales/{as_id}` · `POST /api/ops/disputes/{as_id}/review`

主要错误码：`401` 令牌失效、`403` 角色/店铺/资源越权（`PICKUP_CODE_INVALID`、`FORBIDDEN_STORE`）、`409` 状态冲突（`REQUOTE_REQUIRED`、`SUBMIT_ID_CONFLICT`、`STALE_VERSION`、`CHECKLIST_CHANGED`、`LINE_CANCELLED`、`ALREADY_DELIVERED`、`STOCK_CHANGED`、`INVALID_AFTER_SALE_STATE`）、`402` `REFUND_FAILED`（模拟退款失败）、`400` 参数校验。

---

## 6. 验收用例与自动化测试

### 6.1 自动化验收（对运行中的后端执行，覆盖 AT01–AT10、S1–S6 及扩展项，共 15 组）

```bash
cd backend && source .venv/bin/activate
bash scripts/seed.sh --reset --history 100000     # 建议先重置为干净数据
bash scripts/acceptance.sh                        # 默认 http://127.0.0.1:8000，可加 --base
```

最近一次运行结果：**15/15 全部通过**（报告见 `backend/reports/acceptance-*.json`、`run.log`；接口样例 `reports/samples.json`；OpenAPI `reports/openapi.json`）。覆盖：认证与验证码一次性/过期、AT01 改价与历史快照、AT02 选购与核价、AT03 优惠分摊 0.33/0.33/0.34、AT04 提交幂等与冲突、AT05 自提交付与部分撤销、AT06 缺货撤销与退款失败、AT07 整行退货（完好回补/破损不回补）、AT08 售后争议复核改判/维持、AT09 权限隔离、AT10 库存盘点与期间变动、S1–S6 场景（含跨日时钟）、媒体 ACL 与 Redis 缓存失效、对账口径与数据规模。

### 6.2 前端页面冒烟测试

`backend/reports/smoke/smoke.mjs` 使用无头浏览器（Edge/Chrome CDP）以真实登录态逐页打开 28 个路由（登录页 + 买家 8 + 商家 11 + 运营 8，覆盖详情页），检查标题渲染、失败关键字与浏览器控制台错误；最近一次：**28/28 通过，0 控制台错误**（日志 `reports/smoke/run5.log`）。运行方式：先启动后端，再以 `--remote-debugging-port=9333` 启动无头浏览器后执行 `node reports/smoke/smoke.mjs`。

### 6.3 验收功能点与页面/接口对照

| 用例 | 关键点 | 主要接口 | 前端页面 |
| --- | --- | --- | --- |
| AT01 | 商家改价不影响历史订单快照 | `PUT /api/merchant/skus/{id}`、`POST /api/checkout/preview` | 商家·规格编辑、买家·结算台 |
| AT02 | 库存变化提示、只结算勾选行 | `GET /api/catalog/skus/{id}`、`POST /api/checkout/preview` | 买家·商品详情/购物车/结算台 |
| AT03 | 优惠按行分摊 0.33/0.33/0.34 | `POST /api/checkout/preview`、`POST /api/orders/submit` | 买家·结算台、运营·订单追溯 |
| AT04 | 重复提交幂等、同提交标识不同内容冲突 | `POST /api/orders/submit` | 买家·结算台 |
| AT05 | 自提码核验、重复核销安全、取消一行只领剩余行 | `POST /api/merchant/suborders/{id}/deliver`、`POST /api/merchant/lines/{id}/cancel` | 商家·子单交付、买家·订单详情 |
| AT06 | 缺货按行实付退款、回补库存、退款失败不冲减净额、重试复用 | `POST /api/merchant/lines/{id}/cancel`、`POST /api/merchant/refunds/{id}/retry` | 商家·子单交付/退款记录 |
| AT07 | 整行退货、完好回补可售、破损不回补 | `POST /api/after-sales/apply`、`.../receive`、`.../refund` | 买家·售后详情、商家·售后详情 |
| AT08 | 拒绝→异议→复核改判（沿用原金额/不立即退款/不新建单）或维持拒绝 | `POST /api/after-sales/{id}/appeal`、`POST /api/ops/disputes/{id}/review` | 运营·争议复核 |
| AT09 | 买家/商家/运营权限隔离与金额裁剪 | 各角色接口 | 商家页面不展示其他店铺金额与主单实付 |
| AT10 | 盘点：期初 + 期间变动 = 账面；账面变化 409 重新复点 | `POST /api/merchant/stocktakes`、`.../confirm` | 商家·盘点详情 |
| S1–S6 | 跨日退款、跨日交付冲突、截止时点对账等 | `POST /api/ops/clock`、`GET /api/ops/reconcile` | 运营·业务时钟/分店对账 |

---

## 7. 常见问题

- **MongoDB 是单机（未启用副本集）能跑吗？** 可以。`run_tx()` 在无事务能力时自动退化为条件更新/补偿逻辑；但生产建议启用单节点副本集（`mongod --replSet rs0` + `rs.initiate()`）以使用多文档事务，`/api/health` 的 `transactions` 字段会显示是否为 `true`。
- **没有副本集，连接串怎么写？** `CM_MONGO_URI=mongodb://127.0.0.1:27017/`（不要带 `?replicaSet=rs0`）。
- **验证码在哪里看？** 验证码只写入 Redis `verify:email:{email}`（TTL 300 秒）并**验证成功立即删除**（一次性），连续输错 5 次自动作废，重复使用同一验证码会被拒绝。课程环境未接入真实邮件网关：发信内容写入 `mock_emails` 集合并由接口返回 `dev_code`，登录/注册页会直接显示该验证码；另设 30 秒发送冷却（`verify:cooldown`）。
- **想在不装数据库的机器上预览界面？** 仅限本地自测/演示：`pip install -r requirements-dev.txt` 后执行 `CM_TEST_MEMORY=1 python scripts/run_memory.py`（mongomock + fakeredis，进程退出数据丢失）；**正式部署请始终使用真实 MongoDB + Redis**。
- **前端为什么在 `fronted/` 目录？** 按作业要求目录命名保留；后端默认自动定位 `../fronted` 并同源托管，也可通过 `CM_FRONTEND_DIR` 指定。
- **端口/跨域**：前端与后端同源（`http://IP:8000/`），无需跨域配置；若前端单独部署到其他端口，登录页右上角/头像菜单「接口地址设置」可填写后端地址（后端已开启 CORS）。
- **修改了 `CM_JWT_SECRET` 后旧登录失效？** 是，需重新登录。
