"""针对在线服务的端到端冒烟：模拟三屏协作的齐套出餐主流程 + 领位全流程。
目标地址取环境变量 BASE（默认 http://127.0.0.1:8000）。
领位步骤会占用/释放布局桌，对同一库不可重复运行；重复运行前用
`RESET=1 DATABASE_URL=<服务端同一个库> BASE=... python tests/e2e_smoke.py` 先重置再冒烟。"""
import os
import sys
import httpx

if os.getenv("RESET") == "1":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from sqlalchemy import text
    from app.database import session_scope
    from app.seed import seed
    _TABLES = [
        "idempotency_records", "event_log", "disposal_tasks", "work_items",
        "order_lines", "order_rounds", "session_locations", "seat_plans",
        "seat_requests", "combo_members", "table_combos", "table_adjacencies",
        "dining_tables", "layout_config", "dining_sessions", "menu_dishes",
        "staff", "sim_clock",
    ]
    with session_scope() as _db:
        for _t in _TABLES:
            _db.execute(text(f"TRUNCATE TABLE {_t} RESTART IDENTITY CASCADE"))
    seed()
    print("已重置目标库（TRUNCATE + 重新种子）\n")

BASE = os.getenv("BASE", "http://127.0.0.1:8000")
c = httpx.Client(base_url=BASE, timeout=10)


def check(name, cond, detail=""):
    print(("  ✅" if cond else "  ❌"), name, detail)
    if not cond:
        check.failed += 1
check.failed = 0


def login(u):
    r = c.post("/api/auth/login", json={"username": u, "password": "123456"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


print("== 1. 开桌次与确认点单（XH01 热菜8分钟 + JD02 蒸饺2分钟，齐套策略） ==")
s = c.post("/api/sessions", json={"physical_table_no": "E2E-1"}).json()
print("  桌次:", s["code"], "物理桌仅记录:", s["physical_table_no"])
r = c.post(f"/api/sessions/{s['id']}/confirm", json={
    "dispatch_policy": "batch",
    "lines": [
        {"dish_code": "XH01", "spec": {"辣度": "微辣", "份量": "标准份"}, "qty": 1, "remark": "不要香菜"},
        {"dish_code": "JD02", "spec": {"蘸料": "姜醋", "份量": "标准份"}, "qty": 1},
    ],
})
assert r.status_code == 200, r.text
rnd = r.json()
hot_line, stm_line = rnd["lines"]
hot_id, stm_id = hot_line["items"][0]["id"], stm_line["items"][0]["id"]
check("行号稳定且带快照", hot_line["line_no"] == 1 and "不要香菜" in str(hot_line))
dish = {d["code"]: d for d in c.get("/api/dishes").json()}
check("确认即预留", dish["XH01"]["reserved"] >= 1 and dish["JD02"]["reserved"] >= 1)

print("== 2. 两工位厨师 t=0 开做，预留转耗用 ==")
hh, hs = login("chef_hot"), login("chef_stm")
c.post("/api/kitchen/start", json={"item_ids": [hot_id]}, headers=hh)
c.post("/api/kitchen/start", json={"item_ids": [stm_id]}, headers=hs)
dish = {d["code"]: d for d in c.get("/api/dishes").json()}
check("热菜预留转耗用", dish["XH01"]["consumed"] >= 1 and dish["XH01"]["reserved"] >= 0)

print("== 3. 第2分钟快菜做好但齐套暂存，传菜屏看不到 ==")
c.post("/api/clock/advance", json={"seconds": 120})
ra = login("runner_a")
board = c.get("/api/runner/board", headers=ra).json()
check("快菜暂存不可接手", board["ready_to_take"] == [])
detail = c.get(f"/api/sessions/{s['id']}").json()
jd = next(i for i in detail["not_received"] if i["dish_code"] == "JD02")
check("前台显示齐套暂存", jd["held"] is True and jd["status"] == "ready")

print("== 4. 工位限制：冷菜厨师不能操作热菜工作项 ==")
hc = login("chef_cld")
r = c.post("/api/kitchen/start", json={"item_ids": [hot_id]}, headers=hc)
check("跨工位被拒(403)", r.status_code == 403)

print("== 5. 第8分钟慢菜做好，齐套放行，一次交接两份并到桌 ==")
c.post("/api/clock/advance", json={"seconds": 360})
board = c.get("/api/runner/board", headers=ra).json()
check("两份同时可接手", len(board["ready_to_take"]) == 2)
c.post("/api/runner/handover", json={"item_ids": [hot_id, stm_id]}, headers=ra)
r = c.post("/api/runner/serve", json={"item_ids": [hot_id, stm_id]}, headers=ra)
check("两份确认到桌", r.status_code == 200 and len(r.json()["served"]) == 2)
detail = c.get(f"/api/sessions/{s['id']}").json()
check("本轮结束且顾客无未收", detail["rounds"][0]["status"] == "ended"
      and detail["not_received_count"] == 0, f"sim_now={detail['sim_now']}")

print("== 6. 关桌结账 ==")
mgr = login("manager")
r = c.post(f"/api/sessions/{s['id']}/close", headers=mgr)
check("全部轮次结束后可关桌", r.status_code == 200 and r.json()["status"] == "ended")

print("== 7. 旧桌次晚到回执被拒 ==")
r = c.post("/api/runner/handover", json={"item_ids": [hot_id]}, headers=login("runner_b"))
check("旧桌次接手拒绝(409)", r.status_code == 409)

print("== 8. 领位：拼桌 18:03 入座 + 移桌 18:08 入座 + 传菜地址重核 ==")
host = login("host")
lay = c.get("/api/seat/layout", headers=host).json()
codes = {t["code"]: t for t in lay["tables"]}
check("虚构平面图 T1-T4 就位", all(k in codes for k in ("T1", "T2", "T3", "T4")))
check("门店批准参数", lay["config"]["move_seconds"] == 300
      and any(a["a"] == "T1" and a["b"] == "T2" and a["prep_seconds"] == 180 for a in lay["adjacencies"]))

# 老客 2 人坐 T3，点一份鲜果杯（60 秒做好）
old = c.post("/api/sessions", json={"physical_table_no": "T3", "party_size": 2}).json()
r = c.post(f"/api/sessions/{old['id']}/confirm", json={
    "dispatch_policy": "immediate",
    "lines": [{"dish_code": "BG05", "spec": {"甜度": "标准糖"}, "qty": 1}],
})
assert r.status_code == 200, r.text
bg_id = r.json()["lines"][0]["items"][0]["id"]
hc = login("chef_cld")
c.post("/api/kitchen/start", json={"item_ids": [bg_id]}, headers=hc)
c.post("/api/clock/advance", json={"seconds": 60})
c.post("/api/runner/handover", json={"item_ids": [bg_id]}, headers=ra)  # 出餐单地址 T3

# 申请一：拼桌 T1+T2，准备 3 分钟后入座
req1 = c.post("/api/seat/requests", json={
    "party_size": 4, "splittable": False, "max_wait_seconds": 600, "note": "四位 18:00 到店",
}, headers=host).json()
p1 = c.post(f"/api/seat/requests/{req1['id']}/plans",
            json={"kind": "combine", "table_codes": ["T1", "T2"]}, headers=host).json()
check("拼桌方案 ETA=180s", p1["eta_seconds"] == 180)
p1 = c.post(f"/api/seat/plans/{p1['id']}/approve", headers=host).json()
check("批准后保留成员并建组合标识", p1["status"] == "preparing" and p1["combo_code"])
r = c.post(f"/api/seat/plans/{p1['id']}/seat", headers=host)
check("准备未到入座被拒(409)", r.status_code == 409)
out = c.post("/api/clock/advance", json={"seconds": 180}).json()
check("准备到点自动可入座", p1["id"] in out["seat_ready_plan_ids"])
seat1 = c.post(f"/api/seat/plans/{p1['id']}/seat", headers=host).json()
check("18:03 拼桌入座，位置=组合标识",
      seat1["session"]["current_location"] == p1["combo_code"] and seat1["session"]["party_size"] == 4)
again = c.post(f"/api/seat/plans/{p1['id']}/seat", headers=host).json()
check("重复入座回执幂等", again["duplicated"] is True and again["session"]["id"] == seat1["session"]["id"])

# 申请二：移桌 T3→T4，移动 5 分钟 + 清理 3 分钟
req2 = c.post("/api/seat/requests", json={
    "party_size": 4, "splittable": False, "max_wait_seconds": 600, "note": "第二拨四位",
}, headers=host).json()
p2 = c.post(f"/api/seat/requests/{req2['id']}/plans",
            json={"kind": "move", "from_table_code": "T3", "to_table_code": "T4"}, headers=host).json()
check("移桌方案 ETA=480s", p2["eta_seconds"] == 480)
c.post(f"/api/seat/plans/{p2['id']}/approve", headers=host)
r = c.post(f"/api/seat/plans/{p2['id']}/start-move", headers=host)
check("未同意不能移动(409)", r.status_code == 409)
c.post(f"/api/seat/plans/{p2['id']}/consent", json={"agreed": True}, headers=host)
c.post(f"/api/seat/plans/{p2['id']}/start-move", headers=host)
lay = c.get("/api/seat/layout", headers=host).json()
codes = {t["code"]: t for t in lay["tables"]}
check("移动中双占用责任", codes["T3"]["status"] == "occupied" and codes["T4"]["status"] == "reserved")
c.post("/api/clock/advance", json={"seconds": 300})
c.post(f"/api/seat/plans/{p2['id']}/arrive", headers=host)
old_view = c.get(f"/api/sessions/{old['id']}").json()
check("老客真的到 T4 才更新唯一位置", old_view["current_location"] == "T4")
lay = c.get("/api/seat/layout", headers=host).json()
check("T3 进入待清理区", "T3" in lay["cleaning"])

# 在传的鲜果杯：旧地址出餐单须重核
r = c.post("/api/runner/serve", json={"item_ids": [bg_id]}, headers=ra)
check("旧地址出餐单被拒(409)", r.status_code == 409 and "T4" in r.json()["detail"])
r = c.post("/api/runner/serve", json={"item_ids": [bg_id], "expected_addresses": {str(bg_id): "T4"}}, headers=ra)
check("重核新地址后送达", r.status_code == 200)
kb = c.get("/api/kitchen/board", headers=hc).json()
item = next(i for i in kb["items"] if i["id"] == bg_id)
check("送达地址记录为 T4", item["served_address"] == "T4")

# T3 清理 3 分钟确认后，第二拨新客 18:08 入座
t3 = next(t for t in lay["tables"] if t["code"] == "T3")
r = c.post(f"/api/seat/tables/{t3['id']}/clean-done", headers=host)
check("清理未满被拒(409)", r.status_code == 409)
c.post("/api/clock/advance", json={"seconds": 180})
c.post(f"/api/seat/tables/{t3['id']}/clean-done", headers=host)
seat2 = c.post(f"/api/seat/plans/{p2['id']}/seat", headers=host).json()
check("18:08 新客入座 T3", seat2["session"]["current_location"] == "T3")
reqs = c.get("/api/seat/requests", headers=host).json()
check("两拨新客状态均已入座", all(x["status"] == "seated" for x in reqs))

print()
print("RESULT:", "ALL PASS" if check.failed == 0 else f"{check.failed} FAILED")
sys.exit(1 if check.failed else 0)
