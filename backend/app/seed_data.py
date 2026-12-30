"""种子数据：演示账号/店铺/规格/优惠/媒体 + 一张跨店待交付样例订单 + 可按参数扩展的历史订单批次。

用法见 scripts/seed.py。历史数据按“生成参数、预计数量、实际入库数、拒绝原因”写入 import_batches。
"""
from __future__ import annotations

import html
import math
import random
import time
from datetime import datetime, timedelta, timezone

from . import config, db
from .db import biz_now, ensure_indexes
from .security import Actor, hash_password
from .services import order_service, quotes, sku_service
from .services import stock as stock_svc
from .utils import TZ8, biz_date_of, new_id

COLLECTIONS = [
    "users", "stores", "skus", "promotions", "carts", "orders", "sub_orders", "order_lines", "refunds",
    "after_sales", "stock_movements", "stocktakes", "media", "notifications", "audit_logs", "payments",
    "deliveries", "import_batches", "settings", "mock_emails",
]

DEMO_ACCOUNTS = [
    # username, password, name, email, roles, store_ids, campus, note
    ("buyer1", "Buyer@123", "林小满", "buyer1@campusmart.test", ["buyer"], [], "东校区", "买家演示账号（含一张预置跨店待交付订单）"),
    ("buyer2", "Buyer@123", "陈一诺", "buyer2@campusmart.test", ["buyer"], [], "东校区", "第二买家（并发抢购、权限隔离测试）"),
    ("buyer3", "Buyer@123", "苏晓荷", "buyer3@campusmart.test", ["buyer"], [], "西校区", "西校区买家"),
    ("shopA", "Shop@123", "周明", "shopa@campusmart.test", ["merchant"], ["S001"], "东校区", "甲店·知行书店 店主"),
    ("shopA2", "Shop@123", "何静", "shopa2@campusmart.test", ["merchant"], ["S001"], "东校区", "甲店·知行书店 店员（并发改价测试）"),
    ("shopB", "Shop@123", "苏晴", "shopb@campusmart.test", ["merchant"], ["S002"], "东校区", "乙店·拾光数码 店主"),
    ("shopC", "Shop@123", "顾北", "shopc@campusmart.test", ["merchant"], ["S003"], "西校区", "丙店·栖木生活馆 店主"),
    ("multi", "Multi@123", "张知行", "multi@campusmart.test", ["buyer", "merchant"], ["S001"], "东校区", "兼具买家与甲店店员身份，用于演示身份切换"),
    ("ops", "Ops@123", "韩清", "ops@campusmart.test", ["ops"], [], "东校区", "平台运营（对账、争议复核）"),
]

DEMO_STORES = [
    ("S001", "知行书店", "东校区", "东校区图书馆一层大厅服务台", ["pickup", "delivery"], "教材、教辅与文具，开学季备货充足。", "shopA"),
    ("S002", "拾光数码", "东校区", "东校区学生活动中心西门取货点", ["pickup", "delivery"], "数码配件与宿舍数码好物。", "shopB"),
    ("S003", "栖木生活馆", "西校区", "西校区第三食堂南侧服务点", ["pickup", "delivery"], "生活用品与日用百货。", "shopC"),
]

DEMO_PROMOS = [
    {
        "_id": "P001", "name": "开学季·跨店满100减10", "threshold": 10000, "reduce": 1000, "active": True,
        "description": "全平台跨店通用：满 ¥100.00 减 ¥10.00（结算时选择使用）",
        "start_at": datetime(2026, 1, 1, tzinfo=TZ8), "end_at": datetime(2027, 12, 31, 23, 59, 59, tzinfo=TZ8),
    },
    {
        "_id": "P002", "name": "文具满30减1", "threshold": 3000, "reduce": 100, "active": True,
        "description": "满 ¥30.00 减 ¥1.00（优惠按行原价占比分摊，前几行向下取整，余数归最后一行）",
        "start_at": datetime(2026, 1, 1, tzinfo=TZ8), "end_at": datetime(2027, 12, 31, 23, 59, 59, tzinfo=TZ8),
    },
]

# store_id, name, category, attrs, price(分), stock, 图集数量, status
DEMO_SKUS = [
    ("S001", "高等数学（第八版）上册", "教材", {"版本": "第八版", "册次": "上册"}, 6000, 40, 2),
    ("S001", "中性笔套装", "文具", {"颜色": "蓝色", "规格": "10支装"}, 3000, 30, 2),
    ("S001", "中性笔套装", "文具", {"颜色": "黑色", "规格": "10支装"}, 3000, 20, 1),
    ("S001", "线性代数（第六版）", "教材", {"版本": "第六版"}, 4500, 25, 2),
    ("S001", "大学英语综合教程 2", "教材", {"册次": "第2册"}, 5200, 18, 1),
    ("S001", "考研英语真题解析", "教材", {"科目": "英语一"}, 6800, 12, 2),
    ("S001", "活页笔记本 A5", "文具", {"颜色": "米白", "尺寸": "A5"}, 1800, 60, 1),
    ("S001", "活页笔记本 A5", "文具", {"颜色": "墨绿", "尺寸": "A5"}, 1800, 45, 1),
    ("S001", "荧光标记笔 6色", "文具", {"规格": "6色套装"}, 2200, 35, 2),
    ("S001", "几何绘图套装", "文具", {"规格": "8件套"}, 2600, 18, 2),
    ("S001", "旧版计算机基础", "教材", {"版本": "2020版"}, 2500, 6, 1, "off_shelf"),
    ("S001", "新版概率论与数理统计", "教材", {"版本": "第五版"}, 4400, 0, 1, "draft"),
    ("S002", "无线蓝牙耳机", "数码配件", {"颜色": "云白"}, 4000, 25, 2),
    ("S002", "无线蓝牙耳机", "数码配件", {"颜色": "曜黑"}, 4200, 20, 1),
    ("S002", "65W 氮化镓充电器", "数码配件", {"功率": "65W"}, 7900, 15, 1),
    ("S002", "编织数据线 Type-C", "数码配件", {"长度": "1.5m"}, 2900, 50, 1),
    ("S002", "便携充电宝 10000mAh", "数码配件", {"容量": "10000mAh"}, 8900, 12, 2),
    ("S002", "无线静音鼠标", "数码配件", {"颜色": "雾灰"}, 4900, 30, 1),
    ("S002", "机械键盘 87键", "数码配件", {"轴体": "红轴"}, 19900, 8, 2),
    ("S002", "平板电脑支架", "数码配件", {"材质": "铝合金"}, 3500, 22, 1),
    ("S002", "手机钢化膜 2片装", "数码配件", {"适配": "通用"}, 1900, 80, 1),
    ("S002", "USB-C 扩展坞 六合一", "数码配件", {"接口": "六合一"}, 12900, 10, 1),
    ("S003", "真空保温杯 480ml", "生活用品", {"颜色": "浅蓝", "容量": "480ml"}, 6900, 28, 2),
    ("S003", "桌面收纳盒 三层", "生活用品", {"规格": "三层"}, 3900, 20, 1),
    ("S003", "护眼台灯 充电款", "生活用品", {"颜色": "象牙白"}, 9900, 14, 1),
    ("S003", "纯棉方巾 3条装", "生活用品", {"规格": "3条装"}, 2500, 40, 1),
    ("S003", "衣物除味喷雾 200ml", "生活用品", {"规格": "200ml"}, 3200, 33, 1),
    ("S003", "折叠雨伞 晴雨两用", "生活用品", {"颜色": "雾蓝"}, 4300, 26, 2),
    ("S003", "香薰蜡烛 白茶味", "生活用品", {"香型": "白茶"}, 3600, 18, 1),
    ("S003", "宿舍晾衣架 10只装", "生活用品", {"规格": "10只装"}, 2800, 25, 1),
    ("S003", "电动牙刷 声波款", "生活用品", {"颜色": "薄荷绿"}, 14900, 9, 1),
    ("S003", "运动水壶 750ml", "生活用品", {"颜色": "岩灰", "容量": "750ml"}, 4600, 30, 1),
]

PALETTES = [
    ("#0f5e57", "#1f8a7a", "#d2603a"),
    ("#1d3557", "#3d6fb4", "#f2b134"),
    ("#7a3e2f", "#c76b4a", "#f6e2c3"),
    ("#2f4858", "#5a7d8c", "#f4a261"),
    ("#3c4f3c", "#6b8f71", "#f0ead2"),
    ("#4a3b5c", "#7d6a9c", "#f2d5a0"),
]


def _svg(title: str, subtitle: str, tag: str, palette: tuple[str, str, str], variant: int) -> str:
    bg1, bg2, accent = palette
    t = html.escape(title)
    s = html.escape(subtitle)
    g = html.escape(tag)
    cx = 640 if variant % 2 == 0 else 160
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600">
<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{bg1}"/><stop offset="1" stop-color="{bg2}"/></linearGradient></defs>
<rect width="800" height="600" fill="url(#g)"/>
<circle cx="{cx}" cy="110" r="170" fill="#ffffff" opacity="0.10"/>
<circle cx="{860 - cx}" cy="540" r="200" fill="#ffffff" opacity="0.07"/>
<rect x="60" y="76" width="{18 + 12 * len(tag)}" height="44" rx="22" fill="{accent}"/>
<text x="78" y="106" font-family="'Microsoft YaHei','PingFang SC','Noto Sans SC',sans-serif" font-size="22" fill="#ffffff">{g}</text>
<text x="60" y="330" font-family="'Microsoft YaHei','PingFang SC','Noto Sans SC',sans-serif" font-size="50" font-weight="700" fill="#ffffff">{t}</text>
<text x="60" y="400" font-family="'Microsoft YaHei','PingFang SC','Noto Sans SC',sans-serif" font-size="28" fill="#ffffff" opacity="0.92">{s}</text>
<rect x="60" y="460" width="110" height="8" rx="4" fill="{accent}"/>
<text x="60" y="545" font-family="'Microsoft YaHei','PingFang SC','Noto Sans SC',sans-serif" font-size="20" fill="#ffffff" opacity="0.62">学苑集市 · 示例媒体（程序生成，用于演示图集与失效提示）</text>
</svg>
"""


def _reset_collections() -> None:
    for c in COLLECTIONS:
        try:
            db.db[c].delete_many({})
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 演示数据
# ---------------------------------------------------------------------------
def seed_demo(create_sample_order: bool = True) -> dict:
    now = biz_now()
    seed_dir = config.UPLOAD_DIR / "seed"
    seed_dir.mkdir(parents=True, exist_ok=True)
    out = {"users": 0, "stores": 0, "promotions": 0, "skus": 0, "media": 0, "sample_order": None}

    users_by_name = {}
    for idx, (username, password, name, email, roles, store_ids, campus, note) in enumerate(DEMO_ACCOUNTS):
        salt, pwd_hash = hash_password(password)
        uid = f"U-DEMO-{idx + 1:02d}"
        doc = {
            "_id": uid, "username": username, "email": email, "name": name,
            "password_salt": salt, "password_hash": pwd_hash, "roles": roles, "store_ids": store_ids,
            "campus": campus, "note": note, "created_at": now - timedelta(days=120),
            "demo": True, "plain_password_hint": password,  # 仅演示账号记录口令提示，真实注册用户不保存任何口令线索
        }
        db.db.users.insert_one(doc)
        users_by_name[username] = doc
        out["users"] += 1

    for sid, name, campus, pickup_point, modes, desc, owner_username in DEMO_STORES:
        owner = users_by_name[owner_username]
        db.db.stores.insert_one(
            {
                "_id": sid, "name": name, "campus": campus, "status": "open", "pickup_point": pickup_point,
                "delivery_modes": modes, "description": desc, "owner_id": owner["_id"], "owner_name": owner["name"],
                "created_at": now - timedelta(days=110),
            }
        )
        out["stores"] += 1

    for p in DEMO_PROMOS:
        db.db.promotions.insert_one({**p, "created_at": now - timedelta(days=100)})
        out["promotions"] += 1

    stores = {s["_id"]: s for s in db.db.stores.find({})}
    for i, item in enumerate(DEMO_SKUS, start=1):
        sid, name, category, attrs, price, qty, n_img = item[:7]
        status = item[7] if len(item) > 7 else "on_sale"
        sku_id = f"K{i:03d}"
        store = stores[sid]
        palette = PALETTES[i % len(PALETTES)]
        media_ids = []
        for j in range(1, n_img + 1):
            mid = f"MD{sku_id}_{j}"
            fname = f"{sku_id}_{j}.svg"
            content = _svg(name, f"{sku_service.attrs_text(attrs)} · ¥{price / 100:.2f}", store["name"], palette, j)
            (seed_dir / fname).write_text(content, encoding="utf-8")
            db.db.media.insert_one(
                {
                    "_id": mid, "owner_type": "sku", "owner_id": sku_id, "kind": "image", "mime": "image/svg+xml",
                    "title": f"{name} 图{j}", "original_name": fname, "stored_path": f"seed/{fname}", "size": len(content.encode("utf-8")),
                    "seq": j, "visibility": "public", "store_id": sid, "acl_user_id": None,
                    "uploaded_by": "system", "uploader_name": "示例数据", "source": "程序生成的示例图片", "status": "ok", "created_at": now - timedelta(days=100),
                }
            )
            media_ids.append(mid)
            out["media"] += 1
        # S5 媒体失效样例：几何绘图套装的第 2 张图引用一个不存在的文件
        if sku_id == "K010":
            mid = "MDK010_missing"
            db.db.media.insert_one(
                {
                    "_id": mid, "owner_type": "sku", "owner_id": sku_id, "kind": "image", "mime": "image/jpeg",
                    "title": "几何绘图套装 细节图（失效引用样例）", "original_name": "k010_detail_missing.jpg",
                    "stored_path": "seed/missing_k010_detail.jpg", "size": 0, "seq": 3, "visibility": "public",
                    "store_id": sid, "acl_user_id": None, "uploaded_by": "system", "uploader_name": "示例数据",
                    "source": "演示“文件缺失/存储不可用”的引用", "status": "missing", "created_at": now - timedelta(days=100),
                }
            )
            media_ids.append(mid)
            out["media"] += 1

        doc = {
            "_id": sku_id, "store_id": sid, "store_name": store["name"], "name": name, "category": category,
            "attrs": attrs, "attrs_text": sku_service.attrs_text(attrs), "attrs_key": sku_service.spec_key(name, attrs),
            "price": price, "stock": qty, "status": status, "media_ids": media_ids, "sold_count": 0, "version": 1,
            "created_by": store.get("owner_id"), "created_at": now - timedelta(days=90), "updated_at": now - timedelta(days=90),
            "updated_by": "示例数据", "updated_by_id": "system", "seed": True,
        }
        db.db.skus.insert_one(doc)
        if qty > 0:
            stock_svc.record_movement(
                None, sku_id=sku_id, store_id=sid, mv_type="init", qty=qty, ref_id=sku_id, note="示例数据初始库存",
                operator=None, idem_key=f"init:{sku_id}", at=now - timedelta(days=90),
            )
        out["skus"] += 1

    # 预置一张跨店待交付样例订单（A-FR03/S1 首次联调）：甲店 60 元 + 乙店 40 元，共用“满100减10”，实付 90 元
    if create_sample_order:
        try:
            buyer = users_by_name["buyer1"]
            actor = Actor(user_id=buyer["_id"], username="buyer1", name=buyer["name"], role="buyer", roles=["buyer"], campus="东校区")
            items = [{"sku_id": "K001", "qty": 1}, {"sku_id": "K013", "qty": 1}]
            q = quotes.compute_quote(actor, items, "P001")
            res = order_service.submit_order_with_id(
                actor, "demo-seed-s1-" + new_id(""), [{"sku_id": l["sku_id"], "qty": l["qty"]} for l in q["lines"]],
                q["quote_hash"], "P001", q["delivery_choices"],
            )
            order_id = res["order_id"]
            order_service.pay_order(actor, order_id, "success")
            out["sample_order"] = {"order_id": order_id, "paid_amount": q["totals"]["payable"], "note": "跨店待交付样例：甲店 54 元 + 乙店 36 元"}
        except Exception as exc:  # 样例订单失败不影响基础数据
            out["sample_order"] = {"error": str(exc)[:200]}

    db.db.import_batches.insert_one(
        {
            "_id": "demo-" + now.strftime("%Y%m%d"), "kind": "demo",
            "description": "演示账号、店铺、规格、优惠、示例媒体与一张跨店待交付样例订单",
            "params": {"accounts": len(DEMO_ACCOUNTS), "stores": len(DEMO_STORES), "skus": len(DEMO_SKUS), "promotions": len(DEMO_PROMOS)},
            "expected": len(DEMO_ACCOUNTS) + len(DEMO_STORES) + len(DEMO_SKUS), "inserted": out["users"] + out["stores"] + out["skus"],
            "rejected": 0, "reasons": [], "created_at": now, "duration_ms": 0,
        }
    )
    return out


# ---------------------------------------------------------------------------
# 历史订单批次（2000 学生 × 50 笔 = 100,000 笔）
# ---------------------------------------------------------------------------
def _d(year, month, day, hour=0, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=TZ8)


def seed_history(total_orders: int = 100000, n_students: int = 2000, rng_seed: int = 20261223) -> dict:
    """批量生成历史订单（已支付为主，含缺货撤销、退货退款、待交付与未付款关闭等状态）。

    说明：
    - 每个订单为一次支付批次，含 1–2 家店铺、1–4 条订单行；优惠按统一分摊算法计算；
    - 结果按批次（按学期划分 hist-2025秋 / hist-2026春 / hist-2026秋）统计并写入 import_batches；
    - 为控制生成耗时，历史学生共用同一初始口令哈希（加盐 PBKDF2），交互账号均使用独立盐值。
    """
    t0 = time.time()
    rng = random.Random(rng_seed)
    now = biz_now()
    out = {"students": 0, "orders": 0, "batches": {}, "rejected": 0, "duration_ms": 0}
    if total_orders <= 0:
        return out

    # 1) 历史学生账号
    campus_choices = [("东校区", 0.42), ("西校区", 0.30), ("南校区", 0.28)]
    shared_salt, shared_hash = hash_password("Student@123")
    students = []
    for i in range(1, n_students + 1):
        campus = rng.choices([c[0] for c in campus_choices], weights=[c[1] for c in campus_choices], k=1)[0]
        stu = {
            "_id": f"U-STU-{i:04d}", "username": f"stu{i:04d}", "email": f"stu{i:04d}@campusmart.test",
            "name": f"学生{i:04d}", "password_salt": shared_salt, "password_hash": shared_hash,
            "roles": ["buyer"], "store_ids": [], "campus": campus, "batch": "students-hist", "demo": True,
            "created_at": _d(2025, 8, 25, 9, 0) + timedelta(minutes=i),
        }
        students.append(stu)
    db.db.users.insert_many(students, ordered=False)
    out["students"] = len(students)

    # 2) 参与历史成交的在售规格（排除演示场景新建的规格）
    skus = list(db.db.skus.find({"status": "on_sale", "demo": {"$ne": True}}))
    stores_by_id = {s["_id"]: s for s in db.db.stores.find({})}
    skus_by_store: dict[str, list[dict]] = {}
    for s in skus:
        skus_by_store.setdefault(s["store_id"], []).append(s)
    store_ids = sorted(skus_by_store.keys())
    promos = {p["_id"]: p for p in db.db.promotions.find({})}
    p100 = promos.get("P001")
    p30 = promos.get("P002")

    # 3) 支付日期分布：开学季权重高，寒暑假权重低，周末略高
    start_day = _d(2025, 9, 1)
    end_day = _d(max(2026, now.year), now.month, now.day) - timedelta(days=2)
    end_day = min(end_day, _d(2026, 12, 21)) if now.year == 2026 and now.month == 12 and now.day >= 21 else end_day
    days = [start_day + timedelta(days=i) for i in range((end_day - start_day).days + 1)]
    weights = []
    for d in days:
        w = 1.0
        if d.month in (9, 2, 3):
            w = 3.2  # 开学季
        elif d.month in (1, 7, 8):
            w = 0.45  # 寒暑假
        if d.weekday() >= 5:
            w *= 1.25
        weights.append(w)
    chosen_days = rng.choices(days, weights=weights, k=total_orders)

    orders_buf: list[dict] = []
    subs_buf: list[dict] = []
    lines_buf: list[dict] = []
    mvs_buf: list[dict] = []
    pays_buf: list[dict] = []
    deliv_buf: list[dict] = []
    refunds_buf: list[dict] = []
    as_buf: list[dict] = []
    batch_stats: dict[str, dict] = {}

    def flush():
        if orders_buf:
            db.db.orders.insert_many(orders_buf, ordered=False)
            orders_buf.clear()
        if subs_buf:
            db.db.sub_orders.insert_many(subs_buf, ordered=False)
            subs_buf.clear()
        if lines_buf:
            db.db.order_lines.insert_many(lines_buf, ordered=False)
            lines_buf.clear()
        if mvs_buf:
            db.db.stock_movements.insert_many(mvs_buf, ordered=False)
            mvs_buf.clear()
        if pays_buf:
            db.db.payments.insert_many(pays_buf, ordered=False)
            pays_buf.clear()
        if deliv_buf:
            db.db.deliveries.insert_many(deliv_buf, ordered=False)
            deliv_buf.clear()
        if refunds_buf:
            db.db.refunds.insert_many(refunds_buf, ordered=False)
            refunds_buf.clear()
        if as_buf:
            db.db.after_sales.insert_many(as_buf, ordered=False)
            as_buf.clear()

    def batch_of(pay_dt: datetime) -> str:
        if pay_dt < _d(2026, 2, 1):
            return "hist-2025秋"
        if pay_dt < _d(2026, 7, 1):
            return "hist-2026春"
        return "hist-2026秋"

    for n in range(1, total_orders + 1):
        stu = students[(n - 1) % n_students]
        day = chosen_days[n - 1]
        pay_dt = (day + timedelta(hours=rng.randint(8, 21), minutes=rng.randint(0, 59))).astimezone(timezone.utc)
        if pay_dt > now - timedelta(hours=2):
            pay_dt = now - timedelta(hours=2 + (n % 40))
        pay_date = biz_date_of(pay_dt)
        batch = batch_of(day)
        bstat = batch_stats.setdefault(batch, {"orders": 0, "paid_orders": 0, "closed_orders": 0, "lines": 0, "refunds": 0})

        # 选店与选行
        n_stores = 2 if (len(store_ids) >= 2 and rng.random() < 0.34) else 1
        chosen_stores = rng.sample(store_ids, n_stores)
        raw_lines = []
        for sid in chosen_stores:
            pool = skus_by_store[sid]
            k = 2 if (len(pool) >= 2 and rng.random() < 0.30) else 1
            for sku in rng.sample(pool, k):
                qty = 1 if rng.random() < 0.82 else 2
                raw_lines.append((sku, qty))
        if len(raw_lines) > 4:
            raw_lines = raw_lines[:4]
        raw_lines.sort(key=lambda x: (x[0]["store_id"], x[0]["_id"]))

        originals = [int(s["price"]) * q for s, q in raw_lines]
        total_original = sum(originals)
        promo = None
        if p100 and total_original >= int(p100["threshold"]):
            promo = p100
        elif p30 and total_original >= int(p30["threshold"]) and rng.random() < 0.55:
            promo = p30
        discount = min(int(promo["reduce"]), total_original) if promo else 0
        shares = quotes.allocate_discount(originals, discount)
        paid_amount = total_original - discount

        oid = f"OH{n:08d}"
        created_at = pay_dt - timedelta(seconds=rng.randint(20, 600))
        closed_unpaid = rng.random() < 0.012
        # 结果类型
        age_days = (now - pay_dt).total_seconds() / 86400.0
        r = rng.random()
        if closed_unpaid:
            outcome = "stock_fail" if r < 0.35 else "buyer_closed"
        elif age_days < 2.2:
            outcome = "pending" if r < 0.60 else "delivered"
        elif age_days < 6:
            outcome = "delivered" if r < 0.88 else ("pending" if r < 0.93 else ("cancel_one" if r < 0.975 else "return_good"))
        else:
            if r < 0.885:
                outcome = "delivered"
            elif r < 0.935:
                outcome = "cancel_one"
            elif r < 0.962:
                outcome = "return_good" if rng.random() < 0.7 else "return_damaged"
            elif r < 0.974:
                outcome = "all_cancelled"
            else:
                outcome = "delivered"

        line_count = len(raw_lines)
        sub_seq = 0
        sub_ids: dict[str, str] = {}
        store_paid: dict[str, int] = {}
        subs_local: list[dict] = []
        lines_local: list[dict] = []
        for sid in chosen_stores:
            sub_seq += 1
            sub_ids[sid] = f"SH{n:08d}{sub_seq}"

        seq = 0
        for idx, (sku, qty) in enumerate(raw_lines):
            seq += 1
            sid = sku["store_id"]
            share = shares[idx]
            paid_line = originals[idx] - share
            store_paid[sid] = store_paid.get(sid, 0) + paid_line
            lines_local.append(
                {
                    "_id": f"LH{n:08d}{seq}", "order_id": oid, "sub_id": sub_ids[sid], "store_id": sid,
                    "store_name": sku.get("store_name"), "buyer_id": stu["_id"], "buyer_name": stu["name"],
                    "campus": stu["campus"], "seq": seq, "sku_id": sku["_id"], "name_snapshot": sku["name"],
                    "attrs_snapshot": sku.get("attrs") or {}, "attrs_text": sku.get("attrs_text"),
                    "category": sku.get("category"), "image_media_id": (sku.get("media_ids") or [None])[0],
                    "unit_price": int(sku["price"]), "qty": qty, "original_amount": originals[idx],
                    "discount_share": share, "paid_amount": paid_line, "fulfill_status": "pending_payment",
                    "after_sale_id": None, "after_sale_status": None, "refunded_amount": 0, "refund_status": None,
                    "refund_id": None, "cancelled_at": None, "cancel_reason": None, "cancelled_by": None,
                    "cancelled_by_name": None, "delivered_at": None, "delivered_by": None, "delivered_by_name": None,
                    "created_at": created_at, "pay_time": None, "pay_date": None, "batch": batch,
                }
            )
        for sid in chosen_stores:
            st = stores_by_id[sid]
            subs_local.append(
                {
                    "_id": sub_ids[sid], "order_id": oid, "store_id": sid, "store_name": st.get("name"),
                    "buyer_id": stu["_id"], "buyer_name": stu["name"], "campus": stu["campus"],
                    "delivery_mode": "pickup" if rng.random() < 0.72 else "delivery",
                    "pickup_point": st.get("pickup_point"), "pickup_code": f"{rng.randint(0, 999999):06d}",
                    "fulfill_status": "pending_payment", "paid_amount": store_paid.get(sid, 0),
                    "line_count": sum(1 for l in lines_local if l["sub_id"] == sub_ids[sid]), "version": 1,
                    "pay_time": None, "pay_date": None, "created_at": created_at, "delivered_at": None,
                    "delivered_by": None, "delivered_by_name": None, "batch": batch,
                }
            )

        promo_doc = {"_id": promo["_id"], "name": promo["name"], "threshold": int(promo["threshold"]), "reduce": int(promo["reduce"])} if promo else None

        if closed_unpaid:
            is_stock_fail = outcome == "stock_fail"
            close_at = created_at + timedelta(minutes=rng.randint(15, 90))
            order_doc = {
                "_id": oid, "buyer_id": stu["_id"], "buyer_name": stu["name"], "buyer_username": stu["username"],
                "campus": stu["campus"], "submit_id": f"hist-{n}", "request_hash": "", "quote_hash": "",
                "promo": promo_doc, "total_original": total_original, "discount_total": discount,
                "paid_amount": paid_amount, "refunded_total": 0, "net_amount": 0, "status": "closed",
                "pay_status": "failed" if is_stock_fail else "closed",
                "pay_time": None, "pay_date": None, "closed_at": close_at,
                "close_reason": "stock_unavailable" if is_stock_fail else "buyer_closed",
                "last_pay_error": "支付失败：可售量不足" if is_stock_fail else None,
                "stores": [{"store_id": sid, "store_name": stores_by_id[sid]["name"], "sub_id": sub_ids[sid], "paid_amount": store_paid.get(sid, 0), "delivery_mode": "pickup"} for sid in chosen_stores],
                "store_ids": chosen_stores, "line_count": line_count, "batch": batch, "source": "history",
                "created_at": created_at,
            }
            for l in lines_local:
                l["fulfill_status"] = "closed"
            for s in subs_local:
                s["fulfill_status"] = "closed"
            pays_buf.append(
                {"_id": f"PAYH{n:08d}", "order_id": oid, "buyer_id": stu["_id"], "amount": paid_amount, "status": "failed",
                 "channel": "mock", "reason": "stock_unavailable" if is_stock_fail else "buyer_closed", "created_at": close_at,
                 "biz_date": biz_date_of(close_at), "batch": batch}
            )
            bstat["closed_orders"] += 1
        else:
            # ---- 已支付 ----
            for l in lines_local:
                l["fulfill_status"] = "pending_delivery"
                l["pay_time"] = pay_dt
                l["pay_date"] = pay_date
            for s in subs_local:
                s["fulfill_status"] = "pending_delivery"
                s["pay_time"] = pay_dt
                s["pay_date"] = pay_date
                s["version"] = 2
            for j, l in enumerate(lines_local, start=1):
                mvs_buf.append(
                    {"_id": f"MH{n:08d}{j}S", "sku_id": l["sku_id"], "store_id": l["store_id"], "type": "sale",
                     "qty": -l["qty"], "ref_order_id": oid, "ref_line_id": l["_id"], "ref_id": None,
                     "note": "支付成功，扣减可售量", "idem_key": f"sale:{l['_id']}", "operator_id": "system",
                     "operator_name": "历史导入", "created_at": pay_dt, "biz_date": pay_date, "batch": batch}
                )
            pays_buf.append(
                {"_id": f"PAYH{n:08d}", "order_id": oid, "buyer_id": stu["_id"], "amount": paid_amount, "status": "success",
                 "channel": "mock", "created_at": pay_dt, "biz_date": pay_date, "batch": batch}
            )
            refunded_total = 0
            refund_events: list[dict] = []

            def deliver_all():
                for s in subs_local:
                    s_lines = [l for l in lines_local if l["sub_id"] == s["_id"] and l["fulfill_status"] == "pending_delivery"]
                    if not s_lines:
                        continue
                    dt = pay_dt + timedelta(hours=rng.randint(2, 30))
                    dt = min(dt, now - timedelta(minutes=30))
                    for l in s_lines:
                        l["fulfill_status"] = "delivered"
                        l["delivered_at"] = dt
                        l["delivered_by"] = "system"
                        l["delivered_by_name"] = "历史导入（自提交付）"
                    s["fulfill_status"] = "delivered"
                    s["delivered_at"] = dt
                    s["delivered_by"] = "system"
                    s["delivered_by_name"] = "历史导入"
                    deliv_buf.append(
                        {"_id": f"DH{n:08d}{len(deliv_buf) % 1000}", "sub_id": s["_id"], "order_id": oid, "store_id": s["store_id"],
                         "store_name": s["store_name"], "buyer_id": stu["_id"], "mode": s["delivery_mode"],
                         "pickup_verified": s["delivery_mode"] == "pickup", "pickup_point": s.get("pickup_point"),
                         "line_ids": [l["_id"] for l in s_lines],
                         "lines": [{"line_id": l["_id"], "name": l["name_snapshot"], "attrs_text": l.get("attrs_text"), "qty": l["qty"]} for l in s_lines],
                         "operator_id": "system", "operator_name": "历史导入", "role": "merchant", "at": dt,
                         "biz_date": biz_date_of(dt), "note": None, "batch": batch}
                    )

            if outcome == "delivered":
                deliver_all()
            elif outcome == "cancel_one":
                if line_count == 1:
                    outcome = "all_cancelled"
                else:
                    deliver_all()
                    cand = rng.choice(lines_local)
                    cancel_at = max(l["delivered_at"] for l in lines_local) + timedelta(hours=rng.randint(1, 10))
                    cancel_at = min(cancel_at, now - timedelta(minutes=10))
                    cand["fulfill_status"] = "cancelled"
                    cand["cancelled_at"] = cancel_at
                    cand["cancel_reason"] = rng.choice(["开学季教材临时缺货", "供应商到货延迟", "库存盘点差异，实物不足", "运输破损无法交付"])
                    cand["cancelled_by"] = "system"
                    cand["cancelled_by_name"] = "历史导入（商家）"
                    cand["refund_status"] = "refunded"
                    rid = f"RH{n:08d}"
                    cand["refund_id"] = rid
                    cand["refunded_amount"] = cand["paid_amount"]
                    refunded_total = cand["paid_amount"]
                    refund_events.append(
                        {"_id": rid, "order_id": oid, "line_id": cand["_id"], "sub_id": cand["sub_id"], "store_id": cand["store_id"],
                         "store_name": cand["store_name"], "buyer_id": stu["_id"], "buyer_name": stu["name"],
                         "amount": cand["paid_amount"], "kind": "cancel", "status": "success", "after_sale_id": None,
                         "reason": cand["cancel_reason"], "idem_key": f"cancel:{cand['_id']}", "attempt": 1,
                         "created_at": cancel_at, "biz_date": biz_date_of(cancel_at), "pay_date": pay_date,
                         "operator_id": "system", "operator_name": "历史导入（商家）", "note": "缺货撤销：按原实付退款", "batch": batch}
                    )
                    mvs_buf.append(
                        {"_id": f"MH{n:08d}{cand['seq']}C", "sku_id": cand["sku_id"], "store_id": cand["store_id"], "type": "restock_cancel",
                         "qty": cand["qty"], "ref_order_id": oid, "ref_line_id": cand["_id"], "ref_id": None,
                         "note": f"缺货撤销，回补可售量：{cand['cancel_reason']}", "idem_key": f"restock_cancel:{cand['_id']}",
                         "operator_id": "system", "operator_name": "历史导入（商家）", "created_at": cancel_at,
                         "biz_date": biz_date_of(cancel_at), "batch": batch}
                    )
                    # 子单状态：只含被取消行 → cancelled；同时有已交付行 → delivered（其子单交付时间取交付行时间）
                    sub = next(s for s in subs_local if s["_id"] == cand["sub_id"])
                    remaining_delivered = [l for l in lines_local if l["sub_id"] == sub["_id"] and l["fulfill_status"] == "delivered"]
                    if remaining_delivered:
                        sub["fulfill_status"] = "delivered"
                        sub["delivered_at"] = max(l["delivered_at"] for l in remaining_delivered)
                    else:
                        sub["fulfill_status"] = "cancelled"
                        sub["delivered_at"] = None
                    # 该子单交付记录只保留已交付行
                    for d in deliv_buf:
                        if d["sub_id"] == sub["_id"] and d["order_id"] == oid:
                            d["line_ids"] = [l["_id"] for l in remaining_delivered]
                            d["lines"] = [x for x in d["lines"] if x["line_id"] in d["line_ids"]]
            elif outcome in ("return_good", "return_damaged"):
                deliver_all()
                cand = rng.choice(lines_local)
                as_id = f"ASH{n:08d}"
                delivered_at = cand["delivered_at"]
                applied_at = delivered_at + timedelta(hours=rng.randint(2, 20))
                reviewed_at = applied_at + timedelta(hours=rng.randint(1, 12))
                approved_at = reviewed_at
                received_at = approved_at + timedelta(hours=rng.randint(6, 30))
                refunded_at = received_at + timedelta(hours=rng.randint(1, 10))
                if refunded_at > now - timedelta(minutes=5):
                    refunded_at = now - timedelta(minutes=5)
                    received_at = min(received_at, refunded_at - timedelta(minutes=20))
                    approved_at = min(approved_at, received_at - timedelta(minutes=20))
                    reviewed_at = approved_at
                    applied_at = min(applied_at, approved_at - timedelta(minutes=20))
                damaged = outcome == "return_damaged"
                good = not damaged
                rid = f"RH{n:08d}"
                cand["after_sale_id"] = as_id
                cand["after_sale_status"] = "refunded"
                cand["refunded_amount"] = cand["paid_amount"]
                cand["refund_status"] = "refunded"
                cand["refund_id"] = rid
                refunded_total = cand["paid_amount"]
                as_reason = rng.choice(["收到的教材有印刷缺页", "商品与页面描述不符", "运输过程中外包装破损", "规格拍错，申请退货", "配件缺失无法使用"])
                refund_events.append(
                    {"_id": rid, "order_id": oid, "line_id": cand["_id"], "sub_id": cand["sub_id"], "store_id": cand["store_id"],
                     "store_name": cand["store_name"], "buyer_id": stu["_id"], "buyer_name": stu["name"],
                     "amount": cand["paid_amount"], "kind": "return", "status": "success", "after_sale_id": as_id,
                     "reason": as_reason, "idem_key": f"return:{cand['_id']}", "attempt": 1,
                     "created_at": refunded_at, "biz_date": biz_date_of(refunded_at), "pay_date": pay_date,
                     "operator_id": "system", "operator_name": "历史导入（商家）", "note": "退货退款：按原实付金额整行退回", "batch": batch}
                )
                if good:
                    mvs_buf.append(
                        {"_id": f"MH{n:08d}{cand['seq']}R", "sku_id": cand["sku_id"], "store_id": cand["store_id"], "type": "restock_return",
                         "qty": cand["qty"], "ref_order_id": oid, "ref_line_id": cand["_id"], "ref_id": as_id,
                         "note": f"退货验收完好，入库可再售（售后单 {as_id}）", "idem_key": f"restock_return:{cand['_id']}",
                         "operator_id": "system", "operator_name": "历史导入（商家）", "created_at": received_at,
                         "biz_date": biz_date_of(received_at), "batch": batch}
                    )
                else:
                    mvs_buf.append(
                        {"_id": f"MH{n:08d}{cand['seq']}D", "sku_id": cand["sku_id"], "store_id": cand["store_id"], "type": "damage",
                         "qty": 0, "ref_order_id": oid, "ref_line_id": cand["_id"], "ref_id": as_id,
                         "note": f"破损退货：保留凭证并记录处置，不增加可售数（售后单 {as_id}）", "idem_key": f"damage:{cand['_id']}",
                         "operator_id": "system", "operator_name": "历史导入（商家）", "created_at": received_at,
                         "biz_date": biz_date_of(received_at), "batch": batch}
                    )
                as_buf.append(
                    {"_id": as_id, "order_id": oid, "line_id": cand["_id"], "sub_id": cand["sub_id"], "store_id": cand["store_id"],
                     "store_name": cand["store_name"], "buyer_id": stu["_id"], "buyer_name": stu["name"], "campus": stu["campus"],
                     "reason": as_reason, "evidence_ids": [], "status": "refunded", "apply_amount": cand["paid_amount"],
                     "refund_amount": cand["paid_amount"], "conclusion": "退货退款完成，按原实付金额退回",
                     "reject_reason": None, "inspection": "damaged" if damaged else "good",
                     "inspection_note": "外包装破损、商品变形" if damaged else None, "applied_at": applied_at,
                     "reviewed_at": reviewed_at, "reviewed_by": "system", "reviewed_by_name": "历史导入（商家）",
                     "approved_at": approved_at, "received_at": received_at, "received_by": "system",
                     "received_by_name": "历史导入（商家）", "refunded_at": refunded_at, "refund_id": rid,
                     "appeal": None, "review": None,
                     "history": [
                         {"status": "pending_review", "status_label": "待审", "at": applied_at, "by_name": stu["name"], "role": "buyer", "note": "买家提交退货申请"},
                         {"status": "approved", "status_label": "待退货", "at": approved_at, "by_name": "历史导入（商家）", "role": "merchant", "note": "商家审核同意退货，待买家退回商品"},
                         {"status": "received", "status_label": "已收到退货", "at": received_at, "by_name": "历史导入（商家）", "role": "merchant", "note": "确认收到退货，验收" + ("破损，不增加可售库存" if damaged else "完好，已回补可售库存")},
                         {"status": "refunded", "status_label": "已退款", "at": refunded_at, "by_name": "历史导入（商家）", "role": "merchant", "note": "退款已退回（原实付）"},
                     ],
                     "line_snapshot": {"line_id": cand["_id"], "order_id": oid, "sub_id": cand["sub_id"], "store_id": cand["store_id"],
                                       "store_name": cand["store_name"], "sku_id": cand["sku_id"], "name": cand["name_snapshot"],
                                       "attrs_text": cand.get("attrs_text"), "qty": cand["qty"], "unit_price": cand["unit_price"],
                                       "original_amount": cand["original_amount"], "discount_share": cand["discount_share"],
                                       "paid_amount": cand["paid_amount"], "pay_time": pay_dt, "delivered_at": delivered_at,
                                       "delivered_by_name": "历史导入（自提交付）"},
                     "created_at": applied_at, "updated_at": refunded_at, "batch": batch}
                )
            elif outcome == "all_cancelled":
                cancel_at = pay_dt + timedelta(hours=rng.randint(1, 24))
                cancel_at = min(cancel_at, now - timedelta(minutes=10))
                reason = rng.choice(["店铺盘点发现全部缺货", "供应商整批未到货", "商品批次质量问题，全部下架"])
                for j, l in enumerate(lines_local, start=1):
                    l["fulfill_status"] = "cancelled"
                    l["cancelled_at"] = cancel_at
                    l["cancel_reason"] = reason
                    l["cancelled_by"] = "system"
                    l["cancelled_by_name"] = "历史导入（商家）"
                    l["refund_status"] = "refunded"
                    rid = f"RH{n:08d}{j}"
                    l["refund_id"] = rid
                    l["refunded_amount"] = l["paid_amount"]
                    refund_events.append(
                        {"_id": rid, "order_id": oid, "line_id": l["_id"], "sub_id": l["sub_id"], "store_id": l["store_id"],
                         "store_name": l["store_name"], "buyer_id": stu["_id"], "buyer_name": stu["name"],
                         "amount": l["paid_amount"], "kind": "cancel", "status": "success", "after_sale_id": None,
                         "reason": reason, "idem_key": f"cancel:{l['_id']}", "attempt": 1, "created_at": cancel_at,
                         "biz_date": biz_date_of(cancel_at), "pay_date": pay_date, "operator_id": "system",
                         "operator_name": "历史导入（商家）", "note": "缺货撤销：按原实付退款", "batch": batch}
                    )
                    mvs_buf.append(
                        {"_id": f"MH{n:08d}{j}C", "sku_id": l["sku_id"], "store_id": l["store_id"], "type": "restock_cancel",
                         "qty": l["qty"], "ref_order_id": oid, "ref_line_id": l["_id"], "ref_id": None,
                         "note": f"缺货撤销，回补可售量：{reason}", "idem_key": f"restock_cancel:{l['_id']}",
                         "operator_id": "system", "operator_name": "历史导入（商家）", "created_at": cancel_at,
                         "biz_date": biz_date_of(cancel_at), "batch": batch}
                    )
                for s in subs_local:
                    s["fulfill_status"] = "cancelled"
                refunded_total = paid_amount

            if outcome == "pending":
                order_status = "paid"
            elif refunded_total >= paid_amount and refunded_total > 0:
                order_status = "refunded"
            elif refunded_total > 0:
                order_status = "partially_refunded"
            else:
                order_status = "paid"

            order_doc = {
                "_id": oid, "buyer_id": stu["_id"], "buyer_name": stu["name"], "buyer_username": stu["username"],
                "campus": stu["campus"], "submit_id": f"hist-{n}", "request_hash": "", "quote_hash": "",
                "promo": promo_doc, "total_original": total_original, "discount_total": discount,
                "paid_amount": paid_amount, "refunded_total": refunded_total, "net_amount": paid_amount - refunded_total,
                "status": order_status, "pay_status": "paid", "pay_time": pay_dt, "pay_date": pay_date,
                "closed_at": None, "close_reason": None, "last_pay_error": None,
                "stores": [{"store_id": sid, "store_name": stores_by_id[sid]["name"], "sub_id": sub_ids[sid], "paid_amount": store_paid.get(sid, 0), "delivery_mode": "pickup"} for sid in chosen_stores],
                "store_ids": chosen_stores, "line_count": line_count, "batch": batch, "source": "history",
                "created_at": created_at,
            }
            bstat["paid_orders"] += 1
            refunds_buf.extend(refund_events)
            bstat["refunds"] += len(refund_events)

        bstat["orders"] += 1
        bstat["lines"] += line_count
        orders_buf.append(order_doc)
        subs_buf.extend(subs_local)
        lines_buf.extend(lines_local)
        out["orders"] += 1
        if len(orders_buf) >= 1500:
            flush()
    flush()

    # 4) 批次记录
    duration_ms = int((time.time() - t0) * 1000)
    for batch, st in batch_stats.items():
        db.db.import_batches.insert_one(
            {
                "_id": batch, "kind": "history", "description": f"{batch} 历史订单批次（{st['orders']} 单）",
                "params": {"total_orders": st["orders"], "students": n_students, "rng_seed": rng_seed,
                           "date_range": [days[0].strftime("%Y-%m-%d"), days[-1].strftime("%Y-%m-%d")],
                           "note": "开学季（9/2/3 月）权重 3.2，寒暑假 0.45，周末 1.25；约 1.2% 为未付款关闭"},
                "expected": st["orders"], "inserted": st["orders"], "rejected": 0,
                "reasons": [], "details": {"paid_orders": st["paid_orders"], "closed_orders": st["closed_orders"], "lines": st["lines"], "refunds": st["refunds"]},
                "created_at": biz_now(), "duration_ms": duration_ms,
            }
        )
        out["batches"][batch] = st
    out["duration_ms"] = duration_ms
    return out


def seed_all(reset: bool = True, history_orders: int = 100000, create_sample_order: bool = True) -> dict:
    if reset:
        _reset_collections()
    ensure_indexes()
    result = {"demo": seed_demo(create_sample_order), "history": seed_history(history_orders)}
    return result
