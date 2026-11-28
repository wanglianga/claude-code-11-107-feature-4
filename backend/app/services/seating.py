"""领位领域服务：虚构平面图、领位申请、拼桌/移桌方案、入座交接。

原则：
- 布局（桌容量、相邻拼接、准备/移动/清理时长）一律使用门店已批准的配置，软件不判断真实消防通道；
- 方案批准后只是保留目标桌；移动中原位置与目的桌各有占用责任；
- 老客真的到目的桌才更新桌次唯一位置；源桌清理确认后才能接新客；
- 拼桌使用组合标识，任一成员被占均阻止整组确认；退桌且全部恢复后才拆组合。
"""
from sqlalchemy import select

from ..models import (
    ComboMember,
    DiningSession,
    DiningTable,
    LayoutConfig,
    SeatPlan,
    SeatRequest,
    SessionLocation,
    TableAdjacency,
    TableCombo,
)
from .domain import DomainError, log_event

# 桌状态
T_FREE, T_OCCUPIED, T_RESERVED, T_CLEANING = "free", "occupied", "reserved", "cleaning"
# 方案状态
P_PROPOSED = "proposed"    # 已提出（未锁桌）
P_PREPARING = "preparing"  # 拼桌准备中
P_APPROVED = "approved"    # 移桌：已批准保留目的桌，待老客同意
P_CONSENTED = "consented"  # 老客已同意，待开始移动
P_MOVING = "moving"        # 移动中（原位置与目的桌双占用）
P_CLEARING = "clearing"    # 老客已到目的桌，源桌待清理
P_READY = "ready"          # 可入座
P_SEATED = "seated"
P_CANCELLED = "cancelled"
EXECUTING_STATES = (P_PREPARING, P_APPROVED, P_CONSENTED, P_MOVING, P_CLEARING, P_READY)
# 申请状态
R_WAITING, R_PLANNED, R_SEATED, R_CANCELLED = "waiting", "planned", "seated", "cancelled"


# ---------------- 基础 ----------------

def get_config(db) -> LayoutConfig:
    cfg = db.get(LayoutConfig, 1)
    if cfg is None:
        cfg = LayoutConfig(id=1, move_seconds=300, default_clean_seconds=180)
        db.add(cfg)
        db.flush()
    return cfg


def find_table(db, code: str) -> DiningTable | None:
    return db.scalar(select(DiningTable).where(DiningTable.code == code))


def lock_table(db, table_id: int) -> DiningTable:
    t = db.scalar(select(DiningTable).where(DiningTable.id == table_id).with_for_update())
    if t is None:
        raise DomainError(404, f"桌 {table_id} 不存在")
    return t


def _lock_plan(db, plan_id: int) -> SeatPlan:
    p = db.scalar(select(SeatPlan).where(SeatPlan.id == plan_id).with_for_update())
    if p is None:
        raise DomainError(404, "方案不存在")
    return p


def _combo_tables(db, combo_id: int) -> list[DiningTable]:
    rows = db.scalars(
        select(DiningTable)
        .join(ComboMember, ComboMember.table_id == DiningTable.id)
        .where(ComboMember.combo_id == combo_id)
        .order_by(DiningTable.id)
    ).all()
    return list(rows)


def location_label(db, session: DiningSession) -> str:
    """桌次唯一当前位置的标签：组合 code、桌 code，或布局外物理桌号。"""
    if session.current_combo_id:
        return db.get(TableCombo, session.current_combo_id).code
    if session.current_table_id:
        return db.get(DiningTable, session.current_table_id).code
    return session.physical_table_no


def _next_session_code(db) -> str:
    return f"T-{1001 + db.query(DiningSession).count()}"


def _close_current_location(db, session: DiningSession, ts: int):
    loc = db.scalar(
        select(SessionLocation)
        .where(SessionLocation.session_id == session.id, SessionLocation.to_ts.is_(None))
        .limit(1)
    )
    if loc:
        loc.to_ts = ts


def open_session_at(db, *, table, combo, physical_no, party_size, ts, actor) -> DiningSession:
    """开桌次并绑定唯一当前位置（布局内桌或组合），写位置历史。"""
    session = DiningSession(
        code=_next_session_code(db),
        physical_table_no=physical_no,
        status="active",
        party_size=party_size,
        next_line_no=1,
        created_at=ts,
    )
    db.add(session)
    db.flush()
    label = physical_no
    if combo is not None:
        session.current_combo_id = combo.id
        label = combo.code
    elif table is not None:
        session.current_table_id = table.id
        label = table.code
    if table is not None or combo is not None:
        db.add(
            SessionLocation(
                session_id=session.id,
                label=label,
                table_id=table.id if table else None,
                combo_id=combo.id if combo else None,
                from_ts=ts,
                to_ts=None,
            )
        )
    log_event(db, ts, "session.created", actor, session.id,
              {"code": session.code, "physical_table_no": physical_no, "party_size": party_size})
    return session


def release_session_table(db, session: DiningSession, ts: int):
    """关桌退桌：位置进入待清理区；组合成员各自恢复后才拆组合。"""
    _close_current_location(db, session, ts)
    if session.current_combo_id:
        combo = db.get(TableCombo, session.current_combo_id)
        members = _combo_tables(db, combo.id)
        for m in members:
            m.status = T_CLEANING
            m.clean_started_at = ts
            m.current_session_id = None
        session.current_combo_id = None
        log_event(db, ts, "seat.table_released", "system", session.id,
                  {"combo": combo.code, "members": [m.code for m in members]})
    elif session.current_table_id:
        t = db.get(DiningTable, session.current_table_id)
        t.status = T_CLEANING
        t.clean_started_at = ts
        t.current_session_id = None
        session.current_table_id = None
        log_event(db, ts, "seat.table_released", "system", session.id, {"table": t.code})


# ---------------- 领位申请 ----------------

def create_request(db, payload: dict, ts: int, actor: str = "host") -> SeatRequest:
    req = SeatRequest(
        code=f"R-{db.query(SeatRequest).count() + 1}",
        party_size=payload["party_size"],
        splittable=payload.get("splittable", False),
        max_wait_seconds=payload["max_wait_seconds"],
        note=payload.get("note", ""),
        status=R_WAITING,
        created_at=ts,
    )
    db.add(req)
    db.flush()
    log_event(db, ts, "seat.request_created", actor, None,
              {"code": req.code, "party_size": req.party_size,
               "splittable": req.splittable, "max_wait": req.max_wait_seconds})
    return req


def cancel_request(db, request_id: int, ts: int, actor: str = "host") -> SeatRequest:
    req = db.get(SeatRequest, request_id)
    if req is None:
        raise DomainError(404, "领位申请不存在")
    if req.status != R_WAITING:
        raise DomainError(409, f"申请 {req.code} 状态 {req.status}，须先取消执行中的方案")
    req.status = R_CANCELLED
    req.cancelled_at = ts
    log_event(db, ts, "seat.request_cancelled", actor, None, {"code": req.code})
    return req


# ---------------- 方案：提出 ----------------

def _check_connected_and_prep(db, table_ids: list[int]) -> int:
    """校验成员桌在门店已批准邻接图内连通；返回拼接准备时长（各边取最大）。"""
    edges: dict[int, list[tuple[int, int]]] = {}
    for a in db.scalars(select(TableAdjacency)).all():
        edges.setdefault(a.table_a_id, []).append((a.table_b_id, a.prep_seconds))
        edges.setdefault(a.table_b_id, []).append((a.table_a_id, a.prep_seconds))
    ids = set(table_ids)
    seen = {table_ids[0]}
    stack = [table_ids[0]]
    preps = []
    while stack:
        cur = stack.pop()
        for nxt, prep in edges.get(cur, []):
            if nxt in ids and nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
                preps.append(prep)
    if seen != ids:
        missing = [db.get(DiningTable, i).code for i in ids - seen]
        raise DomainError(
            422,
            f"成员桌 {','.join(missing)} 与其余成员无门店批准的相邻拼接关系，不能拼桌；"
            "空椅加总不等于可安排",
        )
    return max(preps, default=0)


def propose_plan(db, request_id: int, payload: dict, ts: int, actor: str = "host") -> SeatPlan:
    req = db.get(SeatRequest, request_id)
    if req is None:
        raise DomainError(404, "领位申请不存在")
    if req.status not in (R_WAITING, R_PLANNED):
        raise DomainError(409, f"申请 {req.code} 状态 {req.status}，不能再提方案")
    kind = payload["kind"]
    plan = SeatPlan(
        code=f"P-{db.query(SeatPlan).count() + 1}",
        request_id=req.id,
        kind=kind,
        status=P_PROPOSED,
        consent="none",
        eta_seconds=0,
        created_at=ts,
    )
    if kind == "combine":
        codes = payload.get("table_codes") or []
        if len(set(codes)) != len(codes):
            raise DomainError(422, "成员桌不能重复")
        tables = []
        for c in codes:
            t = find_table(db, c)
            if t is None:
                raise DomainError(404, f"桌 {c} 不在平面图中")
            tables.append(t)
        if len(tables) < 2:
            raise DomainError(422, "拼桌至少需要两张成员桌")
        total_seats = sum(t.seats for t in tables)
        if total_seats < req.party_size:
            raise DomainError(422, f"组合座位 {total_seats} 容不下 {req.party_size} 人且新客不可拆座")
        prep = _check_connected_and_prep(db, [t.id for t in tables])
        busy = [t.code for t in tables if t.status != T_FREE or t.combo_id is not None]
        if busy:
            raise DomainError(409, f"成员桌 {','.join(busy)} 当前不可用；批准时将再次校验占用")
        plan.member_table_codes = ",".join(codes)
        plan.eta_seconds = prep
    else:  # move
        from_t = find_table(db, payload.get("from_table_code") or "")
        to_t = find_table(db, payload.get("to_table_code") or "")
        if from_t is None or to_t is None:
            raise DomainError(404, "源桌或目的桌不在平面图中")
        if from_t.id == to_t.id:
            raise DomainError(422, "源桌与目的桌不能相同")
        if from_t.combo_id or to_t.combo_id:
            raise DomainError(409, "拼桌组合成员不参与移桌方案")
        if from_t.status != T_OCCUPIED or from_t.current_session_id is None:
            raise DomainError(409, f"{from_t.code} 没有在住老客，无法移桌腾桌")
        sess = db.get(DiningSession, from_t.current_session_id)
        if sess is None or sess.status != "active":
            raise DomainError(409, f"{from_t.code} 的在住桌次已结束，无法安排移桌")
        if sess.party_size > to_t.seats:
            raise DomainError(422, f"老客 {sess.party_size} 人坐不下目的桌 {to_t.code}（{to_t.seats} 座）")
        if req.party_size > from_t.seats:
            raise DomainError(422, f"新客 {req.party_size} 人坐不下腾出的 {from_t.code}（{from_t.seats} 座）")
        if to_t.status != T_FREE:
            raise DomainError(409, f"目的桌 {to_t.code} 当前状态 {to_t.status}；批准时将再次校验占用")
        cfg = get_config(db)
        plan.eta_seconds = cfg.move_seconds + from_t.clean_seconds
        plan.move_session_id = sess.id
        plan.move_from_table_id = from_t.id
        plan.move_to_table_id = to_t.id
        plan.target_table_id = from_t.id
    if plan.eta_seconds > req.max_wait_seconds:
        raise DomainError(
            422,
            f"预计 {plan.eta_seconds} 秒后可入座，超过新客可等 {req.max_wait_seconds} 秒，方案不可行",
        )
    db.add(plan)
    db.flush()
    log_event(db, ts, "seat.plan_proposed", actor, None,
              {"plan": plan.code, "request": req.code, "kind": kind,
               "eta_seconds": plan.eta_seconds,
               "members": plan.member_table_codes or None,
               "from": payload.get("from_table_code"), "to": payload.get("to_table_code")})
    return plan


# ---------------- 方案：批准（保留目标桌） ----------------

def approve_plan(db, plan_id: int, ts: int, actor: str = "host") -> SeatPlan:
    plan = _lock_plan(db, plan_id)
    if plan.status != P_PROPOSED:
        raise DomainError(409, f"方案 {plan.code} 状态 {plan.status}，不能批准")
    req = db.get(SeatRequest, plan.request_id)
    if req.status not in (R_WAITING, R_PLANNED):
        raise DomainError(409, f"申请 {req.code} 状态 {req.status}，不能批准方案")
    other = db.scalar(
        select(SeatPlan.id).where(
            SeatPlan.request_id == req.id,
            SeatPlan.status.in_(EXECUTING_STATES),
            SeatPlan.id != plan.id,
        ).limit(1)
    )
    if other is not None:
        raise DomainError(409, "该申请已有执行中的方案，须先取消再批准新方案")
    if plan.kind == "combine":
        codes = sorted(plan.member_table_codes.split(","))
        tables = []
        for c in codes:  # 按 code 排序逐一行锁，避免死锁
            t = db.scalar(select(DiningTable).where(DiningTable.code == c).with_for_update())
            tables.append(t)
        blocked = [t.code for t in tables if t.status != T_FREE or t.combo_id is not None]
        if blocked:
            raise DomainError(
                409, f"成员桌 {','.join(blocked)} 已被占用或保留，整组确认被阻止，未锁定任何桌"
            )
        combo = TableCombo(
            code=f"C-{db.query(TableCombo).count() + 1}", status="active", created_at=ts
        )
        db.add(combo)
        db.flush()
        for t in tables:
            t.status = T_RESERVED
            t.combo_id = combo.id
            db.add(ComboMember(combo_id=combo.id, table_id=t.id))
        plan.combo_id = combo.id
        plan.prep_ready_at = ts + plan.eta_seconds
        plan.status = P_PREPARING
    else:
        to_t = lock_table(db, plan.move_to_table_id)
        from_t = lock_table(db, plan.move_from_table_id)
        if to_t.status != T_FREE:
            raise DomainError(
                409, f"目的桌 {to_t.code} 已被他人占用或保留，整组确认被阻止，未锁定任何桌"
            )
        if from_t.current_session_id != plan.move_session_id:
            raise DomainError(409, f"{from_t.code} 的在住桌次已变化，方案失效，请重新提出")
        to_t.status = T_RESERVED
        plan.status = P_APPROVED
    req.status = R_PLANNED
    log_event(db, ts, "seat.plan_approved", actor, None,
              {"plan": plan.code, "kind": plan.kind,
               "combo": db.get(TableCombo, plan.combo_id).code if plan.combo_id else None,
               "reserved_to": db.get(DiningTable, plan.move_to_table_id).code
               if plan.kind == "move" else None})
    return plan


# ---------------- 方案：老客同意 / 撤回 ----------------

def record_consent(db, plan_id: int, agreed: bool, ts: int, actor: str = "host") -> SeatPlan:
    plan = _lock_plan(db, plan_id)
    if plan.kind != "move":
        raise DomainError(422, "仅移桌方案需要老客同意")
    if agreed:
        if plan.status != P_APPROVED:
            raise DomainError(409, f"方案状态 {plan.status}，不能记录同意")
        plan.consent = "agreed"
        plan.status = P_CONSENTED
        log_event(db, ts, "seat.consent_recorded", actor, plan.move_session_id,
                  {"plan": plan.code})
        return plan
    # 拒绝/撤回：仅移动开始前允许
    if plan.status not in (P_APPROVED, P_CONSENTED):
        raise DomainError(409, "移动已开始，不能撤回同意")
    plan.consent = "withdrawn"
    _cancel_plan_locked(db, plan, ts, "consent_withdrawn", actor)
    return plan


# ---------------- 方案：移动 / 到桌 / 清理 ----------------

def start_move(db, plan_id: int, ts: int, actor: str = "host") -> SeatPlan:
    plan = _lock_plan(db, plan_id)
    if plan.kind != "move":
        raise DomainError(422, "仅移桌方案可开始移动")
    if plan.status != P_CONSENTED:
        raise DomainError(409, f"方案状态 {plan.status}，须老客同意后才能开始移动")
    from_t = lock_table(db, plan.move_from_table_id)
    to_t = lock_table(db, plan.move_to_table_id)
    if from_t.current_session_id != plan.move_session_id:
        raise DomainError(409, "源桌在住桌次已变化，不能移动")
    if to_t.status != T_RESERVED:
        raise DomainError(409, f"目的桌 {to_t.code} 保留已失效（当前 {to_t.status}）")
    plan.move_started_at = ts
    plan.status = P_MOVING
    log_event(db, ts, "seat.move_started", actor, plan.move_session_id,
              {"plan": plan.code, "from": from_t.code, "to": to_t.code})
    return plan


def arrive(db, plan_id: int, ts: int, actor: str = "host") -> SeatPlan:
    """老客真的到目的桌：此刻才更新桌次唯一位置，源桌转待清理。"""
    plan = _lock_plan(db, plan_id)
    if plan.status != P_MOVING:
        raise DomainError(409, f"方案状态 {plan.status}，不能确认到桌")
    cfg = get_config(db)
    due = plan.move_started_at + cfg.move_seconds
    if ts < due:
        raise DomainError(409, f"移动尚未完成（还需 {due - ts} 秒），老客还没真的到目的桌")
    from_t = lock_table(db, plan.move_from_table_id)
    to_t = lock_table(db, plan.move_to_table_id)
    sess = db.get(DiningSession, plan.move_session_id)
    _close_current_location(db, sess, ts)
    sess.current_table_id = to_t.id
    db.add(SessionLocation(session_id=sess.id, label=to_t.code, table_id=to_t.id,
                           from_ts=ts, to_ts=None))
    from_t.status = T_CLEANING
    from_t.clean_started_at = ts
    from_t.current_session_id = None
    to_t.status = T_OCCUPIED
    to_t.current_session_id = sess.id
    plan.arrived_at = ts
    plan.status = P_CLEARING
    log_event(db, ts, "seat.move_arrived", actor, sess.id,
              {"plan": plan.code, "from": from_t.code, "to": to_t.code})
    return plan


def clean_done(db, table_id: int, ts: int, actor: str = "host") -> DiningTable:
    """清理确认：须满清理时长。联动：移桌方案转可入座 / 组合成员全恢复则拆组合。"""
    t = lock_table(db, table_id)
    if t.status != T_CLEANING:
        raise DomainError(409, f"桌 {t.code} 当前状态 {t.status}，不在待清理区")
    due = t.clean_started_at + t.clean_seconds
    if ts < due:
        raise DomainError(409, f"清理尚未完成（还需 {due - ts} 秒），不能确认")
    plan = db.scalar(
        select(SeatPlan).where(
            SeatPlan.target_table_id == t.id, SeatPlan.status == P_CLEARING
        ).limit(1)
    )
    t.clean_started_at = None
    if plan is not None:
        t.status = T_RESERVED  # 保留给方案新客
        plan.status = P_READY
        log_event(db, ts, "seat.plan_ready", actor, None, {"plan": plan.code, "table": t.code})
    else:
        t.status = T_FREE
        log_event(db, ts, "table.cleaned", actor, None, {"table": t.code})
    _maybe_dissolve_combo(db, t, ts)
    return t


def _maybe_dissolve_combo(db, table: DiningTable, ts: int):
    """组合成员全部退桌且恢复（清理完成）后才拆组合；仅清一半不拆。"""
    if table.combo_id is None:
        return
    combo = db.get(TableCombo, table.combo_id)
    if combo is None or combo.status != "active":
        return
    members = _combo_tables(db, combo.id)
    if all(m.status == T_FREE for m in members):
        for m in members:
            m.combo_id = None
        combo.status = "dissolved"
        combo.dissolved_at = ts
        log_event(db, ts, "seat.combo_dissolved", "system", None, {"combo": combo.code})


# ---------------- 入座交接 ----------------

def seat(db, plan_id: int, ts: int, actor: str = "host"):
    """新客入座：创建桌次并绑定位置。重复回执幂等，不新建桌次。"""
    plan = _lock_plan(db, plan_id)
    req = db.get(SeatRequest, plan.request_id)
    if plan.status == P_SEATED:
        return plan, db.get(DiningSession, req.session_id), True  # 重复回执
    if plan.status != P_READY:
        raise DomainError(409, f"方案 {plan.code} 状态 {plan.status}，尚不能入座")
    if plan.kind == "combine":
        combo = db.get(TableCombo, plan.combo_id)
        members = _combo_tables(db, combo.id)
        bad = [m.code for m in members if m.status != T_RESERVED]
        if bad:
            raise DomainError(409, f"成员桌 {','.join(bad)} 状态异常，整组不能入座")
        sess = open_session_at(db, table=None, combo=combo, physical_no=combo.code,
                               party_size=req.party_size, ts=ts, actor=actor)
        for m in members:
            m.status = T_OCCUPIED
            m.current_session_id = sess.id
    else:
        t = lock_table(db, plan.target_table_id)
        if t.status != T_RESERVED:
            raise DomainError(409, f"目标桌 {t.code} 状态 {t.status}，不能入座")
        sess = open_session_at(db, table=t, combo=None, physical_no=t.code,
                               party_size=req.party_size, ts=ts, actor=actor)
        t.status = T_OCCUPIED
        t.current_session_id = sess.id
    req.status = R_SEATED
    req.session_id = sess.id
    req.seated_at = ts
    plan.status = P_SEATED
    plan.seated_at = ts
    # 同申请其余未执行方案作废
    others = db.scalars(
        select(SeatPlan).where(
            SeatPlan.request_id == req.id,
            SeatPlan.status == P_PROPOSED,
            SeatPlan.id != plan.id,
        )
    ).all()
    for o in others:
        _cancel_plan_locked(db, o, ts, "superseded", actor)
    log_event(db, ts, "seat.seated", actor, sess.id,
              {"plan": plan.code, "request": req.code, "session": sess.code,
               "location": location_label(db, sess)})
    return plan, sess, False


def cancel_plan(db, plan_id: int, reason: str, ts: int, actor: str = "host") -> SeatPlan:
    plan = _lock_plan(db, plan_id)
    if plan.status in (P_MOVING, P_CLEARING):
        raise DomainError(409, "移动已开始，方案不能取消")
    if plan.status in (P_SEATED, P_CANCELLED):
        raise DomainError(409, f"方案已 {plan.status}，不能取消")
    _cancel_plan_locked(db, plan, ts, reason or "cancelled", actor)
    return plan


def _cancel_plan_locked(db, plan: SeatPlan, ts: int, reason: str, actor: str):
    """释放方案保留（成员桌/目的桌），申请回到待安排。"""
    if plan.kind == "combine" and plan.combo_id:
        combo = db.get(TableCombo, plan.combo_id)
        for m in _combo_tables(db, combo.id):
            if m.status == T_RESERVED:
                m.status = T_FREE
            m.combo_id = None
        combo.status = "dissolved"
        combo.dissolved_at = ts
    if plan.kind == "move":
        to_t = db.get(DiningTable, plan.move_to_table_id)
        if to_t is not None and to_t.status == T_RESERVED:
            to_t.status = T_FREE
        if plan.status == P_READY:  # 源桌已清理好保留中
            src = db.get(DiningTable, plan.target_table_id)
            if src is not None and src.status == T_RESERVED:
                src.status = T_FREE
    plan.status = P_CANCELLED
    plan.cancelled_at = ts
    plan.cancel_reason = reason
    req = db.get(SeatRequest, plan.request_id)
    executing = db.scalar(
        select(SeatPlan.id).where(
            SeatPlan.request_id == req.id, SeatPlan.status.in_(EXECUTING_STATES)
        ).limit(1)
    )
    if executing is None and req.status == R_PLANNED:
        req.status = R_WAITING
    log_event(db, ts, "seat.plan_cancelled", actor, None,
              {"plan": plan.code, "reason": reason})


# ---------------- 时钟钩子与总览 ----------------

def sweep_seat_plans(db, ts: int) -> list[int]:
    """时钟推进：拼桌准备到点的方案转可入座。"""
    due = db.scalars(
        select(SeatPlan)
        .where(SeatPlan.status == P_PREPARING, SeatPlan.prep_ready_at <= ts)
        .with_for_update()
    ).all()
    out = []
    for p in due:
        p.status = P_READY
        out.append(p.id)
        combo = db.get(TableCombo, p.combo_id)
        log_event(db, ts, "seat.plan_ready", "system", None,
                  {"plan": p.code, "combo": combo.code if combo else None})
    return out


def layout_board(db, now: int) -> dict:
    tables = db.scalars(select(DiningTable).order_by(DiningTable.id)).all()
    combos = db.scalars(select(TableCombo).order_by(TableCombo.id)).all()
    adjs = db.scalars(select(TableAdjacency).order_by(TableAdjacency.id)).all()
    cfg = get_config(db)
    moving = db.scalars(
        select(SeatPlan).where(SeatPlan.status.in_([P_MOVING, P_CLEARING]))
    ).all()
    role: dict[int, str] = {}
    for p in moving:
        role[p.move_from_table_id] = "moving_out"
        role[p.move_to_table_id] = "incoming"
    combo_map = {c.id: c for c in combos}
    out_tables = []
    for t in tables:
        sess = db.get(DiningSession, t.current_session_id) if t.current_session_id else None
        out_tables.append({
            "id": t.id,
            "code": t.code,
            "seats": t.seats,
            "zone": t.zone,
            "pos_x": t.pos_x,
            "pos_y": t.pos_y,
            "status": t.status,
            "clean_seconds": t.clean_seconds,
            "clean_started_at": t.clean_started_at,
            "clean_ready_at": (t.clean_started_at + t.clean_seconds)
            if t.status == T_CLEANING and t.clean_started_at is not None else None,
            "combo_code": combo_map[t.combo_id].code if t.combo_id in combo_map else None,
            "move_role": role.get(t.id),
            "current_session": (
                {"id": sess.id, "code": sess.code, "party_size": sess.party_size}
                if sess else None
            ),
        })
    return {
        "now": now,
        "config": {"move_seconds": cfg.move_seconds,
                   "default_clean_seconds": cfg.default_clean_seconds},
        "tables": out_tables,
        "adjacencies": [
            {"a": db.get(DiningTable, a.table_a_id).code,
             "b": db.get(DiningTable, a.table_b_id).code,
             "prep_seconds": a.prep_seconds}
            for a in adjs
        ],
        "combos": [
            {"id": c.id, "code": c.code, "status": c.status,
             "members": [m.code for m in _combo_tables(db, c.id)],
             "created_at": c.created_at, "dissolved_at": c.dissolved_at}
            for c in combos
        ],
        "cleaning": [t["code"] for t in out_tables if t["status"] == T_CLEANING],
    }
