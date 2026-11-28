"""领位场景测试：布局、拼桌、移桌、入座交接与传菜地址重核。

时间线约定：模拟 0 秒 = 18:00。门店批准参数：拼接准备 180 秒（3 分钟）、
移桌 300 秒（5 分钟）、清理 180 秒（3 分钟）；新客能等 600 秒（10 分钟）。
因此拼桌 18:03（t=180）可入座、移客腾桌 18:08（t=480）可入座。
"""
from tests.conftest import (
    act,
    advance,
    confirm_round,
    h,
    layout,
    make_request,
    make_session,
    propose,
    table_of,
)


def _request_status(client, host, request_id):
    rows = client.get("/api/seat/requests", headers=h(host)).json()
    return next(r for r in rows if r["id"] == request_id)


def _plan_status(client, host, plan_id):
    for r in client.get("/api/seat/requests", headers=h(host)).json():
        for p in r["plans"]:
            if p["id"] == plan_id:
                return p
    raise AssertionError("plan not found")


# 1. 拼桌路径：18:00 批准保留，准备 3 分钟，18:03 入座；组合标识贯穿
def test_combine_plan_full_flow_seats_at_1803(client, tokens):
    host = tokens["host"]
    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"], {"kind": "combine", "table_codes": ["T1", "T2"]})
    assert plan["eta_seconds"] == 180  # 门店批准的拼接准备 3 分钟
    assert plan["status"] == "proposed"
    # 提出时只是方案，不锁桌
    lay = layout(client, host)
    assert table_of(lay, "T1")["status"] == "free"

    plan = act(client, host, plan["id"], "approve")
    assert plan["status"] == "preparing"
    assert plan["combo_code"] == "C-1"  # 组合标识
    assert plan["prep_ready_at"] == 180
    lay = layout(client, host)
    for code in ("T1", "T2"):
        assert table_of(lay, code)["status"] == "reserved"  # 批准后保留目标桌
        assert table_of(lay, code)["combo_code"] == "C-1"

    # 准备未到时不能入座（18:03 前）
    r = client.post(f"/api/seat/plans/{plan['id']}/seat", headers=h(host))
    assert r.status_code == 409
    # 推进 3 分钟到 18:03：准备完成，方案可入座
    out = advance(client, 180)
    assert out["seat_ready_plan_ids"] == [plan["id"]]
    assert _plan_status(client, host, plan["id"])["status"] == "ready"

    r = client.post(f"/api/seat/plans/{plan['id']}/seat", headers=h(host))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["duplicated"] is False
    sess = body["session"]
    assert sess["party_size"] == 4
    assert sess["current_location"] == "C-1"  # 唯一位置 = 组合标识
    assert sess["location_history"] == [{"label": "C-1", "from_ts": 180, "to_ts": None}]
    lay = layout(client, host)
    for code in ("T1", "T2"):
        t = table_of(lay, code)
        assert t["status"] == "occupied"
        assert t["current_session"]["id"] == sess["id"]
    assert _request_status(client, host, req["id"])["status"] == "seated"  # 新客状态


# 2. 移桌路径：同意→移动 5 分钟→老客到 T4→T3 清理 3 分钟→18:08 新客入座
def test_move_plan_full_flow_seats_at_1808(client, tokens):
    host = tokens["host"]
    old = make_session(client, "T3", party_size=2)  # 老客 2 人坐 4 人桌 T3
    lay = layout(client, host)
    assert table_of(lay, "T3")["current_session"]["code"] == old["code"]

    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"],
                   {"kind": "move", "from_table_code": "T3", "to_table_code": "T4"})
    assert plan["eta_seconds"] == 480  # 移动 5 分钟 + 清理 3 分钟
    assert plan["move_session_code"] == old["code"]

    plan = act(client, host, plan["id"], "approve")
    assert plan["status"] == "approved"
    assert table_of(layout(client, host), "T4")["status"] == "reserved"  # 批准后只保留目的桌

    # 未获老客同意不能开始移动
    r = client.post(f"/api/seat/plans/{plan['id']}/start-move", headers=h(host))
    assert r.status_code == 409
    r = client.post(f"/api/seat/plans/{plan['id']}/consent", json={"agreed": True}, headers=h(host))
    assert r.json()["status"] == "consented"

    plan = act(client, host, plan["id"], "start-move")
    assert plan["status"] == "moving"
    lay = layout(client, host)
    # 移动中：原位置与目的桌各有占用责任
    assert table_of(lay, "T3")["status"] == "occupied"
    assert table_of(lay, "T3")["move_role"] == "moving_out"
    assert table_of(lay, "T4")["status"] == "reserved"
    assert table_of(lay, "T4")["move_role"] == "incoming"
    # 移动中方案不可取消
    r = client.post(f"/api/seat/plans/{plan['id']}/cancel", json={"reason": "x"}, headers=h(host))
    assert r.status_code == 409

    # 移动未满 5 分钟，老客还没真的到，不能确认
    advance(client, 120)
    r = client.post(f"/api/seat/plans/{plan['id']}/arrive", headers=h(host))
    assert r.status_code == 409
    advance(client, 180)  # t=300 = 18:05
    plan = act(client, host, plan["id"], "arrive")
    assert plan["status"] == "clearing"

    # 老客真的到 T4 才更新唯一位置；历史位置保留
    sess = client.get(f"/api/sessions/{old['id']}").json()
    assert sess["current_location"] == "T4"
    assert [(l["label"], l["to_ts"]) for l in sess["location_history"]] == [("T3", 300), ("T4", None)]
    lay = layout(client, host)
    assert table_of(lay, "T3")["status"] == "cleaning"  # 待清理区
    assert lay["cleaning"] == ["T3"]
    assert table_of(lay, "T4")["status"] == "occupied"
    assert table_of(lay, "T4")["current_session"]["code"] == old["code"]

    # 清理未满 3 分钟不能确认
    t3_id = table_of(lay, "T3")["id"]
    advance(client, 60)
    r = client.post(f"/api/seat/tables/{t3_id}/clean-done", headers=h(host))
    assert r.status_code == 409
    advance(client, 120)  # t=480 = 18:08
    r = client.post(f"/api/seat/tables/{t3_id}/clean-done", headers=h(host))
    assert r.status_code == 200, r.text
    assert _plan_status(client, host, plan["id"])["status"] == "ready"
    assert table_of(layout(client, host), "T3")["status"] == "reserved"  # 保留给新客

    r = client.post(f"/api/seat/plans/{plan['id']}/seat", headers=h(host))
    sess = r.json()["session"]
    assert sess["current_location"] == "T3"
    assert sess["party_size"] == 4
    assert table_of(layout(client, host), "T3")["status"] == "occupied"
    assert _request_status(client, host, req["id"])["status"] == "seated"


# 3. T4 被抢：方案未批准（未锁定）时目的桌被他人开桌占用，批准整组被阻止
def test_t4_snatched_before_approval_blocks_plan(client, tokens):
    host = tokens["host"]
    old = make_session(client, "T3", party_size=2)
    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"],
                   {"kind": "move", "from_table_code": "T3", "to_table_code": "T4"})

    # 批准前 T4 仍是自由的：另一拨顾客直接开桌抢走
    make_session(client, "T4", party_size=2)
    assert table_of(layout(client, host), "T4")["status"] == "occupied"

    r = client.post(f"/api/seat/plans/{plan['id']}/approve", headers=h(host))
    assert r.status_code == 409
    assert "T4" in r.json()["detail"]
    # 整组被阻止：方案仍 proposed，老客 T3 不受影响，T4 归抢桌者
    assert _plan_status(client, host, plan["id"])["status"] == "proposed"
    lay = layout(client, host)
    assert table_of(lay, "T3")["current_session"]["code"] == old["code"]
    assert table_of(lay, "T4")["status"] == "occupied"


# 4. 未开始移桌时撤回同意：方案取消，目的桌保留释放，新客回待安排
def test_consent_withdrawn_before_move_cancels_plan(client, tokens):
    host = tokens["host"]
    make_session(client, "T3", party_size=2)
    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"],
                   {"kind": "move", "from_table_code": "T3", "to_table_code": "T4"})
    act(client, host, plan["id"], "approve")
    client.post(f"/api/seat/plans/{plan['id']}/consent", json={"agreed": True}, headers=h(host))

    r = client.post(f"/api/seat/plans/{plan['id']}/consent", json={"agreed": False}, headers=h(host))
    plan = r.json()
    assert plan["status"] == "cancelled"
    assert plan["consent"] == "withdrawn"
    assert plan["cancel_reason"] == "consent_withdrawn"
    assert table_of(layout(client, host), "T4")["status"] == "free"  # 保留释放
    assert _request_status(client, host, req["id"])["status"] == "waiting"  # 新客回待安排


# 5. 移动中出菜：未送达的菜改送确认后的当前位置；旧地址出餐单须重核；已上桌历史不改
def test_undelivered_dishes_redirect_after_move(client, tokens):
    host, runner = tokens["host"], tokens["runner_a"]
    chef_cld, chef_stm = tokens["chef_cld"], tokens["chef_stm"]
    old = make_session(client, "T3", party_size=2)
    confirm_round(client, old["id"], [
        {"dish_code": "BG05", "spec": {"甜度": "标准糖"}, "qty": 2, "remark": ""},
        {"dish_code": "JD02", "spec": {"蘸料": "姜醋", "份量": "标准份"}, "qty": 1, "remark": ""},
    ], policy="immediate")
    for chef in (chef_cld, chef_stm):
        board = client.get("/api/kitchen/board", headers=h(chef)).json()
        ids = [i["id"] for i in board["items"] if i["status"] == "queued"]
        client.post("/api/kitchen/start", json={"item_ids": ids}, headers=h(chef))

    advance(client, 60)  # t=60：两份鲜果杯做好
    board = client.get("/api/kitchen/board", headers=h(chef_cld)).json()
    bg = [i for i in board["items"] if i["status"] == "ready" and i["dish_code"] == "BG05"]
    assert len(bg) == 2
    # 第 1 份：移动前已上桌 T3（历史）
    client.post("/api/runner/handover", json={"item_ids": [bg[0]["id"]]}, headers=h(runner))
    client.post("/api/runner/serve", json={"item_ids": [bg[0]["id"]]}, headers=h(runner))
    # 第 2 份：已接手（出餐单地址 T3）尚未送达
    client.post("/api/runner/handover", json={"item_ids": [bg[1]["id"]]}, headers=h(runner))

    # 移桌：T3 → T4（t=60 开始，移动 5 分钟）
    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"],
                   {"kind": "move", "from_table_code": "T3", "to_table_code": "T4"})
    act(client, host, plan["id"], "approve")
    client.post(f"/api/seat/plans/{plan['id']}/consent", json={"agreed": True}, headers=h(host))
    act(client, host, plan["id"], "start-move")
    advance(client, 60)   # t=120：蒸饺做好（移动中出菜，未接手）
    advance(client, 240)  # t=360：移动满 5 分钟
    act(client, host, plan["id"], "arrive")  # 老客真的到 T4

    # 在传的第 2 份：旧地址 T3 的出餐单须重核
    r = client.post("/api/runner/serve", json={"item_ids": [bg[1]["id"]]}, headers=h(runner))
    assert r.status_code == 409
    assert "T4" in r.json()["detail"]
    r = client.post("/api/runner/serve", json={
        "item_ids": [bg[1]["id"]], "expected_addresses": {str(bg[1]["id"]): "T4"},
    }, headers=h(runner))
    assert r.status_code == 200, r.text

    # 移动后才接手的蒸饺：出餐单地址直接是确认后的当前位置 T4
    board = client.get("/api/runner/board", headers=h(runner)).json()
    jd = next(i for i in board["ready_to_take"] if i["dish_code"] == "JD02")
    assert jd["current_address"] == "T4"
    client.post("/api/runner/handover", json={"item_ids": [jd["id"]]}, headers=h(runner))
    r = client.post("/api/runner/serve", json={"item_ids": [jd["id"]]}, headers=h(runner))
    assert r.status_code == 200, r.text

    # 核对：已上桌历史不改；在传与未接手的都送到 T4；桌次唯一位置为 T4
    board = client.get("/api/kitchen/board", headers=h(chef_cld)).json()
    by_id = {i["id"]: i for i in board["items"]}
    assert by_id[bg[0]["id"]]["served_address"] == "T3"  # 已上桌历史不改
    assert by_id[bg[1]["id"]]["served_address"] == "T4"  # 重核后送当前位置
    assert by_id[bg[1]["id"]]["address_snapshot"] == "T4"
    board_stm = client.get("/api/kitchen/board", headers=h(chef_stm)).json()
    jd_item = next(i for i in board_stm["items"] if i["id"] == jd["id"])
    assert jd_item["address_snapshot"] == "T4"
    assert jd_item["served_address"] == "T4"
    sess = client.get(f"/api/sessions/{old['id']}").json()
    assert sess["current_location"] == "T4"


# 6. 拼桌仅清一半：成员全部退桌且恢复后才拆组合
def test_combo_dissolve_requires_all_members_restored(client, tokens):
    host, manager = tokens["host"], tokens["manager"]
    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"], {"kind": "combine", "table_codes": ["T1", "T2"]})
    act(client, host, plan["id"], "approve")
    advance(client, 180)
    sess = client.post(f"/api/seat/plans/{plan['id']}/seat", headers=h(host)).json()["session"]

    # 新客点单并送齐，经理关桌退桌
    confirm_round(client, sess["id"], [
        {"dish_code": "BG05", "spec": {"甜度": "三分糖"}, "qty": 1, "remark": ""},
    ], policy="immediate")
    board = client.get("/api/kitchen/board", headers=h(tokens["chef_cld"])).json()
    ids = [i["id"] for i in board["items"] if i["status"] == "queued"]
    client.post("/api/kitchen/start", json={"item_ids": ids}, headers=h(tokens["chef_cld"]))
    advance(client, 60)
    client.post("/api/runner/handover", json={"item_ids": ids}, headers=h(tokens["runner_a"]))
    client.post("/api/runner/serve", json={"item_ids": ids}, headers=h(tokens["runner_a"]))
    r = client.post(f"/api/sessions/{sess['id']}/close", headers=h(manager))
    assert r.status_code == 200, r.text

    lay = layout(client, host)
    assert table_of(lay, "T1")["status"] == "cleaning"
    assert table_of(lay, "T2")["status"] == "cleaning"
    assert lay["combos"][0]["status"] == "active"  # 退桌后待恢复，组合未拆

    advance(client, 180)  # 清理时长到
    t1_id = table_of(lay, "T1")["id"]
    client.post(f"/api/seat/tables/{t1_id}/clean-done", headers=h(host))
    lay = layout(client, host)
    assert table_of(lay, "T1")["status"] == "free"
    # 仅清一半：组合不拆，T1 仍挂组合标识，不能被新拼桌方案占用
    assert lay["combos"][0]["status"] == "active"
    assert table_of(lay, "T1")["combo_code"] == "C-1"
    req2 = make_request(client, host, party_size=4, max_wait=600)
    r = client.post(f"/api/seat/requests/{req2['id']}/plans",
                    json={"kind": "combine", "table_codes": ["T1", "T2"]}, headers=h(host))
    assert r.status_code == 409

    # 另一半也恢复后，组合才拆除
    t2_id = table_of(lay, "T2")["id"]
    client.post(f"/api/seat/tables/{t2_id}/clean-done", headers=h(host))
    lay = layout(client, host)
    assert lay["combos"][0]["status"] == "dissolved"
    assert table_of(lay, "T1")["combo_code"] is None
    assert table_of(lay, "T2")["combo_code"] is None
    assert lay["cleaning"] == []


# 7. 重复入座回执：幂等键重放与状态机幂等，均不产生第二个桌次
def test_duplicate_seat_receipt_idempotent(client, tokens):
    host = tokens["host"]
    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"], {"kind": "combine", "table_codes": ["T1", "T2"]})
    act(client, host, plan["id"], "approve")
    advance(client, 180)

    r1 = client.post(f"/api/seat/plans/{plan['id']}/seat", headers=h(host, "seat-retry-1"))
    assert r1.status_code == 200, r1.text
    assert r1.json()["duplicated"] is False
    sid = r1.json()["session"]["id"]
    # 同幂等键重放：直接返回首次结果
    r2 = client.post(f"/api/seat/plans/{plan['id']}/seat", headers=h(host, "seat-retry-1"))
    assert r2.json() == r1.json()
    # 无幂等键的重复回执：状态机幂等，不新建桌次
    r3 = client.post(f"/api/seat/plans/{plan['id']}/seat", headers=h(host))
    assert r3.json()["duplicated"] is True
    assert r3.json()["session"]["id"] == sid
    sessions = client.get("/api/sessions").json()
    assert len(sessions) == 1  # 全场只有这一个桌次


# 8. 不能只加总空椅：空椅够数但没有已批准的可行拼法就不能安排
def test_empty_chair_sum_is_not_enough(client, tokens):
    host = tokens["host"]
    make_session(client, "T3", party_size=2)  # 老客占 T3
    lay = layout(client, host)
    free_seats = sum(t["seats"] for t in lay["tables"] if t["status"] == "free")
    assert free_seats == 6  # T1+T2+T4 空椅合计 6，够 4 人

    req = make_request(client, host, party_size=4, max_wait=600)
    # T1 与 T4 不相邻：无门店批准的拼接关系，不能拼
    r = client.post(f"/api/seat/requests/{req['id']}/plans",
                    json={"kind": "combine", "table_codes": ["T1", "T4"]}, headers=h(host))
    assert r.status_code == 422
    # 单桌坐不下
    r = client.post(f"/api/seat/requests/{req['id']}/plans",
                    json={"kind": "combine", "table_codes": ["T1"]}, headers=h(host))
    assert r.status_code == 422
    # 直接开桌到 2 人桌也坐不下 4 人
    r = client.post("/api/sessions", json={"physical_table_no": "T1", "party_size": 4})
    assert r.status_code == 422
    # 可行方案只有门店批准的两种：T1+T2 拼（180 秒）或 T3 移桌（480 秒）
    plan = propose(client, host, req["id"], {"kind": "combine", "table_codes": ["T1", "T2"]})
    assert plan["eta_seconds"] == 180
    plan2 = propose(client, host, req["id"],
                    {"kind": "move", "from_table_code": "T3", "to_table_code": "T4"})
    assert plan2["eta_seconds"] == 480


# 9. 拼桌成员被别的申请占用：整组确认被阻止，且不产生部分锁定
def test_member_occupied_blocks_combine_approval(client, tokens):
    host = tokens["host"]
    req = make_request(client, host, party_size=4, max_wait=600)
    plan = propose(client, host, req["id"], {"kind": "combine", "table_codes": ["T1", "T2"]})
    # T2 被另一拨顾客直接开桌占用
    make_session(client, "T2", party_size=2)

    r = client.post(f"/api/seat/plans/{plan['id']}/approve", headers=h(host))
    assert r.status_code == 409
    assert "T2" in r.json()["detail"]
    lay = layout(client, host)
    assert table_of(lay, "T1")["status"] == "free"  # 未产生部分锁定
    assert table_of(lay, "T2")["status"] == "occupied"
    assert lay["combos"] == []  # 未创建组合


# 10. 领位台权限：非领位员/经理不能操作
def test_seating_requires_host_role(client, tokens):
    body = {"party_size": 4, "splittable": False, "max_wait_seconds": 600, "note": ""}
    r = client.post("/api/seat/requests", json=body, headers=h(tokens["chef_hot"]))
    assert r.status_code == 403
    r = client.post("/api/seat/requests", json=body)  # 无令牌
    assert r.status_code == 401
    r = client.get("/api/seat/layout", headers=h(tokens["runner_a"]))
    assert r.status_code == 403
