# 堂食点单与出餐协作平台

围绕**同一次用餐（桌次）**协作的多屏系统：领位台、顾客确认页、厨房屏、传菜屏，外加一个可推进模拟时钟的厨房模拟器/管理台。
技术栈：**Vue 3 + Vite（前端） · FastAPI + SQLAlchemy 2（后端） · PostgreSQL 18（数据）**。所有菜单、员工、平面图、时间规则均为虚构资料。

---

## 1. 它解决了什么问题

### 1.1 领位：空椅够数 ≠ 有座可坐

四位顾客 18:00 到店且不可拆座，店里没有现成四人桌。领位员的两条可行安排都由**门店已批准的布局参数**驱动（软件只执行这些数值，不判断真实消防通道）：

- **拼桌**：空 2 人桌 T1、T2 相邻可拼（批准拼接、准备 3 分钟）→ 18:03 入座，不扰老客但多占小桌；
- **移客腾桌**：4 人桌 T3 的 2 位老客同意移到空 2 人桌 T4（移动 5 分钟＋T3 清理 3 分钟）→ 18:08 新客入座，留出小桌接后客但多等待与桌次交接。

新客能等 10 分钟，两条安排均获允许。核心规则：

- **批准后只是保留目标桌**：方案提出时不锁桌；批准那一刻才保留（成员桌/目的桌置 `reserved`）。批准前 T4 被别人开桌抢走，批准即整组失败。
- **移动中双占用责任**：移动开始后，源桌仍归老客、目的桌已锁定，两桌都不能另作安排；移动中方案不可取消。
- **老客真的到 T4 才更新唯一位置**：桌次位置历史逐段记录，当前位置唯一；源桌转入**待清理区**，清理满 3 分钟并确认后才能接新客。
- **未送达的菜改送确认后的当前位置**：传菜员接手时记下出餐单地址；桌次移桌后旧地址出餐单**须重核**才能送达；已上桌的历史不改。
- **拼桌使用组合标识**（如 `C-1`）：任一成员被别的申请占用均**阻止整组确认**（不产生部分锁定）；新客退桌且**全部成员恢复**（清理确认）后才拆组合，仅清一半不拆。
- **入座交接幂等**：重复入座回执（含幂等键重放）不会开出第二个桌次。

### 1.2 虚构平面图（门店批准值）

| 桌号 | 座位 | 分区 | 说明 |
| --- | --- | --- | --- |
| T1 | 2 | 大厅 | 与 T2 已批准相邻拼接，准备 180 秒 |
| T2 | 2 | 大厅 | 与 T1 已批准相邻拼接，准备 180 秒 |
| T3 | 4 | 大厅 | 题面中老客在住 |
| T4 | 2 | 大厅 | 题面中移桌目的桌 |

全局参数：移桌 300 秒、每桌清理 180 秒。布局外物理桌号仍可开桌（仅记录，兼容散座）；布局内的桌开桌须空闲且人数不超座位。

### 1.3 点单与出餐（既有能力）

- **桌次 ≠ 永久桌号**：每次开桌生成独立桌次号 `T-1001…`，物理桌号仅作记录，不复用。
- **顾客确认才产生厨房工作项**：未确认的购物车对厨房不可见；确认后每个点单行按份生成稳定编号的工作项 `WI-S{桌次}L{行号}-{序号}`。
- **点单行稳定快照**：保留桌次内稳定行号（撤单后不复用）、菜名/规格 JSON 快照、份数、备注、单价快照。
- **份量两段式**：下单**预留** `reserved`，开做转**实际耗用** `consumed`；只有**未开做**的退单能把预留加回可售，已耗用永不回库。
- **三段确认**：做好（厨师）→ 待传 → 接手/到桌（传菜员），各自独立确认。
- **开做后撤行**：未开做的份释放预留；已开做的份生成**处置事项**，耗用数不加回可售。
- **工位与人**：厨师只能操作本工位工作项；换人、刷新、回执重传都不产生新工作项（状态去重 + 幂等键）。
- **传菜责任到份**：传菜员只确认自己实际接手、送达的份；一份到了不能关闭两份的工作；非接手人不能替确认。
- **出餐批次由实现者组织**：
  - `batch` 齐套：本轮全部做好才一次放行交接，少跑一轮但快菜多等；
  - `immediate` 分次：快菜做好立即放行，送得快但多跑一轮；
  - 成品超过菜单的“做好后允许等待秒数”，在时钟推进时**强制转处置**。
- **轮次结束条件**：该轮所有工作项已送达，或取消/处置事项全部确认完，本轮才结束；结账关桌另议，须所有轮次结束。

### 虚构菜单（时间单位＝模拟秒）

| 代码 | 菜名 | 工位 | 制作 | 做好后可等 | 日总量 |
| --- | --- | --- | --- | --- | --- |
| XH01 | 星焰小炒皇 | HOT 热菜 | 480（8 分钟） | 600 | 3 |
| JD02 | 翡翠水晶饺 | STM 蒸炖 | 120（2 分钟） | 600 | 5 |
| TL03 | 铁板黑椒牛柳 | HOT 热菜 | 420 | 480 | 2 |
| SH04 | 山泉老火汤 | STM 蒸炖 | 600 | 900 | 4 |
| BG05 | 冰霜鲜果杯 | CLD 冷菜 | 60 | 300 | 6 |
| DH06 | 招牌手作豆花 | CLD 冷菜 | 90 | 240 | 4 |

题面情形（同轮两道菜在独立工位各做 8 分钟、2 分钟，快菜可等 10 分钟，顾客 15 分钟＝900 秒前送齐）：
- 齐套路径：第 2 分钟快菜好→暂存，第 8 分钟慢菜好→一次交接两份，480 秒送齐；
- 分次路径：第 2 分钟先送快菜，第 8 分钟再送慢菜，同样 480 秒送齐。两条路径都有自动化测试。

---

## 2. 目录结构

```
107/
├── docker-compose.yml          # 一键启动 db + backend + frontend
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   ├── pytest.ini
│   ├── app/
│   │   ├── main.py             # FastAPI 路由（含 /api/seat/* 领位路由组）
│   │   ├── models.py           # SQLAlchemy 模型（含行锁/联合唯一约束、布局/方案/位置历史）
│   │   ├── services/domain.py  # 点单出餐状态机、预留耗用、齐套、超时处置、幂等、传菜地址重核
│   │   ├── services/seating.py # 领位状态机：申请/方案/拼桌组合/移桌/清理/入座交接
│   │   ├── clock.py seed.py security.py serializers.py schemas.py ...
│   └── tests/
│       ├── conftest.py
│       ├── test_scenarios.py   # 14 个点单出餐场景测试（五类冲突 + 两条出餐路径）
│       ├── test_seating.py     # 10 个领位场景测试（拼桌/移桌/被抢/撤回/改送/拆组合/幂等）
│       └── e2e_smoke.py        # 在线服务端到端冒烟（含领位全流程）
└── frontend/
    ├── Dockerfile nginx.conf
    └── src/views/              # 顾客/领位/厨房/传菜/管理/登录 六个视图
```

---

## 3. 一键启动（Docker Compose）

```bash
cd /workspace/107-feature-4
docker compose up --build
```

- 前端（顾客/领位/厨房/传菜/管理五屏）：http://localhost:8080
- 后端 API：http://localhost:8000
- 后端启动时自动建表并写入虚构菜单与员工种子，无需手动迁移。

> 当前隔离容器未安装 Docker 守护进程，故 Compose 配置作为交付物提供；下方第 4 节给出在预装运行时上的等价本地启动方式，且已实际验证。

---

## 4. 本地开发启动（使用容器预装运行时，已验证）

### 4.1 准备数据库

```bash
PGPASSWORD=ccdev psql -h 127.0.0.1 -U ccdev -d postgres \
  -c "CREATE DATABASE dining_platform OWNER ccdev;"
```

### 4.2 后端

```bash
cd /workspace/107-feature-4/backend
/opt/python-3.12/bin/python3 -m venv .venv
.venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
# 首次启动自动建表 + 种子；API 文档见 http://127.0.0.1:8000/docs
```

### 4.3 前端

```bash
cd /workspace/107-feature-4/frontend
npm install --cache ./.npm-cache      # 若 ~/.npm 缓存有权限问题，指定项目内缓存
npm run dev                            # http://127.0.0.1:5173 ，/api 自动代理到 8000
```

---

## 5. 测试账号（密码统一 `123456`，虚构）

| 账号 | 姓名 | 角色 | 工位/权限 |
| --- | --- | --- | --- |
| `host` | 林引 | 领位员 | 布局查看、新客登记、方案提出/批准/同意/移动/到桌/清理/入座 |
| `chef_hot` / `chef_hot2` | 贺灶 / 侯焱 | 厨师 | HOT 热菜（同工位两人，用于验证换人不重复开工） |
| `chef_stm` | 沈蒸 | 厨师 | STM 蒸炖 |
| `chef_cld` | 梁凉 | 厨师 | CLD 冷菜 |
| `runner_a` / `runner_b` | 阮传 / 饶达 | 传菜员 | 全工位接手/送达（两人用于争同一份） |
| `manager` | 管掌柜 | 值班经理 | 撤行、处置确认、关桌、布局查看 |

顾客页无需登录；员工接口凭登录令牌访问，路由按角色拦截。

---

## 6. 手动验证方式（建议路径）

### 6.1 领位（题面情形：模拟 0 秒 = 18:00）

1. 用 `host` 登录**领位台**：虚构平面图上 T1–T4 全空闲；先由顾客页开桌 `T3`（2 人）模拟老客在住。
2. 领位台登记新客：4 人、不可拆座、可等 600 秒。
3. **拼桌路径**：为该申请提拼桌方案 `T1+T2`（预计 180 秒）→ **批准**（T1/T2 变“已保留”，出现组合 `C-1`）→ 管理台推进时钟 180 秒（18:03）→ 方案转“可入座”→ **入座交接**：开出新桌次，位置为组合 `C-1`。再点一次入座，提示重复回执不新开桌次。
4. **移桌路径**（再登记一拨 4 人）：提移桌方案 `T3→T4`（预计 480 秒）→ 批准（仅 T4 保留）→ **老客同意** → **开始移动**（T3 标“移出中”、T4 标“移入目标”，双占用）→ 推进 300 秒后点**老客已到 T4**（提前点会被拒）→ T3 进入待清理区 → 再推进 180 秒后在平面图上**确认清理完成** → 方案可入座 → 新客 18:08 入座 T3。
5. **移动中出菜**：老客在 T3 点单并让传菜员接手一份（出餐单地址 T3）；完成移桌后，传菜屏该份变红提示“须重核”，直接送达被 409 拒绝，点“重核新地址 T4 并送达”才成功；已上桌的份历史地址仍是 T3。
6. **T4 被抢**：另提一个 `T3→T4` 方案但不批准，先去顾客页直接开桌 `T4`；回来批准方案，整组被 409 阻止。
7. **撤回同意**：移桌方案同意后、开始移动前点“撤回同意”：方案取消、T4 保留释放、新客回“待安排”。
8. **拼桌仅清一半**：拼桌新客用餐完毕由经理关桌，T1/T2 都进待清理区；只确认 T1 清理，组合 `C-1` 仍在且 T1 不能被新方案占用；T2 也确认后组合才拆除。

### 6.2 点单与出餐（既有路径）

1. 顾客页开桌次（如物理桌 `A1`）→ 加菜选规格/备注 → 选“齐套”或“分次”→ **确认下单**，观察菜单可售份数立即减少（预留）。
2. 分别用 `chef_hot`、`chef_stm` 登录厨房屏，对本工位工作项点**开做**（预留转耗用）；用 `chef_cld` 尝试操作热菜项，应被 403 拒绝。
3. 管理台点“+2 分钟”推进时钟：快菜自动做好；齐套策略下显示“齐套暂存”，传菜屏看不到；分次策略下传菜屏立即可接手。
4. 再推进到第 8 分钟：齐套策略两份同时放行。传菜员登录传菜屏，逐份**接手**→**确认到桌**。
5. 用两个浏览器分别登录 `runner_a`/`runner_b` 抢同一份：只有一人接手成功；非接手人确认到桌返回 403。
6. 让一份成品停留超过其“做好后可等秒数”（如豆花 240 秒）再推进时钟：自动出现 `wait_exceeded` 处置事项，经理确认后轮次方可结束。
7. 全部轮次结束后，经理在管理台**关桌结账**；对已关桌桌次重传接手/送达回执，应被拒绝或幂等忽略。

### 自动化验证（已实际执行）

```bash
cd /workspace/107-feature-4/backend
# 场景测试：自动创建并使用独立库 dining_test
.venv/bin/python -m pytest tests/test_scenarios.py tests/test_seating.py -v
# 在线端到端冒烟：先起一个指向独立库 dining_e2e 的实例（端口 8001），再运行
DATABASE_URL=postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/dining_e2e \
  .venv/bin/uvicorn app.main:app --port 8001 &
BASE=http://127.0.0.1:8001 .venv/bin/python tests/e2e_smoke.py
# 对同一库重复运行时，先重置再冒烟（RESET 会 TRUNCATE 目标库并重新种子）：
RESET=1 DATABASE_URL=postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/dining_e2e \
  BASE=http://127.0.0.1:8001 .venv/bin/python tests/e2e_smoke.py
```

本工作区实际执行结论：

- `pytest tests/`（test_scenarios + test_seating）→ **24 passed**；
- `tests/e2e_smoke.py` 对独立实例 → **ALL PASS（31 项断言，含领位全流程 19 项）**；
- 前端 `npm run build` → 构建成功；Vite dev 对 `/host` 及全部 6 个视图模块转译返回 200。

### 五类必现冲突与对应测试

| 冲突 | 测试 | 核对点 |
| --- | --- | --- |
| 两人争最后一份 | `test_two_sessions_compete_for_last_two_portions`（真实双线程）、`test_two_runners_compete_for_same_portion` | 行锁下恰好一桌抢齐 2 份、另一桌 409；一份只被一个传菜员接手 |
| 改单撞上开做 | `test_reduce_line_collides_with_started_portion`、`test_withdraw_after_started_creates_disposal_no_restock` | 减份整体拒绝且数据不变；撤行则已开做份转处置、耗用不回库 |
| 两份只到一份 | `test_runner_cannot_close_two_with_one_portion` | 整笔 409 无副作用、非接手人 403、逐份确认、未收份数准确 |
| 旧桌次晚到 | `test_late_receipt_for_closed_session_rejected` | 关桌后接手 409、送达幂等忽略、构造幽灵项仍被旧桌次守卫拦截 |
| 等待超限 | `test_wait_exceeded_forces_disposal_without_restock` | 超时强制转处置、耗用不变、确认处置后轮次才结束、顾客未收 +1 |

另有 `test_batch_policy_waits_and_releases_together` / `test_immediate_policy_delivers_fast_dish_at_minute_2`
覆盖第 8 分钟齐套一次送、与第 2/8 分钟分次送两条过程，并断言 480 秒 < 900 秒送齐；
`test_batch_held_released_when_last_pending_item_withdrawn` 回归验证：齐套暂存的快菜在慢菜被撤行后必须放行，不产生死锁。

### 领位场景与对应测试（tests/test_seating.py）

| 题面要求 | 测试 | 核对点 |
| --- | --- | --- |
| 拼桌 18:03 入座 | `test_combine_plan_full_flow_seats_at_1803` | ETA=180、批准后成员保留、组合标识 `C-1`、准备未到入座 409、到点自动可入座、唯一位置=组合 |
| 移客腾桌 18:08 入座 | `test_move_plan_full_flow_seats_at_1808` | ETA=480、未同意不能移动、移动中双占用且不可取消、移动/清理时长门禁、老客到 T4 才更新唯一位置、T3 待清理区 |
| T4 被抢 | `test_t4_snatched_before_approval_blocks_plan` | 批准前目的桌被开桌抢走，批准整组 409，老客不受影响 |
| 未开始移桌时撤回同意 | `test_consent_withdrawn_before_move_cancels_plan` | 方案取消、T4 保留释放、新客回待安排 |
| 移动中出菜 | `test_undelivered_dishes_redirect_after_move` | 在传的旧地址出餐单 409 须重核、重核后送 T4、移动后接手的直接送 T4、已上桌历史仍是 T3 |
| 拼桌仅清一半 | `test_combo_dissolve_requires_all_members_restored` | 退桌后成员全进待清理区、仅清一半组合不拆且成员不可被占用、全恢复才拆组合 |
| 重复入座回执 | `test_duplicate_seat_receipt_idempotent` | 幂等键重放返回首次结果、无键重复回执状态机幂等、全场只开一个桌次 |
| 不能只加总空椅 | `test_empty_chair_sum_is_not_enough` | 空椅 6 ≥ 4 但不相邻不能拼、单桌坐不下、开桌超容量 422，只有批准方案可行 |
| 成员被占阻止整组 | `test_member_occupied_blocks_combine_approval` | 整组 409、无部分锁定、未创建组合 |
| 领位权限 | `test_seating_requires_host_role` | 非领位员 403、无令牌 401 |

---

## 7. 主要 API 一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/auth/login` | 员工登录发令牌 |
| GET/POST | `/api/clock`、`/api/clock/advance` | 读取/推进模拟时钟（推进时自动做好 + 超时处置 + 拼桌备妥） |
| GET | `/api/dishes` | 菜单与实时可售/预留/耗用 |
| POST | `/api/sessions` | 开桌次（布局内的桌须空闲且人数不超座位，开桌即绑定唯一位置） |
| POST | `/api/sessions/{id}/confirm` | 顾客确认→预留+生成工作项（支持 `Idempotency-Key`） |
| POST/PATCH | `/api/lines/{id}/cancel`、`/api/lines/{id}` | 未开做退单 / 减份改单 |
| POST | `/api/lines/{id}/withdraw` | 经理撤行（已开做转处置） |
| GET/POST | `/api/kitchen/board`、`/api/kitchen/start`、`/api/kitchen/complete` | 本工位厨房屏与开做/做好 |
| GET/POST | `/api/runner/board`、`/api/runner/handover`、`/api/runner/serve` | 传菜屏与份级接手/送达（接手记出餐单地址；送达支持 `expected_addresses` 重核） |
| GET/POST | `/api/disposals`、`/api/disposals/{id}/confirm` | 处置事项与经理确认 |
| GET | `/api/seat/layout` | 虚构平面图：桌状态/组合/待清理区/门店批准参数 |
| POST/GET | `/api/seat/requests` | 新客登记 / 申请列表（新客状态） |
| POST | `/api/seat/requests/{id}/plans` | 提方案：`combine`（成员桌列表）或 `move`（源桌→目的桌），校验容量/相邻/可等时长 |
| POST | `/api/seat/plans/{id}/approve` | 批准方案：保留目标桌（拼桌建组合标识；成员被占整组 409） |
| POST | `/api/seat/plans/{id}/consent` | 老客同意/撤回移桌（移动开始后才不可撤回） |
| POST | `/api/seat/plans/{id}/start-move`、`/arrive` | 开始移动（双占用）/ 老客到桌确认（满移动时长才更新唯一位置） |
| POST | `/api/seat/tables/{id}/clean-done` | 清理确认（满清理时长；联动方案可入座/组合拆除） |
| POST | `/api/seat/plans/{id}/seat` | 入座交接：开桌次并绑定位置（幂等，重复回执不新开桌次） |
| POST | `/api/seat/plans/{id}/cancel`、`/api/seat/requests/{id}/cancel` | 取消方案（移动中不可取消）/ 取消申请 |
| GET | `/api/events` | 全量事件流（审计） |
| POST | `/api/sessions/{id}/close` | 全部轮次结束后关桌结账（布局位置转入待清理区） |

写操作均接受可选 `Idempotency-Key` 请求头；服务端对工作项状态机再做一次去重，双保险保证重传不产生重复效果。
