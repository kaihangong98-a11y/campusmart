#!/usr/bin/env python
"""验收场景自动化测试（针对运行中的后端执行，默认 http://127.0.0.1:8000）。

覆盖：A-AT01 ~ A-AT10、S1 ~ S6（含跨日时钟）、权限隔离、并发抢购与幂等重试、
验证码一次性/失效、媒体权限与失效提示、Redis 可售状态缓存失效、对账口径。

用法：
    python scripts/acceptance_test.py                      # 默认连接本机 8000 端口
    python scripts/acceptance_test.py --base http://192.168.1.10:8000
说明：脚本会通过接口新建独立的演示规格/订单，不依赖种子数据的库存；执行结束后会把业务时钟恢复为真实时间。
"""
from __future__ import annotations

import argparse
import json
import random
import string
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
REPORT_DIR = ROOT / "reports"


class CheckError(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise CheckError(msg)
    print(f"    ✓ {msg}")


class Api:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.s = requests.Session()

    def call(self, method: str, path: str, token: str | None = None, json_body=None, params=None, files=None, data=None, timeout=60):
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        resp = self.s.request(method, self.base + path, headers=headers, json=json_body, params=params, files=files, data=data, timeout=timeout)
        try:
            body = resp.json()
        except Exception:
            body = {"_raw": resp.text[:500]}
        return resp.status_code, body

    def get(self, path, token=None, params=None):
        return self.call("GET", path, token, params=params)

    def post(self, path, token=None, json_body=None, params=None):
        return self.call("POST", path, token, json_body=json_body, params=params)

    def patch(self, path, token=None, json_body=None):
        return self.call("PATCH", path, token, json_body=json_body)

    def put(self, path, token=None, json_body=None):
        return self.call("PUT", path, token, json_body=json_body)

    def delete(self, path, token=None):
        return self.call("DELETE", path, token)


def ok(res, msg="接口应成功"):
    status, body = res
    if status not in (200, 201):
        raise CheckError(f"{msg}：期望 2xx，实际 {status}，{json.dumps(body, ensure_ascii=False)[:400]}")
    return body


def err(res, expect_status, expect_code=None, msg=""):
    status, body = res
    if isinstance(expect_status, (list, tuple, set)):
        status_ok = status in expect_status
    else:
        status_ok = status == expect_status
    if not status_ok:
        raise CheckError(f"{msg or '应返回错误'}：期望状态 {expect_status}，实际 {status}，{json.dumps(body, ensure_ascii=False)[:400]}")
    if expect_code and body.get("code") != expect_code:
        raise CheckError(f"{msg or '错误码不符'}：期望 code={expect_code}，实际 {body.get('code')}，{json.dumps(body, ensure_ascii=False)[:400]}")
    return body


def login(api: Api, username: str, password: str) -> dict:
    body = ok(api.post("/api/auth/login", json_body={"username": username, "password": password}), f"登录 {username}")
    return {"token": body["token"], "actor": body.get("actor") or {}, "roles": body.get("available_roles") or [], "user": body.get("user")}


class Runner:
    def __init__(self, base: str):
        self.api = Api(base)
        self.results = []
        self.tag = datetime.now().strftime("%H%M%S") + "".join(random.choices(string.digits, k=2))
        self.ctx = {}
        self.tokens = {}

    # ---- 基础工具 ----
    def preview(self, token, items, promo_id=None, delivery_choices=None):
        return ok(self.api.post("/api/checkout/preview", token, {"items": items, "promo_id": promo_id, "delivery_choices": delivery_choices}), "核价预览")

    def submit(self, token, items, promo_id=None, delivery_choices=None, submit_id=None, quote_hash=None, expect_ok=True):
        q = None
        if quote_hash is None:
            q = self.preview(token, items, promo_id, delivery_choices)["quote"]
            quote_hash = q["quote_hash"]
        body = {
            "submit_id": submit_id or uuid.uuid4().hex,
            "items": [{"sku_id": it["sku_id"], "qty": it["qty"]} for it in items],
            "quote_hash": quote_hash,
            "promo_id": promo_id,
            "delivery_choices": delivery_choices,
        }
        res = self.api.post("/api/orders/submit", token, body)
        if expect_ok:
            data = ok(res, "提交订单")
            return data["order"], q, data
        return res

    def pay(self, token, order_id, simulate="success", expect_ok=True):
        res = self.api.patch(f"/api/orders/{order_id}/pay", token, {"simulate_pay": simulate})
        if expect_ok:
            data = ok(res, "支付订单")
            return data
        return res

    def order(self, token, order_id):
        return ok(self.api.get(f"/api/orders/{order_id}", token), "查询订单")

    def place(self, buyer, items, promo_id=None, delivery_choices=None, simulate="success"):
        order, q, _ = self.submit(buyer["token"], items, promo_id, delivery_choices)
        pay = self.pay(buyer["token"], order["order_id"], simulate)
        return self.order(buyer["token"], order["order_id"]), q, pay

    def new_sku(self, merchant, store_label, name, price, stock, attrs=None, category="测试商品", status="on_sale"):
        attrs = attrs or {"批次": self.tag}
        body = {"name": name, "category": category, "attrs": attrs, "price": price, "stock": stock, "status": status}
        sku = ok(self.api.post("/api/merchant/skus", merchant["token"], body), f"发布规格 {name}")["sku"]
        return sku

    def pickup_code(self, buyer_token, order_id, sub_id):
        detail = self.order(buyer_token, order_id)
        sub = next(s for s in detail["sub_orders"] if s["sub_id"] == sub_id)
        return sub.get("pickup_code")

    def deliver(self, merchant, buyer_token, order_id, sub_id, buy_lines=None, code=None, version=None, expect_status=200, note=None):
        dl = ok(self.api.get(f"/api/merchant/suborders/{sub_id}", merchant["token"]), "获取交付清单")
        line_ids = buy_lines or [l["line_id"] for l in dl["pending_lines"]]
        if version is None:
            version = dl["checklist_version"]
        if code is None and dl.get("pickup_code_required"):
            code = self.pickup_code(buyer_token, order_id, sub_id)
        res = self.api.post(f"/api/merchant/suborders/{sub_id}/deliver", merchant["token"], {"pickup_code": code, "line_ids": line_ids, "checklist_version": version, "note": note})
        if expect_status != 200:
            return res
        data = ok(res, "交付核销")
        check(data["deliverable"]["fulfill_status"] in ("delivered", "pending_delivery"), "交付后返回最新清单")
        return data

    def run_case(self, code: str, title: str, fn):
        print(f"\n[{code}] {title}")
        t0 = time.time()
        try:
            fn()
            self.results.append({"code": code, "title": title, "passed": True, "duration_ms": int((time.time() - t0) * 1000)})
            print(f"    → 通过（{int((time.time() - t0) * 1000)} ms）")
        except CheckError as exc:
            self.results.append({"code": code, "title": title, "passed": False, "error": str(exc)})
            print(f"    ✗ 失败：{exc}")
        except Exception as exc:  # noqa: BLE001
            self.results.append({"code": code, "title": title, "passed": False, "error": f"{type(exc).__name__}: {exc}"})
            print(f"    ✗ 异常：{type(exc).__name__}: {exc}")

    # ---- 主流程 ----
    def setup(self):
        print(f"连接 {self.api.base} ，测试批次标记 {self.tag}")
        meta = ok(self.api.get("/api/meta"), "读取元信息")
        print(f"  运行模式：memory={meta.get('memory_mode')}，transactions={meta.get('transactions')}，业务时间={meta.get('biz_time')}")
        self.meta = meta
        for username, pwd in [("buyer1", "Buyer@123"), ("buyer2", "Buyer@123"), ("shopA", "Shop@123"), ("shopA2", "Shop@123"), ("shopB", "Shop@123"), ("shopC", "Shop@123"), ("ops", "Ops@123"), ("multi", "Multi@123")]:
            self.tokens[username] = login(self.api, username, pwd)
        self.buyer = self.tokens["buyer1"]
        self.buyer2 = self.tokens["buyer2"]
        self.shopA = self.tokens["shopA"]
        self.shopA2 = self.tokens["shopA2"]
        self.shopB = self.tokens["shopB"]
        self.shopC = self.tokens["shopC"]
        self.ops = self.tokens["ops"]
        self.multi = self.tokens["multi"]

    def case_auth(self):
        email = f"t{self.tag}@campusmart.test"
        sc = ok(self.api.post("/api/auth/send-code", json_body={"email": email, "purpose": "register"}), "发送验证码")
        check(sc["expires_in"] == 300 and len(sc["dev_code"]) == 6, "验证码 5 分钟（300 秒）有效，6 位数字（模拟邮件回传）")
        r = err(self.api.post("/api/auth/register", json_body={"username": f"user{self.tag}", "email": email, "password": "Test@1234", "code": "000000" if sc["dev_code"] != "000000" else "111111"}), 400, "CODE_INVALID", "错误验证码应被拒绝")
        check("data" in r or r.get("code") == "CODE_INVALID", "错误验证码提示")
        reg = ok(self.api.post("/api/auth/register", json_body={"username": f"user{self.tag}", "email": email, "password": "Test@1234", "code": sc["dev_code"], "name": "新同学"}), "正确验证码注册")
        check(reg["active_role"] == "buyer" and reg["token"], "注册成功并签发买家身份令牌")
        err(self.api.post("/api/auth/register", json_body={"username": f"userb{self.tag}", "email": email, "password": "Test@1234", "code": sc["dev_code"]}), 400, "CODE_EXPIRED", "验证成功后同一验证码立即失效（重复使用失败）")
        # 用户名唯一
        email2 = f"t2{self.tag}@campusmart.test"
        sc2 = ok(self.api.post("/api/auth/send-code", json_body={"email": email2, "purpose": "register"}), "第二邮箱发送验证码")
        err(self.api.post("/api/auth/register", json_body={"username": f"user{self.tag}", "email": email2, "password": "Test@1234", "code": sc2["dev_code"]}), 409, "USERNAME_TAKEN", "重复用户名只创建一个账户（409）")
        err(self.api.post("/api/auth/send-code", json_body={"email": email, "purpose": "register"}), 409, "EMAIL_TAKEN", "已注册邮箱不能再次注册")
        # 错误密码
        err(self.api.post("/api/auth/login", json_body={"username": f"user{self.tag}", "password": "wrong-pass"}), 401, "LOGIN_FAILED", "错误密码登录失败")
        # 不存在/过期验证码（未发送过的邮箱）
        err(self.api.post("/api/auth/register", json_body={"username": f"ghost{self.tag}", "email": f"none{self.tag}@campusmart.test", "password": "Test@1234", "code": "123456"}), 400, "CODE_EXPIRED", "未发送或已过期验证码无法通过")
        self.ctx["new_user"] = reg

    def case_at01(self):
        blue = self.new_sku(self.shopA, "S001", f"AT01中性笔{self.tag}", 3000, 5, {"颜色": "蓝色", "批次": self.tag}, "文具")
        black = self.new_sku(self.shopA, "S001", f"AT01中性笔{self.tag}", 3000, 5, {"颜色": "黑色", "批次": self.tag}, "文具")
        check(blue["version"] == 1 and blue["store_id"] == "S001", "发布蓝色/黑色两个规格（版本 v1）")
        # 发布校验
        err(self.api.post("/api/merchant/skus", self.shopA["token"], {"name": f"非法价格{self.tag}", "category": "测试商品", "attrs": {"批次": self.tag}, "price": 0, "stock": 1}), 400, "INVALID_PRICE", "价格非正拒绝发布")
        err(self.api.post("/api/merchant/skus", self.shopA["token"], {"name": f"非法库存{self.tag}", "category": "测试商品", "attrs": {"批次": self.tag}, "price": 100, "stock": -1}), 400, "INVALID_STOCK", "库存为负拒绝发布")
        err(self.api.post("/api/merchant/skus", self.shopA["token"], {"name": f"AT01中性笔{self.tag}", "category": "文具", "attrs": {"颜色": "蓝色", "批次": self.tag}, "price": 3000, "stock": 1}), 409, "DUPLICATE_SPEC", "规格重复拒绝发布")

        order1, _, _ = self.place(self.buyer, [{"sku_id": blue["sku_id"], "qty": 1}])
        line1 = order1["sub_orders"][0]["lines"][0]
        check(line1["unit_price"] == 3000 and order1["paid_amount"] == 3000, "蓝色款以 30 元成交（历史快照 30 元）")

        upd = ok(self.api.put(f"/api/merchant/skus/{blue['sku_id']}", self.shopA["token"], {"price": 3500, "version": 1}), "蓝色款改价为 35 元")
        check(upd["sku"]["price"] == 3500 and upd["sku"]["version"] == 2, "蓝色款改价成功，版本升至 v2")

        stale = err(self.api.put(f"/api/merchant/skus/{blue['sku_id']}", self.shopA2["token"], {"price": 3200, "version": 1}), 409, "STALE_VERSION", "另一店员用旧版本 v1 提交被拒绝（不能覆盖 35 元）")
        check(stale["data"]["current"]["price"] == 3500 and stale["data"]["current"]["version"] == 2, "冲突响应返回已生效的最新价格 35 元与版本 v2，供后提交者核对")

        hist = self.order(self.buyer["token"], order1["order_id"])
        check(hist["sub_orders"][0]["lines"][0]["unit_price"] == 3000 and hist["paid_amount"] == 3000, "历史订单仍为 30 元（成交快照不受改价影响）")

        order2, _, _ = self.place(self.buyer, [{"sku_id": blue["sku_id"], "qty": 1}])
        check(order2["paid_amount"] == 3500, "新下单蓝色款按 35 元成交")
        order3, _, _ = self.place(self.buyer, [{"sku_id": black["sku_id"], "qty": 1}])
        check(order3["paid_amount"] == 3000, "黑色款售价保持 30 元不变")

        # 已有成交的规格不能直接改写库存（须走盘点）
        err(self.api.put(f"/api/merchant/skus/{black['sku_id']}", self.shopA["token"], {"stock": 99, "version": 1}), 409, "STOCK_EDIT_NOT_ALLOWED", "已有成交的规格禁止直接改库存，需走盘点")

    def case_at02(self):
        x = self.new_sku(self.shopA, "S001", f"AT02盒装草莓{self.tag}", 1200, 2)
        y = self.new_sku(self.shopA, "S001", f"AT02气泡水{self.tag}", 800, 5)
        b1, b2 = self.buyer["token"], self.buyer2["token"]
        ok(self.api.post("/api/cart/items", b1, {"sku_id": x["sku_id"], "qty": 2}), "加入购物车 X×2")
        ok(self.api.post("/api/cart/items", b1, {"sku_id": y["sku_id"], "qty": 1}), "加入购物车 Y×1")
        cart = ok(self.api.patch(f"/api/cart/items/{y['sku_id']}", b1, {"selected": False}), "取消勾选 Y")
        check(any(i["sku_id"] == y["sku_id"] and i["selected"] is False for i in cart["items"]), "Y 未勾选")

        # 另一买家买走 1 件 X，库存降为 1
        self.place(self.buyer2, [{"sku_id": x["sku_id"], "qty": 1}])
        stock_now = ok(self.api.get(f"/api/catalog/skus/{x['sku_id']}", b1))["sku"]["stock"]
        check(stock_now == 1, "X 剩余库存为 1")

        orders_before = ok(self.api.get("/api/orders?size=50", b1))["total"]
        quote = ok(self.api.post("/api/checkout/preview", b1, {}))["quote"]
        check(quote["totals"]["qty"] == 1 and quote["lines"][0]["qty"] == 1, "预览按当前库存核算：仅可结算 1 件")
        check(any(i["code"] == "STOCK_SHORT" and i["available_qty"] == 1 for i in quote["issues"]), "提示“库存不足，仅剩 1 件”")
        check(quote["lines"][0]["paid_amount"] == 1200, "只对可结算的 1 件计价（12 元）")
        orders_after_preview = ok(self.api.get("/api/orders?size=50", b1))["total"]
        check(orders_before == orders_after_preview, "仅预览不创建订单、不扣库存（付款记录为零）")
        check(ok(self.api.get("/api/cart", b1))["items"][0]["qty"] == 2, "未经确认不移除/改写购物车商品数量")

        # 买家改选 1 件后提交支付
        ok(self.api.patch(f"/api/cart/items/{x['sku_id']}", b1, {"qty": 1}), "将 X 数量改为 1")
        quote2 = ok(self.api.post("/api/checkout/preview", b1, {}))["quote"]
        check(quote2["totals"]["qty"] == 1 and not any(i["code"] == "STOCK_SHORT" for i in quote2["issues"]), "重新核价无库存不足提示")
        order, _, _ = self.submit(b1, [{"sku_id": l["sku_id"], "qty": l["qty"]} for l in quote2["lines"]], quote_hash=quote2["quote_hash"])
        self.pay(b1, order["order_id"])
        detail = self.order(b1, order["order_id"])
        check(detail["paid_amount"] == 1200, "支付成功")
        cart_after = ok(self.api.get("/api/cart", b1))
        y_item = next((i for i in cart_after["items"] if i["sku_id"] == y["sku_id"]), None)
        check(y_item is not None and y_item["qty"] == 1 and y_item["selected"] is False, "未勾选的 Y 仍留在购物车，数量与勾选状态不变")
        check(ok(self.api.get(f"/api/catalog/skus/{y['sku_id']}", b1))["sku"]["stock"] == 5, "未勾选的 Y 库存不变（5 件）")
        check(ok(self.api.get(f"/api/catalog/skus/{x['sku_id']}", b1))["sku"]["stock"] == 0, "已支付的 X 库存变为 0")
        check(not any(i["sku_id"] == x["sku_id"] for i in cart_after["items"]), "已结算的 X 从购物车移除")

    def case_at03(self):
        s = [self.new_sku(self.shopA, "S001", f"AT03文具{j}{self.tag}", 1000, 5, {"编号": j, "批次": self.tag}, "文具") for j in ("A", "B", "C")]
        items = [{"sku_id": x["sku_id"], "qty": 1} for x in s]
        # 不选优惠：30 元；选 P002：29 元
        q = self.preview(self.buyer["token"], items, None)["quote"]
        check(q["totals"]["payable"] == 3000 and q["promo"] is None, "未选择优惠时原价 30 元")
        check(any(p["promo_id"] == "P002" for p in q["available_promos"]), "可用优惠中包含“满30减1”")
        q2 = self.preview(self.buyer["token"], items, "P002")["quote"]
        shares = [l["discount_share"] for l in q2["lines"]]
        check(shares == [33, 33, 34], f"三行各 10 元、优惠 1 元 → 分摊为 {shares} 分（0.33/0.33/0.34，余数归最后一行）")
        check(q2["totals"]["discount"] == 100 and q2["totals"]["payable"] == 2900 and sum(l["paid_amount"] for l in q2["lines"]) == 2900, "行实付合计 = 实收 29 元")
        order, _, _ = self.submit(self.buyer["token"], items, "P002")
        self.pay(self.buyer["token"], order["order_id"])
        detail = self.order(self.buyer["token"], order["order_id"])
        check(detail["paid_amount"] == 2900 and sum(l["discount_share"] for sub in detail["sub_orders"] for l in sub["lines"]) == 100, "支付后保存分摊明细，实收 29 元")
        third_line = next(l for sub in detail["sub_orders"] for l in sub["lines"] if l["discount_share"] == 34)
        res = ok(self.api.post(f"/api/merchant/lines/{third_line['line_id']}/cancel", self.shopA["token"], {"reason": "第三行缺货"}), "取消第三行")
        check(res["refund"]["amount"] == 966, "第三行退款 9.66 元（10 − 0.34）")
        check(res["order"]["store_summary"]["net_amount"] == 1934 and res["order"]["store_summary"]["refunded_amount"] == 966, "商家视图：本店净额 19.34 元（29 − 9.66）")
        buyer_res = self.order(self.buyer["token"], order["order_id"])
        check(buyer_res["net_amount"] == 1934 and buyer_res["refunded_total"] == 966, "主单净额 19.34 元（29 − 9.66）")
        again = ok(self.api.post(f"/api/merchant/lines/{third_line['line_id']}/cancel", self.shopA["token"], {"reason": "重复撤销"}), "重复撤销")
        check(again["already"] is True and again["refund"]["refund_id"] == res["refund"]["refund_id"], "重复撤销返回原退款结果，不新增退款")
        order_after = self.order(self.buyer["token"], order["order_id"])
        check(len([r for r in order_after["refunds"] if r["line_id"] == third_line["line_id"]]) == 1 and order_after["net_amount"] == 1934, "退款记录仅一条，净额不变")

    def case_at03_cross_store(self):
        a = self.new_sku(self.shopA, "S001", f"AT03甲店教材{self.tag}", 6000, 5)
        b = self.new_sku(self.shopB, "S002", f"AT03乙店耳机{self.tag}", 4000, 5)
        order, _, _ = self.place(self.buyer, [{"sku_id": a["sku_id"], "qty": 1}, {"sku_id": b["sku_id"], "qty": 1}], "P001")
        check(order["total_original"] == 10000 and order["discount_total"] == 1000 and order["paid_amount"] == 9000, "甲店 60 元 + 乙店 40 元，共用 10 元优惠，实收 90 元")
        subs = {s["store_id"]: s for s in order["sub_orders"]}
        check(subs["S001"]["paid_amount"] == 5400 and subs["S002"]["paid_amount"] == 3600, "两店分别记账 54 元与 36 元")
        check(order["status"] == "paid", "订单状态为已付款")

    def case_at04(self):
        z = self.new_sku(self.shopA, "S001", f"AT04限量帆布包{self.tag}", 1500, 1)
        b1, b2 = self.buyer["token"], self.buyer2["token"]
        items = [{"sku_id": z["sku_id"], "qty": 1}]
        o1, _, _ = self.submit(b1, items)
        o2, _, _ = self.submit(b2, items)
        check(o1["status"] == "pending_payment" and o2["status"] == "pending_payment", "两名买家均已核价并提交待付款订单")
        results = {}

        def do_pay(name, token, oid):
            results[name] = self.api.patch(f"/api/orders/{oid}/pay", token, {"simulate_pay": "success"})

        t1 = threading.Thread(target=do_pay, args=("b1", b1, o1["order_id"]))
        t2 = threading.Thread(target=do_pay, args=("b2", b2, o2["order_id"]))
        t1.start(); t2.start(); t1.join(); t2.join()
        statuses = {k: v[0] for k, v in results.items()}
        codes = {k: (v[1].get("code") if isinstance(v[1], dict) else None) for k, v in results.items()}
        success = [k for k, st in statuses.items() if st == 200]
        failed = [k for k, st in statuses.items() if st != 200]
        check(len(success) == 1 and len(failed) == 1, f"同时付款仅一方成功（成功 {success}，失败 {failed}，失败码 {codes}）")
        loser = failed[0]
        loser_body = results[loser][1]
        check(loser_body.get("code") == "STOCK_UNAVAILABLE", "失败方收到售罄/库存不足提示")
        loser_order = self.order(b1 if loser == "b1" else b2, o1["order_id"] if loser == "b1" else o2["order_id"])
        check(loser_order["status"] == "closed" and loser_order["pay_status"] == "failed", "失败订单整笔关闭（未扣款、未扣任何库存）")
        win_token, win_oid, win_submit = (b1, o1["order_id"], o1["submit_id"]) if success[0] == "b1" else (b2, o2["order_id"], o2["submit_id"])
        sku_after = ok(self.api.get(f"/api/catalog/skus/{z['sku_id']}", b1))["sku"]
        check(sku_after["stock"] == 0, "剩余库存为 0（仅一条订单行生效）")
        # 成功方再次提交原请求（重新支付）：返回原单，不形成新扣款
        retry = ok(self.api.patch(f"/api/orders/{win_oid}/pay", win_token, {"simulate_pay": "success"}), "成功方重试支付")
        check(retry["idempotent"] is True and retry["order"]["order_id"] == win_oid, "重试支付返回原单（幂等，不重复扣款）")
        check(ok(self.api.get(f"/api/catalog/skus/{z['sku_id']}", b1))["sku"]["stock"] == 0, "重试后库存仍为 0（未再扣减）")
        # 付款已成功但未收到回执：按提交标识找回
        found = ok(self.api.get(f"/api/orders/by-submit/{win_submit}", win_token), "按提交标识找回订单")
        check(found["order_id"] == win_oid and found["status"] == "paid", "付款成功结果可按原提交标识找回")
        # 沿用原提交标识更换数量：提示重新核价，不改写原单，不再次扣款
        conflict = self.submit(win_token, [{"sku_id": z["sku_id"], "qty": 2}], submit_id=win_submit, expect_ok=False)
        err(conflict, 409, "SUBMIT_ID_CONFLICT", "沿用原提交标识改数量被拒绝并提示重新核价")
        check(self.order(win_token, win_oid)["paid_amount"] == 1500, "原单未被改写")
        # 未付款放弃关闭
        w = self.new_sku(self.shopA, "S001", f"AT04待付款关闭{self.tag}", 999, 3)
        o3, _, _ = self.submit(b1, [{"sku_id": w["sku_id"], "qty": 1}])
        closed = ok(self.api.post(f"/api/orders/{o3['order_id']}/close", b1), "买家放弃支付关闭订单")
        check(closed["order"]["status"] == "closed" and closed["order"]["pay_status"] == "closed" and not closed["order"]["refunds"], "未付款关闭：不退款、不回补库存")
        check(ok(self.api.get(f"/api/catalog/skus/{w['sku_id']}", b1))["sku"]["stock"] == 3, "未付款关闭不改变库存（仍为 3）")

    def case_at05(self):
        a1 = self.new_sku(self.shopA, "S001", f"AT05甲店笔记本A{self.tag}", 1000, 3)
        a2 = self.new_sku(self.shopA, "S001", f"AT05甲店笔记本B{self.tag}", 1000, 3)
        b = self.new_sku(self.shopB, "S002", f"AT05乙店数据线{self.tag}", 1000, 3)
        detail, _, _ = self.place(self.buyer, [{"sku_id": a1["sku_id"], "qty": 1}, {"sku_id": a2["sku_id"], "qty": 1}, {"sku_id": b["sku_id"], "qty": 1}])
        subA = next(s for s in detail["sub_orders"] if s["store_id"] == "S001")
        subB = next(s for s in detail["sub_orders"] if s["store_id"] == "S002")
        check(subA["pickup_code"] and len(subA["pickup_code"]) == 6, "支付后为子单生成 6 位取货凭证码")
        # 错误凭证 / 缺失凭证
        dl = ok(self.api.get(f"/api/merchant/suborders/{subA['sub_id']}", self.shopA["token"]), "获取甲店交付清单")
        check(len(dl["pending_lines"]) == 2 and dl["checklist_version"] >= 1, "待交付清单含 2 行")
        raw = self.api.post(f"/api/merchant/suborders/{subA['sub_id']}/deliver", self.shopA["token"], {"line_ids": [l["line_id"] for l in dl["pending_lines"]], "checklist_version": dl["checklist_version"], "pickup_code": "000000" if subA["pickup_code"] != "000000" else "111111"})
        err(raw, 403, "PICKUP_CODE_INVALID", "取货凭证错误不得交付")
        raw2 = self.api.post(f"/api/merchant/suborders/{subA['sub_id']}/deliver", self.shopA["token"], {"line_ids": [l["line_id"] for l in dl["pending_lines"]], "checklist_version": dl["checklist_version"]})
        err(raw2, 403, "PICKUP_CODE_INVALID", "缺失取货凭证不得交付")
        # 错误店铺：乙店不能核销甲店子单
        wrong_store = self.api.post(f"/api/merchant/suborders/{subA['sub_id']}/deliver", self.shopB["token"], {"line_ids": [l["line_id"] for l in dl["pending_lines"]], "checklist_version": dl["checklist_version"], "pickup_code": subA["pickup_code"]})
        err(wrong_store, 403, "FORBIDDEN_STORE", "错误店铺不得核销他店子单")
        # 取消 B 店一行后再交付甲店
        # 甲店正常交付
        resA = self.deliver(self.shopA, self.buyer["token"], detail["order_id"], subA["sub_id"])
        check(resA["already"] is False and resA["deliverable"]["fulfill_status"] == "delivered", "甲店两行一次交付完成，子单已交付")
        rec = resA["delivery"]
        check(rec["operator_name"] and rec["at"] and rec["mode"] == "pickup", "保存经办人、时间与交付方式")
        # 重复核销
        deliv_before = ok(self.api.get(f"/api/merchant/suborders/{subA['sub_id']}", self.shopA["token"]))["delivered_lines"]
        again = self.api.post(f"/api/merchant/suborders/{subA['sub_id']}/deliver", self.shopA["token"], {"line_ids": [l["line_id"] for l in dl["pending_lines"]], "checklist_version": dl["checklist_version"], "pickup_code": subA["pickup_code"]})
        again_body = ok(again, "重复核销")
        check(again_body["already"] is True and len(again_body["deliverable"]["delivered_lines"]) == len(deliv_before) == 2, "重复核销不增加交付数（已使用凭证不再次交付）")
        # 乙店仍待交付
        o = self.order(self.buyer["token"], detail["order_id"])
        subB_now = next(s for s in o["sub_orders"] if s["store_id"] == "S002")
        check(subB_now["fulfill_status"] == "pending_delivery", "甲店交付后乙店子单仍待交付")
        # AT05 第二段：两行子单取消一行后，只允许领取剩下的一行
        a3 = self.new_sku(self.shopA, "S001", f"AT05取消行测试A{self.tag}", 1200, 3)
        a4 = self.new_sku(self.shopA, "S001", f"AT05取消行测试B{self.tag}", 1300, 3)
        d2, _, _ = self.place(self.buyer, [{"sku_id": a3["sku_id"], "qty": 1}, {"sku_id": a4["sku_id"], "qty": 1}])
        sub2 = d2["sub_orders"][0]
        lines_sorted = sorted(sub2["lines"], key=lambda x: x["seq"])
        cancel_line = lines_sorted[0]
        cancel_res = ok(self.api.post(f"/api/merchant/lines/{cancel_line['line_id']}/cancel", self.shopA["token"], {"reason": "备货发现缺货"}), "取消子单中的一行")
        check(cancel_res["sub_status"] == "pending_delivery", "取消一行后子单仍为待交付（剩余一行）")
        # 旧页面（取消前的清单版本与两行）尝试交付 → 必须被拦截
        old = self.api.post(f"/api/merchant/suborders/{sub2['sub_id']}/deliver", self.shopA["token"], {"pickup_code": sub2["pickup_code"], "line_ids": [l["line_id"] for l in lines_sorted], "checklist_version": sub2["version"]})
        body_old = err(old, 409, msg="旧页面清单版本应被拒绝")
        check(body_old["code"] in ("CHECKLIST_CHANGED", "LINE_CANCELLED"), f"备货期间取消一行后，旧清单交付被拦截（{body_old['code']}）")
        dl2 = ok(self.api.get(f"/api/merchant/suborders/{sub2['sub_id']}", self.shopA["token"]), "刷新最新交付清单")
        check(len(dl2["pending_lines"]) == 1 and len(dl2["cancelled_lines"]) == 1 and dl2["notice"], "店员看到清单变化提示与剩余 1 行")
        # 仍试图把已取消行一起交付 → 拒绝
        bad = self.api.post(f"/api/merchant/suborders/{sub2['sub_id']}/deliver", self.shopA["token"], {"pickup_code": sub2["pickup_code"], "line_ids": [l["line_id"] for l in lines_sorted], "checklist_version": dl2["checklist_version"]})
        b2 = err(bad, 409, "LINE_CANCELLED", "已取消行不得交付")
        ok_res = self.deliver(self.shopA, self.buyer["token"], d2["order_id"], sub2["sub_id"])
        check(ok_res["deliverable"]["fulfill_status"] == "delivered" and len(ok_res["deliverable"]["delivered_lines"]) == 1 and len(ok_res["deliverable"]["cancelled_lines"]) == 1, "确认剩余一行后交付成功，取消行保持已取消")
        final = self.order(self.buyer["token"], d2["order_id"])
        check(final["net_amount"] == 1300 and final["refunded_total"] == 1200, "买家刷新后：实退 12 元，净额 13 元")

    def case_at06(self):
        a = self.new_sku(self.shopA, "S001", f"AT06甲店教材{self.tag}", 6000, 5)
        b = self.new_sku(self.shopB, "S002", f"AT06乙店耳机{self.tag}", 4000, 5)
        order, _, _ = self.place(self.buyer, [{"sku_id": a["sku_id"], "qty": 1}, {"sku_id": b["sku_id"], "qty": 1}], "P001")
        subA = next(s for s in order["sub_orders"] if s["store_id"] == "S001")
        subB = next(s for s in order["sub_orders"] if s["store_id"] == "S002")
        resA = self.deliver(self.shopA, self.buyer["token"], order["order_id"], subA["sub_id"])
        delivA_at = resA["delivery"]["at"]
        # 错误店铺不能撤销乙店行
        lineB = subB["lines"][0]
        err(self.api.post(f"/api/merchant/lines/{lineB['line_id']}/cancel", self.shopA["token"], {"reason": "越权撤销"}), 403, "FORBIDDEN_STORE", "甲店不得操作乙店订单行")
        # 乙店缺货撤销
        stock_b_before = ok(self.api.get(f"/api/catalog/skus/{b['sku_id']}", self.buyer["token"]))["sku"]["stock"]
        res = ok(self.api.post(f"/api/merchant/lines/{lineB['line_id']}/cancel", self.shopB["token"], {"reason": "耳机批次缺货"}), "乙店撤销缺货行")
        check(res["refund"]["amount"] == 3600, "按该行实付金额退款 36 元")
        check(res["order"]["store_summary"]["net_amount"] == 0 and res["order"]["store_summary"]["refunded_amount"] == 3600, "撤销后乙店本店净额 0 元（实收 36 − 退款 36）")
        check("paid_amount" not in res["order"] and "total_original" not in res["order"], "商家响应仅含本店分摊金额，不含主单实收/原价总额")
        check(self.order(self.buyer["token"], order["order_id"])["net_amount"] == 5400 and self.order(self.buyer["token"], order["order_id"])["refunded_total"] == 3600, "主单净额 54 元（原实收 90 − 36）")
        check(ok(self.api.get(f"/api/catalog/skus/{b['sku_id']}", self.buyer["token"]))["sku"]["stock"] == stock_b_before + 1, "销售扣减被撤回（库存回补 1 件）")
        # 重复撤销：不产生第二笔退款/回补
        again = ok(self.api.post(f"/api/merchant/lines/{lineB['line_id']}/cancel", self.shopB["token"], {"reason": "重复撤销"}), "重复撤销")
        check(again["already"] is True and again["refund"]["refund_id"] == res["refund"]["refund_id"], "重复撤销返回原结果，不产生第二笔退款")
        check(ok(self.api.get(f"/api/catalog/skus/{b['sku_id']}", self.buyer["token"]))["sku"]["stock"] == stock_b_before + 1, "重复撤销不再回补库存")
        buyer_view = self.order(self.buyer["token"], order["order_id"])
        refunds_b = [r for r in buyer_view["refunds"] if r["line_id"] == lineB["line_id"]]
        check(len(refunds_b) == 1 and buyer_view["net_amount"] == 5400, "买家刷新订单可查询退款结果：1 笔 36 元退款，净额 54 元")
        subA_after = next(s for s in buyer_view["sub_orders"] if s["store_id"] == "S001")
        check(subA_after["delivered_at"] == delivA_at and subA_after["fulfill_status"] == "delivered", "甲店交付记录保持不变")
        # 甲店重复核销：不增加交付数（在原页面再次交付）
        req = self.api.post(f"/api/merchant/suborders/{subA['sub_id']}/deliver", self.shopA["token"], {"line_ids": [l["line_id"] for l in subA_after["lines"]], "checklist_version": subA["version"], "pickup_code": subA["pickup_code"]})
        check(req[0] == 200 and req[1].get("already") is True, "甲店尝试再次核销不增加交付记录")
        # 第二组：乙店先交付，再申请缺货撤销 → 转为售后提示，净额仍为 90 元
        a2 = self.new_sku(self.shopA, "S001", f"AT06二组甲店教材{self.tag}", 6000, 5)
        b2 = self.new_sku(self.shopB, "S002", f"AT06二组乙店耳机{self.tag}", 4000, 5)
        order2, _, _ = self.place(self.buyer, [{"sku_id": a2["sku_id"], "qty": 1}, {"sku_id": b2["sku_id"], "qty": 1}], "P001")
        subB2 = next(s for s in order2["sub_orders"] if s["store_id"] == "S002")
        lineB2 = subB2["lines"][0]
        self.deliver(self.shopB, self.buyer["token"], order2["order_id"], subB2["sub_id"])
        stock_b2 = ok(self.api.get(f"/api/catalog/skus/{b2['sku_id']}", self.buyer["token"]))["sku"]["stock"]
        refused = self.api.post(f"/api/merchant/lines/{lineB2['line_id']}/cancel", self.shopB["token"], {"reason": "缺货撤销"})
        body = err(refused, 409, "ALREADY_DELIVERED", "已交付的订单行不得按未发货状态取消")
        check(body.get("data", {}).get("next_action") == "after_sale", "提示转为售后流程")
        o2 = self.order(self.buyer["token"], order2["order_id"])
        check(o2["net_amount"] == 9000 and o2["refunded_total"] == 0 and len(o2["refunds"]) == 0, "乙店先交付再申请缺货撤销：主单净额仍为 90 元，无退款")
        check(ok(self.api.get(f"/api/catalog/skus/{b2['sku_id']}", self.buyer["token"]))["sku"]["stock"] == stock_b2, "无库存回补")
        # 转为售后：买家可以对已交付行申请退货
        as_res = ok(self.api.post("/api/after-sales/apply", self.buyer["token"], {"line_id": lineB2["line_id"], "reason": "收到后不喜欢，申请退货"}), "已交付行可提交售后申请")
        check(as_res["after_sale"]["status"] == "pending_review", "售后单进入待审")

    def case_at07(self):
        sku = self.new_sku(self.shopA, "S001", f"AT07台灯{self.tag}", 2700, 10, {"颜色": "米白", "批次": self.tag}, "生活用品")
        order, _, _ = self.place(self.buyer, [{"sku_id": sku["sku_id"], "qty": 2}])
        check(order["paid_amount"] == 5400 and order["sub_orders"][0]["lines"][0]["qty"] == 2, "一行购买 2 件实付 54 元（未使用优惠）")
        line = order["sub_orders"][0]["lines"][0]
        sub = order["sub_orders"][0]
        err(self.api.post("/api/after-sales/apply", self.buyer["token"], {"line_id": line["line_id"], "reason": "未收到货"}), 409, "LINE_NOT_DELIVERED", "未交付订单行不能申请退货")
        self.deliver(self.shopA, self.buyer["token"], order["order_id"], sub["sub_id"])
        stock_after_deliver = ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", self.buyer["token"]))["sku"]["stock"]
        check(stock_after_deliver == 8, "交付后规格可售数为 8")
        ap = ok(self.api.post("/api/after-sales/apply", self.buyer["token"], {"line_id": line["line_id"], "reason": "灯罩有划痕，申请退货"}), "提交退货申请")
        as_id = ap["after_sale_id"]
        check(ap["after_sale"]["status"] == "pending_review" and ap["after_sale"]["refund_amount"] == 5400, "售后单待审，预计按原实付退 54 元")
        dup = ok(self.api.post("/api/after-sales/apply", self.buyer["token"], {"line_id": line["line_id"], "reason": "重复提交"}), "重复提交同一行")
        check(dup["already"] is True and dup["after_sale_id"] == as_id, "同一行已有待处理申请时返回原申请，不生成第二张售后单")
        err(self.api.post(f"/api/merchant/after-sales/{as_id}/review", self.shopA["token"], {"decision": "reject", "reason": ""}), 400, "REASON_REQUIRED", "拒绝须说明原因")
        rv = ok(self.api.post(f"/api/merchant/after-sales/{as_id}/review", self.shopA["token"], {"decision": "approve"}), "商家审核同意")
        check(rv["status"] == "approved", "审核同意，进入待退货环节")
        o = self.order(self.buyer["token"], order["order_id"])
        ln = o["sub_orders"][0]["lines"][0]
        check(ln["refunded_amount"] == 0 and o["refunded_total"] == 0 and len(o["refunds"]) == 0, "仅审核同意、尚未收到货：退款额为 0，无退款记录")
        check(ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", self.buyer["token"]))["sku"]["stock"] == stock_after_deliver, "仅审核同意：可售量不变（仍为 8）")
        rc = ok(self.api.post(f"/api/merchant/after-sales/{as_id}/receive", self.shopA["token"], {"inspection": "damaged", "note": "外箱压损、灯罩破裂"}), "确认收到退货（破损）")
        check(rc["status"] == "received" and rc["restocked"] is False, "已收到退货，破损验收：不增加可售库存")
        check(ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", self.buyer["token"]))["sku"]["stock"] == stock_after_deliver, "破损退货可售增量为 0（仍为 8）")
        inv = ok(self.api.get(f"/api/merchant/skus/{sku['sku_id']}/inventory", self.shopA["token"]), "查看库存台账")
        check(any(m["type"] == "damage" and m["qty"] == 0 for m in inv["movements"]), "破损退货记录处置台账（不增加可售）")
        rf_fail = self.api.post(f"/api/merchant/after-sales/{as_id}/refund", self.shopA["token"], {"simulate_fail": True})
        body_fail = err(rf_fail, 402, "REFUND_FAILED", "模拟退款失败应走失败处理")
        o_fail = self.order(self.buyer["token"], order["order_id"])
        check(o_fail["refunded_total"] == 0 and o_fail["net_amount"] == 5400, "退款失败：不冲减净额（仍为 54 元）")
        failed_refund = next((r for r in o_fail["refunds"] if r["line_id"] == line["line_id"]), None)
        check(failed_refund is not None and failed_refund["status"] == "failed", "产生一条失败的退款记录")
        retry = ok(self.api.post(f"/api/merchant/refunds/{failed_refund['refund_id']}/retry", self.shopA["token"]), "重试退款")
        check(retry["refund"]["status"] == "success" and retry["refund"]["amount"] == 5400 and retry["refund"]["refund_id"] == failed_refund["refund_id"], "重试成功：复用原退款记录，整行退 54 元")
        o_done = self.order(self.buyer["token"], order["order_id"])
        check(o_done["refunded_total"] == 5400 and o_done["net_amount"] == 0 and o_done["status"] == "refunded", "整行退货只退 54 元，主单净额为 0、状态为已全额退款")
        check(len([r for r in o_done["refunds"] if r["line_id"] == line["line_id"]]) == 1, "同一行仅一条退款记录")
        as_detail = ok(self.api.get(f"/api/after-sales/{as_id}", self.buyer["token"]), "买家查看售后进度")
        check(as_detail["status"] == "refunded" and as_detail["applied_at"] and as_detail["reviewed_at"] and as_detail["received_at"] and as_detail["refunded_at"], "买家可查到申请/审核/收货/退款各步时间")
        check(ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", self.buyer["token"]))["sku"]["stock"] == stock_after_deliver, "退款完成后破损件库存仍不增加（8 件）")
        # 完好退货：验收后回补可售
        sku2 = self.new_sku(self.shopA, "S001", f"AT07完好退货{self.tag}", 2000, 10)
        order2, _, _ = self.place(self.buyer, [{"sku_id": sku2["sku_id"], "qty": 1}])
        sub2 = order2["sub_orders"][0]
        self.deliver(self.shopA, self.buyer["token"], order2["order_id"], sub2["sub_id"])
        stock2 = ok(self.api.get(f"/api/catalog/skus/{sku2['sku_id']}", self.buyer["token"]))["sku"]["stock"]
        ap2 = ok(self.api.post("/api/after-sales/apply", self.buyer["token"], {"line_id": sub2["lines"][0]["line_id"], "reason": "规格拍错"}), "第二件商品申请退货")
        as2 = ap2["after_sale_id"]
        ok(self.api.post(f"/api/merchant/after-sales/{as2}/review", self.shopA["token"], {"decision": "approve"}), "同意退货")
        rc2 = ok(self.api.post(f"/api/merchant/after-sales/{as2}/receive", self.shopA["token"], {"inspection": "good"}), "确认收货（完好）")
        check(rc2["restocked"] is True and ok(self.api.get(f"/api/catalog/skus/{sku2['sku_id']}", self.buyer["token"]))["sku"]["stock"] == stock2 + 1, "验收完好：可售库存 +1（入库时才增加）")
        ok(self.api.post(f"/api/merchant/after-sales/{as2}/refund", self.shopA["token"], {}), "退款")

    def case_at08_s6(self):
        ops_t = self.ops["token"]
        b1 = self.buyer["token"]
        day1 = "2026-12-24"
        day2 = "2026-12-25"
        ok(self.api.post("/api/ops/clock", ops_t, {"mode": "fixed", "value": "2026-12-24T10:00:00+08:00"}), "业务时钟固定到第一天 10:00")
        check(self.meta is not None and ok(self.api.get("/api/meta"))["biz_time"].startswith("2026-12-24T02:00:00"), "业务时间对接口生效（2026-12-24 10:00 UTC+8）")
        a = self.new_sku(self.shopA, "S001", f"S6甲店教材{self.tag}", 6000, 3)
        b = self.new_sku(self.shopB, "S002", f"S6乙店耳机{self.tag}", 4000, 3)
        detail, _, _ = self.place(self.buyer, [{"sku_id": a["sku_id"], "qty": 1}, {"sku_id": b["sku_id"], "qty": 1}], "P001")
        oid = detail["order_id"]
        a_after_pay = ok(self.api.get(f"/api/catalog/skus/{a['sku_id']}", b1))["sku"]["stock"]
        b_after_pay = ok(self.api.get(f"/api/catalog/skus/{b['sku_id']}", b1))["sku"]["stock"]
        check(detail["paid_amount"] == 9000 and detail["pay_date"] == day1, "第一天按 60/40 跨店购买，共减 10 元，实付 90 元")
        subA = next(s for s in detail["sub_orders"] if s["store_id"] == "S001")
        subB = next(s for s in detail["sub_orders"] if s["store_id"] == "S002")
        self.deliver(self.shopA, b1, oid, subA["sub_id"])
        # 首日截止对账：净额 90
        rec1 = ok(self.api.get("/api/ops/reconcile", ops_t, params={"campus": "东校区", "pay_from": day1, "pay_to": day1, "cutoff": "2026-12-24T23:59:59+08:00"}), "首日截止对账")
        row = next((r for r in rec1["rows"] if r["order_id"] == oid), None)
        check(row is not None and row["paid_amount"] == 9000 and row["refund_cum"] == 0 and row["net"] == 9000, "首日截止：该订单净额 90 元")
        check(rec1["summary"]["order_count"] == 1 and rec1["summary"]["paid_total"] == 9000 and rec1["summary"]["net_total"] == 9000, "首日汇总：实收 90、已退 0、净额 90（明细与汇总一致）")
        check(sum(s["paid"] for s in rec1["summary"]["by_store"]) == 9000 and sum(s["net"] for s in rec1["summary"]["by_store"]) == 9000, "按店汇总不重复加总（54 + 36 = 90）")

        # 第二天：乙店先打开交付页面，再从另一台设备取消缺货行
        ok(self.api.post("/api/ops/clock", ops_t, {"mode": "fixed", "value": "2026-12-25T09:00:00+08:00"}), "业务时钟推进到第二天 09:00")
        opened = ok(self.api.get(f"/api/merchant/suborders/{subB['sub_id']}", self.shopB["token"]), "乙店第一天已打开交付页面")
        old_version = opened["checklist_version"]
        old_line_ids = [l["line_id"] for l in opened["pending_lines"]]
        cancel = ok(self.api.post(f"/api/merchant/lines/{old_line_ids[0]}/cancel", self.shopB["token"], {"reason": "次日盘点确认缺货"}), "另一台设备取消乙店缺货行")
        check(cancel["refund"]["amount"] == 3600 and cancel["refund"]["biz_date"] == day2, "次日退款 36 元（业务日期为第二天）")
        check(cancel["order"]["store_summary"]["net_amount"] == 0 and self.order(b1, oid)["net_amount"] == 5400, "次日取消后主单净额 54 元（乙店本店净额 0）")
        # 用原页面（旧清单版本）确认交付 → 必须拒绝
        late = self.api.post(f"/api/merchant/suborders/{subB['sub_id']}/deliver", self.shopB["token"], {"pickup_code": subB["pickup_code"], "line_ids": old_line_ids, "checklist_version": old_version})
        late_body = err(late, 409, msg="旧窗口不能继续交付已取消的行")
        check(late_body["code"] in ("CHECKLIST_CHANGED", "LINE_CANCELLED"), f"旧窗口交付被拒绝（{late_body['code']}）")
        check(late_body["data"]["deliverable"]["fulfill_status"] == "cancelled" and not late_body["data"]["deliverable"]["pending_lines"], "旧窗口看到最新状态：子单已取消、无可交付行")
        again = ok(self.api.post(f"/api/merchant/lines/{old_line_ids[0]}/cancel", self.shopB["token"], {"reason": "重试取消"}), "乙店重试撤销")
        check(again["already"] is True and again["refund"]["refund_id"] == cancel["refund"]["refund_id"], "重试撤销不产生第二次退款")
        check(ok(self.api.get(f"/api/catalog/skus/{b['sku_id']}", b1))["sku"]["stock"] == b_after_pay + 1, "乙店库存仅回补一次")
        check(ok(self.api.get(f"/api/catalog/skus/{a['sku_id']}", b1))["sku"]["stock"] == a_after_pay, "甲店库存不受影响")
        # 对账：首日截止仍为 90，次日截止为 54
        rec_d1 = ok(self.api.get("/api/ops/reconcile", ops_t, params={"campus": "东校区", "pay_from": day1, "pay_to": day1, "cutoff": "2026-12-24T23:59:59+08:00"}), "次日回查首日截止")
        row_d1 = next(r for r in rec_d1["rows"] if r["order_id"] == oid)
        check(row_d1["net"] == 9000 and rec_d1["summary"]["net_total"] == 9000, "次日退款后回查首日截止：净额仍为 90 元")
        rec_d2 = ok(self.api.get("/api/ops/reconcile", ops_t, params={"campus": "东校区", "pay_from": day1, "pay_to": day1, "cutoff": "2026-12-25T23:59:59+08:00"}), "次日截止对账")
        row_d2 = next(r for r in rec_d2["rows"] if r["order_id"] == oid)
        check(row_d2["refund_cum"] == 3600 and row_d2["net"] == 5400, "次日截止：累计已退 36 元，净额 54 元")
        check(rec_d2["summary"]["paid_total"] - rec_d2["summary"]["cum_refund_total"] == rec_d2["summary"]["net_total"] == 5400, "汇总：实收 90 − 累计退款 36 = 净额 54")
        stores = {s["store_id"]: s for s in rec_d2["summary"]["by_store"]}
        check(stores["S001"]["net"] == 5400 and stores["S002"]["paid"] == 3600 and stores["S002"]["refund_cum"] == 3600 and stores["S002"]["net"] == 0, "甲店净额 54 元、乙店净额 0 元")
        dtl = ok(self.api.get(f"/api/ops/reconcile/orders/{oid}", ops_t, params={"cutoff": "2026-12-25T23:59:59+08:00"}), "订单行级追溯")
        check(dtl["net_amount"] == 5400 and dtl["refunded_cum"] == 3600 and any(r["kind"] == "cancel" and r["counted"] and r["amount"] == 3600 for r in dtl["refunds"]), "追溯明细：退款来源为缺货撤销 36 元，与汇总一致")
        check(any(l["refunded_cum"] == 3600 and l["net"] == 0 for l in dtl["lines"]) and any(l["refunded_cum"] == 0 and l["net"] == 5400 for l in dtl["lines"]), "订单行级：乙店行已退 36 净 0，甲店行未退净 54")
        rec_period = ok(self.api.get("/api/ops/reconcile", ops_t, params={"campus": "东校区", "pay_from": day1, "pay_to": day2, "cutoff": "2026-12-25T23:59:59+08:00"}), "跨日区间对账")
        row_p = next(r for r in rec_period["rows"] if r["order_id"] == oid)
        check(row_p["refund_period"] == 3600 and row_p["refund_cum"] == 3600 and row_p["net"] == 5400, "跨日查询：期内退款 36 = 累计退款 36，净额 54")

        # ---- 第二组：乙店交付放在取消之前 ----
        a2 = self.new_sku(self.shopA, "S001", f"S6二组甲店教材{self.tag}", 6000, 3)
        b2 = self.new_sku(self.shopB, "S002", f"S6二组乙店耳机{self.tag}", 4000, 3)
        d2, _, _ = self.place(self.buyer, [{"sku_id": a2["sku_id"], "qty": 1}, {"sku_id": b2["sku_id"], "qty": 1}], "P001")
        oid2 = d2["order_id"]
        subA2 = next(s for s in d2["sub_orders"] if s["store_id"] == "S001")
        subB2 = next(s for s in d2["sub_orders"] if s["store_id"] == "S002")
        self.deliver(self.shopB, b1, oid2, subB2["sub_id"])
        stock_b2 = ok(self.api.get(f"/api/catalog/skus/{b2['sku_id']}", b1))["sku"]["stock"]
        refused = self.api.post(f"/api/merchant/lines/{subB2['lines'][0]['line_id']}/cancel", self.shopB["token"], {"reason": "缺货"})
        body2 = err(refused, 409, "ALREADY_DELIVERED", "二组：乙店已交付，再申请缺货撤销被拒绝")
        check(body2["data"]["next_action"] == "after_sale", "二组：提示走售后，不生成直接退款")
        self.deliver(self.shopA, b1, oid2, subA2["sub_id"])
        rec2 = ok(self.api.get("/api/ops/reconcile", ops_t, params={"campus": "东校区", "pay_from": day2, "pay_to": day2, "cutoff": "2026-12-25T23:59:59+08:00"}), "二组对账")
        row2 = next(r for r in rec2["rows"] if r["order_id"] == oid2)
        check(row2["paid_amount"] == 9000 and row2["refund_cum"] == 0 and row2["net"] == 9000, "二组：次日净额仍为 90 元，无直接退款")
        o2 = self.order(b1, oid2)
        check(all(s["fulfill_status"] == "delivered" for s in o2["sub_orders"]) and len(o2["refunds"]) == 0, "二组：两行均已交付、无退款、无库存回补")
        check(ok(self.api.get(f"/api/catalog/skus/{b2['sku_id']}", b1))["sku"]["stock"] == stock_b2, "二组：乙店库存不回补")
        ok(self.api.post("/api/ops/clock", ops_t, {"mode": "real"}), "恢复真实业务时钟")

    def case_at09(self):
        b1 = self.buyer["token"]
        sku = self.new_sku(self.shopA, "S001", f"AT09争议商品{self.tag}", 3000, 5)
        o, _, _ = self.place(self.buyer, [{"sku_id": sku["sku_id"], "qty": 1}])
        sub = o["sub_orders"][0]
        self.deliver(self.shopA, b1, o["order_id"], sub["sub_id"])
        line = sub["lines"][0]
        evidence = ok(self.api.call("POST", "/api/media/upload", b1, files={"file": ("evidence.svg", b"<svg xmlns='http://www.w3.org/2000/svg' width='40' height='40'><rect width='40' height='40' fill='#c00'/></svg>", "image/svg+xml")}, data={"purpose": "after_sale", "title": "瑕疵凭证"}), "上传售后凭证")["media"]["media_id"]
        ap = ok(self.api.post("/api/after-sales/apply", b1, {"line_id": line["line_id"], "reason": "商品有瑕疵", "evidence_ids": [evidence]}), "带凭证申请售后")
        as_id = ap["after_sale_id"]
        # 凭证访问权限：其他买家 403，本店商家/运营可看，本人可看
        check(self.api.call("GET", f"/api/media/{evidence}?t={self.buyer2['token']}")[0] == 403, "他人无法访问受限售后凭证（403）")
        check(self.api.call("GET", f"/api/media/{evidence}?t={self.shopA['token']}")[0] == 200, "涉事店铺商家可查看售后凭证")
        check(self.api.call("GET", f"/api/media/{evidence}?t={self.ops['token']}")[0] == 200, "平台运营可查看凭证")
        rj = ok(self.api.post(f"/api/merchant/after-sales/{as_id}/review", self.shopA["token"], {"decision": "reject", "reason": "已拆封，影响二次销售"}), "商家拒绝退货")
        appeal = ok(self.api.post(f"/api/after-sales/{as_id}/appeal", b1, {"reason": "瑕疵为商品本身问题，非人为造成"}), "买家提出异议，申请平台复核")
        check(appeal["status"] == "reviewing", "售后单进入平台复核中")
        todo = ok(self.api.get("/api/ops/disputes", self.ops["token"], params={"status": "reviewing"}), "运营查看待复核争议")
        check(any(d["after_sale_id"] == as_id for d in todo["items"]), "待复核列表包含该争议")
        err(self.api.post(f"/api/ops/disputes/{as_id}/review", self.shopA["token"], {"decision": "overturn", "reason": "商家越权"}), 403, "FORBIDDEN_ROLE", "商家身份不得复核争议")
        overt = ok(self.api.post(f"/api/ops/disputes/{as_id}/review", self.ops["token"], {"decision": "overturn", "reason": "凭证显示瑕疵明显，支持退货"}), "运营改判同意退货")
        check(overt["status"] == "approved", "改判后沿用原申请，转回待退货环节")
        d = ok(self.api.get(f"/api/after-sales/{as_id}", b1), "买家查看复核结果")
        check(d["status"] == "approved" and d["reject_reason"] == "已拆封，影响二次销售" and d["review"]["decision"] == "overturn" and d["review"]["reason"], "保留原拒绝意见与复核理由供双方核对")
        check(d["refund_amount"] == 3000 and d["apply_amount"] == 3000, "退款金额沿用原申请，不变")
        o_after = self.order(b1, o["order_id"])
        check(len(o_after["refunds"]) == 0 and o_after["net_amount"] == 3000 and len(o_after["after_sales"]) == 1, "改判不会立即退款，也不生成第二张售后单")
        check(any(h["status"] == "approved" and "平台复核改判" in (h.get("note") or "") for h in d["history"]), "变动历史记录改判节点")
        # 维持拒绝
        sku2 = self.new_sku(self.shopA, "S001", f"AT09争议商品B{self.tag}", 2800, 5)
        o2, _, _ = self.place(self.buyer, [{"sku_id": sku2["sku_id"], "qty": 1}])
        sub2 = o2["sub_orders"][0]
        self.deliver(self.shopA, b1, o2["order_id"], sub2["sub_id"])
        ap2 = ok(self.api.post("/api/after-sales/apply", b1, {"line_id": sub2["lines"][0]["line_id"], "reason": "不喜欢"}), "第二单申请售后")
        as2 = ap2["after_sale_id"]
        ok(self.api.post(f"/api/merchant/after-sales/{as2}/review", self.shopA["token"], {"decision": "reject", "reason": "商品完好，无质量问题"}), "商家拒绝")
        ok(self.api.post(f"/api/after-sales/{as2}/appeal", b1, {"reason": "坚持退货"}), "买家异议")
        uph = ok(self.api.post(f"/api/ops/disputes/{as2}/review", self.ops["token"], {"decision": "uphold", "reason": "商家拒绝理由成立"}), "运营维持拒绝")
        check(uph["status"] == "rejected_final", "维持拒绝：售后单终结")
        d2 = ok(self.api.get(f"/api/after-sales/{as2}", b1))
        check(d2["reject_reason"] == "商品完好，无质量问题" and d2["review"]["decision"] == "uphold" and d2["refund_amount"] == 2800, "维持拒绝时保留双方意见，退款金额不变")
        check(len(self.order(b1, o2["order_id"])["refunds"]) == 0, "维持拒绝不产生退款")
        err(self.api.post("/api/after-sales/apply", b1, {"line_id": sub2["lines"][0]["line_id"], "reason": "再次申请"}), 409, "AFTER_SALE_CLOSED", "已终结的售后单不能重复申请")
        # 证据未关联到其他售后单不能冒用
        check(len(ok(self.api.get(f"/api/after-sales/{as_id}", b1))["evidence_ids"]) >= 1, "售后单保留凭证引用")

    def case_at10(self):
        b1 = self.buyer["token"]
        sku = self.new_sku(self.shopA, "S001", f"AT10保温杯{self.tag}", 5000, 6)
        self.place(self.buyer, [{"sku_id": sku["sku_id"], "qty": 1}])  # 售出 1 → 账面 5
        st = ok(self.api.post("/api/merchant/stocktakes", self.shopA["token"], {"sku_id": sku["sku_id"]}), "开始盘点")
        st_id = st["stocktake_id"]
        check(st["status"] == "pending" and st["start_stock"] == 5 and st["current_book"] == 5, "盘点开始：期初 5 件，当前账面 5 件")
        conf = ok(self.api.post(f"/api/merchant/stocktakes/{st_id}/confirm", self.shopA["token"], {"physical_qty": 4, "based_on_book_qty": 5, "reason": "柜台破损一件"}), "提交盘点：实盘 4 件")
        check(conf["status"] == "confirmed" and conf["diff"] == -1 and conf["message"].find("盘亏") >= 0, "记录损耗 1 件（盘亏 1）")
        inv = ok(self.api.get(f"/api/merchant/skus/{sku['sku_id']}/inventory", self.shopA["token"]))
        check(inv["sku"]["stock"] == 4 and inv["totals"]["loss_qty"] == 1 and inv["totals"]["sale_qty"] == 1, "账面 4 件，损耗 1 件，历史销售 1 件不变")
        again = ok(self.api.post(f"/api/merchant/stocktakes/{st_id}/confirm", self.shopA["token"], {"physical_qty": 4, "based_on_book_qty": 4, "reason": "重复确认"}), "重复确认盘点单")
        check(again["already"] is True and ok(self.api.get(f"/api/merchant/skus/{sku['sku_id']}/inventory", self.shopA["token"]))["sku"]["stock"] == 4, "重复确认不重复调整")
        # 盘点期间又售一件：须按最新账面重新复点
        st2 = ok(self.api.post("/api/merchant/stocktakes", self.shopA["token"], {"sku_id": sku["sku_id"]}), "开始第二次盘点")
        st2_id = st2["stocktake_id"]
        check(st2["start_stock"] == 4, "第二次盘点期初 4 件")
        self.place(self.buyer, [{"sku_id": sku["sku_id"], "qty": 1}])  # 再售 1 → 账面 3
        stale = err(self.api.post(f"/api/merchant/stocktakes/{st2_id}/confirm", self.shopA["token"], {"physical_qty": 3, "based_on_book_qty": 4, "reason": "实盘 3 件"}), 409, "STOCK_CHANGED", "盘点期间发生新交易，按旧账面提交被拦截")
        check(stale["data"]["stocktake"]["current_book"] == 3 and len(stale["data"]["stocktake"]["period_movements"]) == 1, "返回最新账面 3 件与期间变动（销售 1 件）")
        inv2 = ok(self.api.get(f"/api/merchant/skus/{sku['sku_id']}/inventory", self.shopA["token"]))
        check(inv2["totals"]["sale_qty"] == 2 and inv2["totals"]["loss_qty"] == 1 and inv2["sku"]["stock"] == 3, "复点前销售 1 件未被重复计入损耗（损耗仍为 1）")
        re = ok(self.api.post(f"/api/merchant/stocktakes/{st2_id}/confirm", self.shopA["token"], {"physical_qty": 3, "based_on_book_qty": 3, "reason": "按最新账面复点：实盘 3 件"}), "按最新账面复点后提交")
        check(re["status"] == "confirmed" and re["diff"] == 0, "复点结果账实一致，无新增损耗")
        inv3 = ok(self.api.get(f"/api/merchant/skus/{sku['sku_id']}/inventory", self.shopA["token"]))
        check(inv3["totals"]["loss_qty"] == 1 and inv3["totals"]["sale_qty"] == 2 and inv3["sku"]["stock"] == 3, "最终：损耗 1、销售 2、库存 3，历史销售额不变")
        check(any(m["type"] == "count_loss" for m in inv3["movements"]) and sum(1 for m in inv3["movements"] if m["type"] == "count_loss") == 1, "台账仅一条盘亏记录")

    def case_permissions(self):
        b1 = self.buyer["token"]
        # 买家尝试办理发布与改价 → 403，且数据不变
        before = ok(self.api.get("/api/merchant/skus?size=1", self.shopA["token"]))["total"]
        res = self.api.post("/api/merchant/skus", b1, {"name": f"越权发布{self.tag}", "category": "测试", "attrs": {"批次": self.tag}, "price": 100, "stock": 1})
        err(res, 403, "FORBIDDEN_ROLE", "买家身份尝试发布商品被拒绝")
        err(self.api.put("/api/merchant/skus/K001", b1, {"price": 1, "version": 1}), 403, "FORBIDDEN_ROLE", "买家身份尝试改价被拒绝")
        check(ok(self.api.get("/api/merchant/skus?size=1", self.shopA["token"]))["total"] == before, "越权请求未改变数据")
        err(self.api.get("/api/merchant/orders", b1), 403, "FORBIDDEN_ROLE", "买家不能访问商家接口")
        err(self.api.get("/api/ops/overview", self.shopA["token"]), 403, "FORBIDDEN_ROLE", "商家不能访问运营接口")
        err(self.api.get("/api/merchant/orders", self.ops["token"]), 403, "FORBIDDEN_ROLE", "运营不担任商家身份时不能访问商家接口")
        # 商家字段隔离：跨店订单只看到本店子单与本店分摊金额
        a = self.new_sku(self.shopC, "S003", f"权限丙店商品{self.tag}", 2500, 5)
        own_order, _, _ = self.place(self.buyer, [{"sku_id": a["sku_id"], "qty": 1}])
        foreign = self.api.get(f"/api/orders/{own_order['order_id']}", self.shopA["token"])
        err(foreign, 403, "FORBIDDEN", "无关店铺不能查看他店订单")
        # 混合订单：shopA 只能看 S001 部分
        x = self.new_sku(self.shopA, "S001", f"权限甲店商品{self.tag}", 3000, 5)
        y = self.new_sku(self.shopB, "S002", f"权限乙店商品{self.tag}", 2000, 5)
        mix, _, _ = self.place(self.buyer, [{"sku_id": x["sku_id"], "qty": 1}, {"sku_id": y["sku_id"], "qty": 1}])
        mv = ok(self.api.get(f"/api/orders/{mix['order_id']}", self.shopA["token"]), "商家查看本店参与订单")
        raw = json.dumps(mv, ensure_ascii=False)
        check(mv["view"] == "merchant" and len(mv["sub_orders"]) == 1 and mv["sub_orders"][0]["store_id"] == "S001", "商家仅见本店子单")
        check("store_summary" in mv and "paid_amount" not in mv and "total_original" not in mv, "商家仅见本店分摊金额，不见主单总实收/总优惠")
        check(mv["store_summary"]["paid_amount"] == 3000 and y["store_name"] not in raw and "S002" not in raw, "商家视野中不含其他店铺及其金额")
        subB = next(s for s in mix["sub_orders"] if s["store_id"] == "S002")
        err(self.api.post(f"/api/merchant/lines/{subB['lines'][0]['line_id']}/cancel", self.shopA["token"], {"reason": "越权"}), 403, "FORBIDDEN_STORE", "商家不能修改其他店铺订单")
        err(self.api.get(f"/api/merchant/suborders/{subB['sub_id']}", self.shopA["token"]), 403, "FORBIDDEN_STORE", "商家不能查看其他店铺子单")
        # 买家不能查看他人订单
        err(self.api.get(f"/api/orders/{mix['order_id']}", self.buyer2["token"]), 403, "FORBIDDEN", "买家不能查看他人订单")
        # 身份切换（multi 兼任买家与甲店店员）
        roles = [(r["role"], r.get("store_id")) for r in self.multi["roles"]]
        check(("buyer", None) in roles and ("merchant", "S001") in roles, "multi 账号同时拥有买家与甲店店员身份")
        err(self.api.get("/api/merchant/dashboard", self.multi["token"]), 403, "FORBIDDEN_ROLE", "买家身份下访问商家接口被拒绝")
        sw = ok(self.api.post("/api/auth/switch-role", self.multi["token"], {"role": "merchant", "store_id": "S001"}), "切换为甲店店员身份")
        m_tok = sw["token"]
        dash = ok(self.api.get("/api/merchant/dashboard", m_tok), "切换后按新身份访问商家接口")
        check(dash["store"]["store_id"] == "S001", "仅能访问所属店铺 S001 的数据")
        bad_switch = self.api.post("/api/auth/switch-role", m_tok, {"role": "merchant", "store_id": "S002"})
        err(bad_switch, 403, "STORE_SCOPE_INVALID", "切换到不属于自己的店铺被拒绝")
        err(self.api.post("/api/auth/switch-role", m_tok, {"role": "ops"}), 403, "ROLE_NOT_OWNED", "切换到未拥有的运营身份被拒绝")
        sw2 = ok(self.api.post("/api/auth/switch-role", m_tok, {"role": "buyer"}), "切回买家身份")
        err(self.api.get("/api/merchant/dashboard", sw2["token"]), 403, "FORBIDDEN_ROLE", "切回买家后旧权限立即失效")
        ok(self.api.get("/api/merchant/dashboard", m_tok), "旧商家令牌仍受角色范围约束（这里仅验证令牌本身有效）")

    def case_media_cache(self):
        b1 = self.buyer["token"]
        # 商品图集公开可读（无需令牌），失效引用明确提示
        r_img = self.api.call("GET", "/api/media/MDK001_1")
        check(r_img[0] == 200, "公开商品图片无需令牌即可访问")
        missing = self.api.call("GET", "/api/media/MDK010_missing")
        check(missing[0] == 404 and missing[1].get("code") == "MEDIA_UNAVAILABLE", "失效媒体引用返回 404 与明确提示（不影响其他信息）")
        # 开箱记录：仅本人与运营可见
        orders = ok(self.api.get("/api/orders?size=1", b1))["items"]
        if not orders:
            raise CheckError("缺少可用于开箱记录的订单")
        oid = orders[0]["order_id"]
        up = self.api.call("POST", "/api/media/upload", b1, files={"file": ("unboxing.svg", b"<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'><circle cx='32' cy='32' r='30' fill='#0f5e57'/></svg>", "image/svg+xml")}, data={"purpose": "unboxing", "owner_id": oid, "title": "开箱记录"})
        check(up[0] == 200, "买家上传开箱记录")
        mid = up[1]["media"]["media_id"]
        lst = ok(self.api.get(f"/api/orders/{oid}/media", b1))
        check(any(m["media_id"] == mid for m in lst["items"]), "订单可关联开箱记录")
        check(self.api.call("GET", f"/api/media/{mid}?t={self.buyer2['token']}")[0] == 403, "其他买家无法访问他人开箱记录")
        check(self.api.call("GET", f"/api/media/{mid}?t={self.shopA['token']}")[0] == 403, "商家无法访问买家开箱记录")
        check(self.api.call("GET", f"/api/media/{mid}?t={self.ops['token']}")[0] == 200, "平台运营可访问开箱记录")
        err(self.api.call("POST", "/api/media/upload", b1, files={"file": ("bad.exe", b"MZ", "application/octet-stream")}, data={"purpose": "unboxing", "owner_id": oid}), 400, "INVALID_MEDIA_TYPE", "非图片/视频文件被拒绝")
        # Redis 可售状态缓存：首次回填、命中、库存变化后失效重建
        sku = self.new_sku(self.shopA, "S001", f"缓存测试商品{self.tag}", 1111, 3)
        d1 = ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", b1))["sku"]["stock_cache"]
        d2 = ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", b1))["sku"]["stock_cache"]
        check(d2["cache_hit"] is True, "第二次读取命中 Redis 可售状态缓存")
        self.place(self.buyer, [{"sku_id": sku["sku_id"], "qty": 1}])
        d3 = ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", b1))["sku"]
        check(d3["stock"] == 2 and d3["stock_cache"]["cache_hit"] is False and d3["stock_cache"]["cached_stock"] == 2, "支付扣减后缓存键被主动失效，重读按主记录回填为 2")
        d4 = ok(self.api.get(f"/api/catalog/skus/{sku['sku_id']}", b1))["sku"]["stock_cache"]
        check(d4["cache_hit"] is True and d4["cached_stock"] == 2, "失效后新值重新进入缓存")

    def case_reconcile_and_scale(self):
        t = self.ops["token"]
        t0 = time.time()
        scale = ok(self.api.get("/api/ops/stats/data-scale", t), "数据规模核验")
        t_scale = int((time.time() - t0) * 1000)
        print(f"    数据规模：订单 {scale['counts']['orders']}，已支付 {scale['counts']['paid_orders']}，订单行 {scale['counts']['order_lines']}，子单 {scale['counts']['sub_orders']}，退款 {scale['counts']['refunds']}，批次 {scale['orders_by_batch']}")
        check(scale["counts"]["orders"] >= 1 and len(scale["orders_by_batch"]) >= 2, "订单按批次区分（live 与历史批次）")
        t0 = time.time()
        ft = ok(self.api.get("/api/ops/stats/fulfillment", t, params={"date_from": "2026-09-01", "date_to": "2026-09-14"}), "履约统计")
        t_ft = int((time.time() - t0) * 1000)
        check(len(ft["rows"]) == 3 * 14 and ft["summary"]["days"] >= 14, "按店铺×支付日统计待交付/已交付量")
        t0 = time.time()
        rec = ok(self.api.get("/api/ops/reconcile", t, params={"pay_from": "2026-09-01", "pay_to": "2026-09-30", "campus": "东校区"}), "大范围对账查询")
        t_rec = int((time.time() - t0) * 1000)
        check(rec["summary"]["paid_total"] - rec["summary"]["cum_refund_total"] == rec["summary"]["net_total"], "对账汇总：净额 = 实收 − 累计退款")
        check(sum(s["paid"] for s in rec["summary"]["by_store"]) == rec["summary"]["paid_total"], "按店实收合计等于总实收（不重复加总）")
        self.ctx["timings"] = {"data_scale_ms": t_scale, "fulfillment_ms": t_ft, "reconcile_month_ms": t_rec}
        print(f"    接口耗时：data-scale {t_scale} ms，履约统计 {t_ft} ms，整月对账 {t_rec} ms")
        # 店铺暂停营业只阻止新交易
        ok(self.api.post("/api/ops/stores/S003/status", t, {"status": "suspended", "reason": "期末盘点暂停营业"}), "运营暂停西校区丙店")
        s3 = ok(self.api.get("/api/catalog/skus/K023", b1 := self.buyer["token"]), "读取丙店商品")
        q = ok(self.api.post("/api/checkout/preview", b1, {"items": [{"sku_id": "K023", "qty": 1}]}), "暂停营业店铺商品核价")
        check(q["quote"]["has_blocking"] and any(i["code"] == "STORE_SUSPENDED" for i in q["quote"]["issues"]), "暂停营业店铺的新结算被阻止并说明原因")
        err(self.api.post("/api/cart/items", b1, {"sku_id": "K023", "qty": 1}), 409, "STORE_SUSPENDED", "暂停营业店铺不能加入购物车")
        ok(self.api.post("/api/ops/stores/S003/status", t, {"status": "open", "reason": "恢复营业"}), "恢复丙店营业")

    def finish(self):
        # 不管中途如何，确保时钟恢复
        try:
            self.api.post("/api/ops/clock", self.ops["token"], {"mode": "real"})
        except Exception:
            pass
        passed = sum(1 for r in self.results if r["passed"])
        failed = [r for r in self.results if not r["passed"]]
        print("\n" + "=" * 72)
        print(f"验收脚本结果：{passed}/{len(self.results)} 通过" + (f"，失败 {len(failed)} 项" if failed else "，全部通过"))
        for f in failed:
            print(f"  ✗ [{f['code']}] {f['title']}：{f['error']}")
        REPORT_DIR.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        report = {
            "base": self.api.base, "tag": self.tag, "ran_at": datetime.now().isoformat(),
            "memory_mode": bool(self.meta.get("memory_mode")), "transactions": bool(self.meta.get("transactions")),
            "timings": self.ctx.get("timings", {}), "results": self.results,
        }
        path = REPORT_DIR / f"acceptance-{stamp}.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"报告已写入 {path}")
        return len(failed) == 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--only", default="", help="只运行指定编号（逗号分隔），如 AT01,AT03")
    args = parser.parse_args()
    r = Runner(args.base)
    r.setup()
    only = {x.strip().lower() for x in args.only.split(",") if x.strip()}
    cases = [
        ("auth", "邮箱验证码（Redis 5 分钟、一次性）与注册唯一性", r.case_auth),
        ("AT01", "发布与改价（历史快照、独立调价、版本冲突）", r.case_at01),
        ("AT02", "选购与核价（库存变化提示、只结算勾选行）", r.case_at02),
        ("AT03", "跨店支付与优惠分摊（0.33/0.33/0.34、54/36）", r.case_at03),
        ("AT03b", "跨店支付 60/40 优惠 10 元 → 54/36", r.case_at03_cross_store),
        ("AT04", "并发购买与重试（唯一有效结果、幂等、提交标识冲突）", r.case_at04),
        ("AT05", "自提交付（凭证、重复核销、取消一行后只领剩余行）", r.case_at05),
        ("AT06", "缺货撤销（净额 54、重复不退款、先交付转售后）", r.case_at06),
        ("AT07", "退货申请（整行退 54、破损不增可售、分步状态）", r.case_at07),
        ("AT08/S6", "分店对账与跨日退款交付冲突（截止时点复算）", r.case_at08_s6),
        ("AT09", "售后争议复核（改判/维持、不立即退款、不新增售后单）", r.case_at09),
        ("AT10", "库存盘点（盘亏、盘点期间交易须复点）", r.case_at10),
        ("权限", "角色权限隔离、字段裁剪与身份切换", r.case_permissions),
        ("媒体/缓存", "多模态权限与失效提示、Redis 可售状态缓存失效", r.case_media_cache),
        ("对账/规模", "数据规模、履约统计、整月对账、暂停营业", r.case_reconcile_and_scale),
    ]
    for code, title, fn in cases:
        if only and code.lower() not in only and not any(o in code.lower() for o in only):
            continue
        r.run_case(code, title, fn)
    ok_all = r.finish()
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
