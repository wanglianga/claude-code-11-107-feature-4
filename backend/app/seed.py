import json

from sqlalchemy import select

from .clock import get_now
from .database import session_scope
from .models import (
    DiningTable,
    Dish,
    LayoutConfig,
    Staff,
    TableAdjacency,
)

DISHES = [
    {
        "code": "XH01",
        "name": "星焰小炒皇",
        "station": "HOT",
        "cook_seconds": 480,
        "max_wait_seconds": 600,
        "daily_total": 3,
        "price": 4800,
        "spec_options": {"辣度": ["微辣", "标准辣", "加倍辣"], "份量": ["标准份"]},
    },
    {
        "code": "JD02",
        "name": "翡翠水晶饺",
        "station": "STM",
        "cook_seconds": 120,
        "max_wait_seconds": 600,
        "daily_total": 5,
        "price": 2600,
        "spec_options": {"蘸料": ["姜醋", "红油"], "份量": ["标准份", "加量份"]},
    },
    {
        "code": "TL03",
        "name": "铁板黑椒牛柳",
        "station": "HOT",
        "cook_seconds": 420,
        "max_wait_seconds": 480,
        "daily_total": 2,
        "price": 6800,
        "spec_options": {"熟度": ["七分熟", "全熟"], "辣度": ["不辣", "微辣"]},
    },
    {
        "code": "SH04",
        "name": "山泉老火汤",
        "station": "STM",
        "cook_seconds": 600,
 "max_wait_seconds": 900,
        "daily_total": 4,
        "price": 3200,
        "spec_options": {"咸淡": ["清淡", "标准"]},
    },
    {
        "code": "BG05",
        "name": "冰霜鲜果杯",
        "station": "CLD",
        "cook_seconds": 60,
        "max_wait_seconds": 300,
        "daily_total": 6,
        "price": 1800,
        "spec_options": {"甜度": ["三分糖", "标准糖"]},
    },
    {
        "code": "DH06",
        "name": "招牌手作豆花",
        "station": "CLD",
        "cook_seconds": 90,
        "max_wait_seconds": 240,
        "daily_total": 4,
        "price": 1500,
        "spec_options": {"配料": ["红豆", "珍珠", "两者都要"]},
    },
]

STAFF = [
    ("chef_hot", "123456", "贺灶", "chef", "HOT"),
    ("chef_hot2", "123456", "侯焱", "chef", "HOT"),
    ("chef_stm", "123456", "沈蒸", "chef", "STM"),
    ("chef_cld", "123456", "梁凉", "chef", "CLD"),
    ("runner_a", "123456", "阮传", "runner", None),
    ("runner_b", "123456", "饶达", "runner", None),
    ("manager", "123456", "管掌柜", "manager", None),
    ("host", "123456", "林引", "host", None),
]

# 虚构平面图：桌号、座位数、分区、坐标、清理时长（秒）——均为门店批准值
LAYOUT_TABLES = [
    ("T1", 2, "大厅", 0, 0, 180),
    ("T2", 2, "大厅", 1, 0, 180),
    ("T3", 4, "大厅", 3, 0, 180),
    ("T4", 2, "大厅", 4, 0, 180),
]

# 门店批准的相邻可拼接关系：(桌A, 桌B, 拼接准备秒数)
LAYOUT_ADJACENCIES = [
    ("T1", "T2", 180),
]

# 门店批准的全局参数：移桌时长 5 分钟、默认清理时长 3 分钟
LAYOUT_MOVE_SECONDS = 300
LAYOUT_CLEAN_SECONDS = 180


def seed():
    with session_scope() as db:
        if db.scalar(select(Dish).limit(1)) is None:
            for d in DISHES:
                db.add(
                    Dish(
                        code=d["code"],
                        name=d["name"],
                        station=d["station"],
                        cook_seconds=d["cook_seconds"],
                        max_wait_seconds=d["max_wait_seconds"],
                        daily_total=d["daily_total"],
                        reserved=0,
                        consumed=0,
                        price=d["price"],
                        spec_options=json.dumps(d["spec_options"], ensure_ascii=False),
                    )
                )
        existing = {s.username for s in db.scalars(select(Staff)).all()}
        for username, pw, name, role, station in STAFF:
            if username not in existing:
                db.add(
                    Staff(
                        username=username,
                        password=pw,
                        name=name,
                        role=role,
                        station=station,
                    )
                )
        # 虚构平面图与门店批准参数
        tables = {t.code: t for t in db.scalars(select(DiningTable)).all()}
        for code, seats, zone, x, y, clean_s in LAYOUT_TABLES:
            if code not in tables:
                t = DiningTable(
                    code=code, seats=seats, zone=zone, pos_x=x, pos_y=y,
                    clean_seconds=clean_s, status="free",
                )
                db.add(t)
                db.flush()
                tables[code] = t
        existing_adj = {
            (a.table_a_id, a.table_b_id)
            for a in db.scalars(select(TableAdjacency)).all()
        }
        for a_code, b_code, prep in LAYOUT_ADJACENCIES:
            a, b = tables[a_code], tables[b_code]
            key = (min(a.id, b.id), max(a.id, b.id))
            if key not in existing_adj and (a.id, b.id) not in existing_adj:
                db.add(TableAdjacency(table_a_id=a.id, table_b_id=b.id, prep_seconds=prep))
        if db.get(LayoutConfig, 1) is None:
            db.add(LayoutConfig(
                id=1,
                move_seconds=LAYOUT_MOVE_SECONDS,
                default_clean_seconds=LAYOUT_CLEAN_SECONDS,
            ))
        get_now(db)
