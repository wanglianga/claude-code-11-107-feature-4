from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, relationship

from .config import settings


class Base(DeclarativeBase):
    pass


class SimClock(Base):
    __tablename__ = "sim_clock"
    id = Column(Integer, primary_key=True)
    now = Column(Integer, nullable=False, default=0)  # 模拟秒，自模拟纪元起


class Dish(Base):
    """虚构菜单。可售份数 = daily_total - reserved - consumed。"""

    __tablename__ = "menu_dishes"

    code = Column(String(16), primary_key=True)
    name = Column(String(64), nullable=False)
    station = Column(String(16), nullable=False)  # HOT/STM/CLD/STD
    cook_seconds = Column(Integer, nullable=False)
    max_wait_seconds = Column(Integer, nullable=False)  # 做好后允许等待，超出转处置
    daily_total = Column(Integer, nullable=False)
    reserved = Column(Integer, nullable=False, default=0)
    consumed = Column(Integer, nullable=False, default=0)
    price = Column(Integer, nullable=False)
    spec_options = Column(Text, nullable=False)  # JSON: {"辣度": [...], "份量": [...]}


class Staff(Base):
    __tablename__ = "staff"

    id = Column(Integer, primary_key=True)
    username = Column(String(32), unique=True, nullable=False)
    password = Column(String(64), nullable=False)
    name = Column(String(32), nullable=False)
    role = Column(String(16), nullable=False)  # chef / runner / manager
    station = Column(String(16), nullable=True)  # 厨师所属工位


class DiningSession(Base):
    """桌次：标识一次实际用餐，不复用永久桌号。"""

    __tablename__ = "dining_sessions"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)  # 稳定桌次号，如 T-1001
    physical_table_no = Column(String(16), nullable=False)  # 物理桌号仅作记录
    status = Column(String(16), nullable=False, default="active")  # active/ended
    party_size = Column(Integer, nullable=False, default=1)  # 该桌次用餐人数
    next_line_no = Column(Integer, nullable=False, default=1)
    created_at = Column(Integer, nullable=False)
    ended_at = Column(Integer, nullable=True)
    # 唯一当前位置：桌与组合二选一，均空表示未纳入平面图或已退桌
    current_table_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=True)
    current_combo_id = Column(Integer, ForeignKey("table_combos.id"), nullable=True)


class OrderRound(Base):
    """一轮：顾客一次确认生成一轮。"""

    __tablename__ = "order_rounds"
    __table_args__ = (UniqueConstraint("session_id", "round_no"),)

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    round_no = Column(Integer, nullable=False)
    dispatch_policy = Column(String(16), nullable=False, default="batch")  # batch/immediate
    status = Column(String(16), nullable=False, default="open")  # open/ended
    created_at = Column(Integer, nullable=False)
    ended_at = Column(Integer, nullable=True)


class OrderLine(Base):
    """点单行：稳定行号 + 菜品/规格快照。"""

    __tablename__ = "order_lines"
    __table_args__ = (UniqueConstraint("session_id", "line_no"),)

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    round_id = Column(Integer, ForeignKey("order_rounds.id"), nullable=False)
    line_no = Column(Integer, nullable=False)  # 桌次内稳定编号，撤单后不复用
    dish_code = Column(String(16), nullable=False)
    dish_name_snapshot = Column(String(64), nullable=False)
    spec_snapshot = Column(Text, nullable=False)  # JSON 快照
    spec_text = Column(String(128), nullable=False)
    unit_price = Column(Integer, nullable=False)
    qty = Column(Integer, nullable=False)  # 当前有效份数（改单减少后更新）
    original_qty = Column(Integer, nullable=False)
    remark = Column(String(256), nullable=False, default="")
    status = Column(String(24), nullable=False, default="draft")
    # draft / active / fully_served / cancelled
    created_at = Column(Integer, nullable=False)


class WorkItem(Base):
    """厨房工作项，一份一行；仅顾客确认后生成。"""

    __tablename__ = "work_items"

    id = Column(Integer, primary_key=True)
    code = Column(String(24), unique=True, nullable=False)  # 稳定编号 WI-{line_no}-{seq}
    line_id = Column(Integer, ForeignKey("order_lines.id"), nullable=False)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    round_id = Column(Integer, ForeignKey("order_rounds.id"), nullable=False)
    station = Column(String(16), nullable=False)
    seq = Column(Integer, nullable=False)  # 该行内第几份
    # queued 待开做 / cooking 制作中 / ready 做好待传 / serving 传菜员已接手
    # / served 到桌 / cancelled 未开做退单释放 / disposal 转处置
    status = Column(String(16), nullable=False, default="queued")
    held = Column(Boolean, nullable=False, default=False)  # 齐套策略下暂存
    started_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    started_at = Column(Integer, nullable=True)
    cook_due_at = Column(Integer, nullable=True)  # 应做好时刻
    ready_at = Column(Integer, nullable=True)
    ready_deadline = Column(Integer, nullable=True)  # ready_at + max_wait
    handed_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    handed_at = Column(Integer, nullable=True)
    served_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    served_at = Column(Integer, nullable=True)
    # 出餐单地址快照：传菜员接手那一刻桌次的当前位置；送达前桌次移桌则须重核
    address_snapshot = Column(String(32), nullable=True)
    served_address = Column(String(32), nullable=True)  # 实际送达位置（历史不改）


class DisposalTask(Base):
    """处置事项：开做后撤单 / 等待超限。耗用数不退回可售。"""

    __tablename__ = "disposal_tasks"

    id = Column(Integer, primary_key=True)
    work_item_id = Column(Integer, ForeignKey("work_items.id"), nullable=False)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    reason = Column(String(32), nullable=False)  # line_cancelled / wait_exceeded
    status = Column(String(16), nullable=False, default="open")  # open/confirmed
    created_at = Column(Integer, nullable=False)
    confirmed_at = Column(Integer, nullable=True)
    confirmed_by = Column(Integer, ForeignKey("staff.id"), nullable=True)
    note = Column(String(256), nullable=False, default="")


class EventLog(Base):
    __tablename__ = "event_log"

    id = Column(Integer, primary_key=True)
    ts = Column(Integer, nullable=False)
    session_id = Column(Integer, nullable=True)
    kind = Column(String(48), nullable=False)
    actor = Column(String(64), nullable=False, default="system")
    payload = Column(Text, nullable=False, default="{}")


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (PrimaryKeyConstraint("key", "scope"),)

    key = Column(String(96), nullable=False)
    scope = Column(String(64), nullable=False)  # staff id 或 customer:session:x
    status_code = Column(Integer, nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(Integer, nullable=False)


# ---------------- 领位：虚构平面图 / 拼桌 / 移桌 ----------------


class LayoutConfig(Base):
    """门店批准的全局布局参数（单行）。软件不判断真实消防通道，只执行这些已批准数值。"""

    __tablename__ = "layout_config"

    id = Column(Integer, primary_key=True)
    move_seconds = Column(Integer, nullable=False, default=300)  # 移桌时长
    default_clean_seconds = Column(Integer, nullable=False, default=180)  # 默认清理时长


class DiningTable(Base):
    """物理桌：虚构平面图上的一桌，座位数与清理时长均为门店批准值。"""

    __tablename__ = "dining_tables"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)  # T1…
    seats = Column(Integer, nullable=False)  # 座位数（容量）
    zone = Column(String(32), nullable=False)  # 平面图分区
    pos_x = Column(Integer, nullable=False, default=0)  # 虚构平面图坐标
    pos_y = Column(Integer, nullable=False, default=0)
    clean_seconds = Column(Integer, nullable=False, default=180)  # 退桌后清理时长
    # free 空闲 / occupied 有客 / reserved 被方案保留 / cleaning 待清理
    status = Column(String(16), nullable=False, default="free")
    current_session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=True)
    combo_id = Column(Integer, ForeignKey("table_combos.id"), nullable=True)  # 所属拼桌组合
    clean_started_at = Column(Integer, nullable=True)  # 进入待清理的时刻


class TableAdjacency(Base):
    """门店批准的相邻可拼接关系（含拼接准备时长）。"""

    __tablename__ = "table_adjacencies"
    __table_args__ = (UniqueConstraint("table_a_id", "table_b_id"),)

    id = Column(Integer, primary_key=True)
    table_a_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=False)
    table_b_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=False)
    prep_seconds = Column(Integer, nullable=False)  # 拼接准备时长


class TableCombo(Base):
    """拼桌组合：组合标识。成员全部退桌且恢复（清理完成）后才拆组合。"""

    __tablename__ = "table_combos"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)  # C-1…
    status = Column(String(16), nullable=False, default="active")  # active/dissolved
    created_at = Column(Integer, nullable=False)
    dissolved_at = Column(Integer, nullable=True)


class ComboMember(Base):
    __tablename__ = "combo_members"
    __table_args__ = (PrimaryKeyConstraint("combo_id", "table_id"),)

    combo_id = Column(Integer, ForeignKey("table_combos.id"), nullable=False)
    table_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=False)


class SeatRequest(Base):
    """领位申请：新客到店登记。空椅加总不等于可安排，必须有可行方案。"""

    __tablename__ = "seat_requests"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)  # R-1…
    party_size = Column(Integer, nullable=False)
    splittable = Column(Boolean, nullable=False, default=False)  # 本题：不可拆座
    max_wait_seconds = Column(Integer, nullable=False)  # 新客能等多久
    # waiting 待安排 / planned 方案执行中 / seated 已入座 / cancelled 已取消
    status = Column(String(16), nullable=False, default="waiting")
    note = Column(String(128), nullable=False, default="")
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=True)  # 入座后的桌次
    created_at = Column(Integer, nullable=False)
    seated_at = Column(Integer, nullable=True)
    cancelled_at = Column(Integer, nullable=True)


class SeatPlan(Base):
    """安排方案：拼桌 combine / 移桌腾桌 move。批准后只是保留目标桌。"""

    __tablename__ = "seat_plans"

    id = Column(Integer, primary_key=True)
    code = Column(String(16), unique=True, nullable=False)  # P-1…
    request_id = Column(Integer, ForeignKey("seat_requests.id"), nullable=False)
    kind = Column(String(16), nullable=False)  # combine / move
    # proposed 已提出（未锁桌）/ preparing 拼桌准备中 / ready 可入座 /
    # consented 老客已同意（待开始移动）/ moving 移动中（双占用）/ clearing 源桌待清理 /
    # seated 已入座 / cancelled 已取消
    status = Column(String(16), nullable=False, default="proposed")
    combo_id = Column(Integer, ForeignKey("table_combos.id"), nullable=True)  # 拼桌组合
    member_table_codes = Column(String(128), nullable=False, default="")  # 拼桌成员（提出时快照，逗号分隔）
    target_table_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=True)  # 移桌方案新客目标桌（源桌）
    move_session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=True)  # 被移老客桌次
    move_from_table_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=True)
    move_to_table_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=True)
    consent = Column(String(16), nullable=False, default="none")  # none/agreed/withdrawn
    eta_seconds = Column(Integer, nullable=False)  # 预计可入座所需时长
    prep_ready_at = Column(Integer, nullable=True)  # 拼桌准备完成时刻
    move_started_at = Column(Integer, nullable=True)
    arrived_at = Column(Integer, nullable=True)  # 老客真的到目的桌的时刻
    created_at = Column(Integer, nullable=False)
    seated_at = Column(Integer, nullable=True)
    cancelled_at = Column(Integer, nullable=True)
    cancel_reason = Column(String(64), nullable=False, default="")


class SessionLocation(Base):
    """桌次位置历史：唯一当前位置 = to_ts 为 NULL 的那条。已上桌历史不改。"""

    __tablename__ = "session_locations"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("dining_sessions.id"), nullable=False)
    label = Column(String(32), nullable=False)  # 位置标签：桌 code 或组合 code
    table_id = Column(Integer, ForeignKey("dining_tables.id"), nullable=True)
    combo_id = Column(Integer, ForeignKey("table_combos.id"), nullable=True)
    from_ts = Column(Integer, nullable=False)
    to_ts = Column(Integer, nullable=True)  # NULL = 当前位置


def build_engine():
    return create_engine(
        settings.database_url,
        pool_size=10,
        max_overflow=20,
        connect_args={"options": "-c statement_timeout=5000"},
    )


engine = build_engine()
