<template>
  <div class="page">
    <!-- 虚构平面图 -->
    <div class="card">
      <div class="spread">
        <h3 style="margin:0">🗺️ 虚构平面图 · 门店已批准布局</h3>
        <span class="clock-badge">当前 <b>{{ fmt(layout.now) }}</b></span>
      </div>
      <p class="tiny muted" style="margin:8px 0">
        座位数、相邻拼接关系、准备/移动/清理时长均为门店批准值，软件只执行不判断真实消防通道。
        <span v-if="layout.config">
          已批准拼接：<b>{{ adjText }}</b>｜移桌 {{ layout.config.move_seconds }}s｜清理 {{ layout.config.default_clean_seconds }}s
        </span>
      </p>
      <div class="floor">
        <div v-for="t in layout.tables" :key="t.id" class="table-card"
             :class="['st-' + t.status, t.move_role ? 'mv-' + t.move_role : '']">
          <div class="spread">
            <b style="font-size:15px">{{ t.code }}</b>
            <span class="badge" :class="tableBadge(t.status)">{{ tableStatusText(t.status) }}</span>
          </div>
          <div class="tiny muted">{{ t.seats }} 座 · {{ t.zone }}</div>
          <div v-if="t.combo_code" class="tiny">🔗 组合 <b>{{ t.combo_code }}</b></div>
          <div v-if="t.current_session" class="tiny">
            桌次 <b>{{ t.current_session.code }}</b>（{{ t.current_session.party_size }} 人）
          </div>
          <div v-if="t.move_role" class="tiny" style="color:var(--purple);font-weight:600">
            {{ t.move_role === 'moving_out' ? '↗ 移出中（仍归老客）' : '↘ 移入目标（已锁定）' }}
          </div>
          <div v-if="t.status === 'cleaning'" class="tiny" style="color:var(--red)">
            🧹 待清理区{{ t.clean_ready_at != null && layout.now < t.clean_ready_at ? `（还需 ${t.clean_ready_at - layout.now}s）` : '' }}
          </div>
          <button v-if="t.status === 'cleaning'" class="green" style="width:100%;margin-top:6px;padding:4px"
                  :disabled="layout.now < t.clean_ready_at" @click="cleanDone(t)">
            {{ layout.now < t.clean_ready_at ? '清理中…' : '确认清理完成' }}
          </button>
        </div>
      </div>
      <div class="tiny" style="margin-top:8px">
        <span v-if="layout.cleaning?.length" style="color:var(--red)">待清理区：{{ layout.cleaning.join('、') }}</span>
        <span v-else class="muted">待清理区：无</span>
        <span class="muted">｜组合：</span>
        <span v-if="layout.combos?.length" class="mono">
          {{ layout.combos.map(c => `${c.code}[${c.members.join('+')}]·${c.status === 'active' ? '生效' : '已拆'}`).join('，') }}
        </span>
        <span v-else class="muted">无</span>
      </div>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <!-- 新客登记 + 申请列表 -->
      <div>
        <div class="card">
          <h3>① 新客登记 <span class="tiny muted">（空椅加总 ≠ 可安排，必须提方案）</span></h3>
          <div class="row">
            <div><label>人数</label><input v-model.number="draft.party_size" type="number" min="1" max="20" style="width:70px" /></div>
            <div><label>可等（秒）</label><input v-model.number="draft.max_wait_seconds" type="number" min="0" max="7200" step="60" style="width:90px" /></div>
            <div><label>可拆座</label>
              <select v-model="draft.splittable"><option :value="false">不可拆</option><option :value="true">可拆</option></select>
            </div>
            <div style="flex:1"><label>备注</label><input v-model="draft.note" style="width:100%" placeholder="如：四位 18:00 到店" /></div>
            <button class="primary" style="align-self:flex-end" @click="createRequest">登记</button>
          </div>
        </div>

        <div class="card" style="margin-top:16px">
          <h3>② 领位申请（新客状态）</h3>
          <div v-for="r in requests" :key="r.id" class="item-card"
               :style="{ marginBottom: '8px', cursor: 'pointer', borderLeft: selected?.id === r.id ? '4px solid var(--primary)' : '4px solid transparent' }"
               @click="select(r)">
            <div class="spread">
              <b class="mono">{{ r.code }}</b>
              <span class="badge" :class="reqBadge(r.status)">{{ reqStatusText(r.status) }}</span>
            </div>
            <div class="tiny muted">
              {{ r.party_size }} 人 · {{ r.splittable ? '可拆座' : '不可拆座' }} · 可等 {{ r.max_wait_seconds }}s
              <span v-if="r.session_code">｜桌次 {{ r.session_code }}</span>
              <span v-if="r.note">｜{{ r.note }}</span>
            </div>
            <div class="tiny" v-if="r.plans?.length">
              方案：{{ r.plans.map(p => `${p.code}(${planStatusText(p.status)})`).join('，') }}
            </div>
          </div>
          <p v-if="!requests.length" class="muted tiny">暂无申请</p>
        </div>
      </div>

      <!-- 方案区 -->
      <div>
        <div class="card" v-if="selected">
          <h3>③ 为 {{ selected.code }} 提方案（{{ selected.party_size }} 人，可等 {{ selected.max_wait_seconds }}s）</h3>
          <div class="grid" style="gap:10px">
            <div class="item-card" style="background:var(--gray-soft)">
              <b class="tiny">拼桌方案（组合标识，成员被占则整组阻止）</b>
              <div class="row" style="margin-top:6px">
                <label v-for="t in combinableTables" :key="t.id" class="tiny" style="margin:0;display:flex;gap:3px;align-items:center">
                  <input type="checkbox" :value="t.code" v-model="combinePick" />{{ t.code }}({{ t.seats }}座)
                </label>
                <span v-if="!combinableTables.length" class="tiny muted">无空闲桌可拼</span>
              </div>
              <button style="margin-top:6px" :disabled="combinePick.length < 2" @click="proposeCombine">提出拼桌方案</button>
            </div>
            <div class="item-card" style="background:var(--gray-soft)">
              <b class="tiny">移桌腾桌方案（老客同意 → 移动 → 清理 → 新客入座）</b>
              <div class="row" style="margin-top:6px">
                <select v-model="moveFrom">
                  <option value="">源桌（在住老客）</option>
                  <option v-for="t in occupiedTables" :key="t.id" :value="t.code">
                    {{ t.code }}（{{ t.seats }}座 · {{ t.current_session?.party_size }}人 · {{ t.current_session?.code }}）
                  </option>
                </select>
                <span>→</span>
                <select v-model="moveTo">
                  <option value="">目的桌（空闲）</option>
                  <option v-for="t in freeTables" :key="t.id" :value="t.code">{{ t.code }}（{{ t.seats }}座）</option>
                </select>
                <button :disabled="!moveFrom || !moveTo" @click="proposeMove">提出移桌方案</button>
              </div>
            </div>
          </div>
        </div>

        <div class="card" style="margin-top:16px" v-if="selected">
          <h3>④ 方案流水线（批准后只是保留目标桌）</h3>
          <div v-for="p in selected.plans" :key="p.id" class="item-card" style="margin-bottom:10px">
            <div class="spread">
              <b class="mono">{{ p.code }}</b>
              <span class="badge" :class="planBadge(p.status)">{{ planStatusText(p.status) }}</span>
            </div>
            <div class="tiny muted" style="margin-top:4px">
              <template v-if="p.kind === 'combine'">
                拼桌 {{ p.member_tables.join(' + ') }}<span v-if="p.combo_code">｜组合 <b>{{ p.combo_code }}</b></span>
                ｜准备 {{ p.eta_seconds }}s<span v-if="p.prep_ready_at != null">｜{{ fmt(p.prep_ready_at) }} 备妥</span>
              </template>
              <template v-else>
                移桌 {{ p.move_from }}（{{ p.move_session_code }}）→ {{ p.move_to }}，腾出 {{ p.target_table }}
                ｜预计 {{ p.eta_seconds }}s 可入座
                <span v-if="p.consent !== 'none'">｜老客同意：{{ p.consent === 'agreed' ? '已同意' : '已撤回' }}</span>
              </template>
            </div>
            <div class="row" style="margin-top:8px">
              <template v-if="p.status === 'proposed'">
                <button class="primary" @click="act(p, 'approve')">批准（保留目标桌）</button>
                <button class="ghost" @click="cancelPlan(p)">取消</button>
              </template>
              <template v-else-if="p.status === 'preparing'">
                <span class="tiny muted">拼接准备中，{{ fmt(p.prep_ready_at) }} 备妥（推进时钟后自动转可入座）</span>
                <button class="ghost" @click="cancelPlan(p)">取消</button>
              </template>
              <template v-else-if="p.status === 'approved'">
                <button class="primary" @click="consent(p, true)">老客同意移桌</button>
                <button class="red" @click="consent(p, false)">老客拒绝</button>
                <button class="ghost" @click="cancelPlan(p)">取消</button>
              </template>
              <template v-else-if="p.status === 'consented'">
                <button class="primary" @click="act(p, 'start-move')">开始移动（双占用）</button>
                <button class="red" @click="consent(p, false)">撤回同意</button>
                <button class="ghost" @click="cancelPlan(p)">取消</button>
              </template>
              <template v-else-if="p.status === 'moving'">
                <span class="tiny muted">移动中：{{ p.move_from }} 仍归老客，{{ p.move_to }} 已锁定；满 {{ layout.config?.move_seconds }}s 后确认老客到桌</span>
                <button class="primary" @click="act(p, 'arrive')">老客已到 {{ p.move_to }}</button>
              </template>
              <template v-else-if="p.status === 'clearing'">
                <span class="tiny" style="color:var(--red)">老客已到 {{ p.move_to }}；{{ p.move_from }} 在待清理区，清理确认后可入座</span>
              </template>
              <template v-else-if="p.status === 'ready'">
                <button class="green" @click="seat(p)">入座交接（开桌次）</button>
                <button class="ghost" @click="cancelPlan(p)">取消</button>
              </template>
              <template v-else-if="p.status === 'seated'">
                <span class="tiny muted">已于 {{ fmt(p.seated_at) }} 入座</span>
              </template>
              <template v-else>
                <span class="tiny muted">已取消：{{ p.cancel_reason }}</span>
              </template>
            </div>
          </div>
          <p v-if="!selected.plans?.length" class="muted tiny">还没有方案；空椅加总不等于可安排，请先在上方提方案。</p>
        </div>
        <div class="card" v-else>
          <p class="muted tiny">← 从左侧选择一个领位申请，为它提拼桌或移桌方案。</p>
        </div>
      </div>
    </div>

    <!-- 事件流 -->
    <div class="card" style="margin-top:16px">
      <h3>📜 领位事件流</h3>
      <table>
        <thead><tr><th>时刻</th><th>事件</th><th>操作人</th><th>内容</th></tr></thead>
        <tbody>
          <tr v-for="(e, idx) in events" :key="idx">
            <td class="mono">{{ fmt(e.ts) }}</td>
            <td><b>{{ e.kind }}</b></td>
            <td>{{ e.actor }}</td>
            <td class="tiny muted">{{ JSON.stringify(e.payload) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { api, uuidKey } from '../api/client'

const layout = ref({ now: 0, tables: [], adjacencies: [], combos: [], cleaning: [], config: null })
const requests = ref([])
const events = ref([])
const selected = ref(null)
const draft = ref({ party_size: 4, max_wait_seconds: 600, splittable: false, note: '' })
const combinePick = ref([])
const moveFrom = ref('')
const moveTo = ref('')
let timer = null

const fmt = (sec) => sec == null ? '—'
  : `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`
const tableStatusText = (s) => ({ free: '空闲', occupied: '有客', reserved: '已保留', cleaning: '待清理' }[s])
const tableBadge = (s) => ({ free: 'b-served', occupied: 'b-cooking', reserved: 'b-ready', cleaning: 'b-disposal' }[s])
const reqStatusText = (s) => ({ waiting: '待安排', planned: '方案执行中', seated: '已入座', cancelled: '已取消' }[s])
const reqBadge = (s) => ({ waiting: 'b-ready', planned: 'b-cooking', seated: 'b-served', cancelled: 'b-cancelled' }[s])
const planStatusText = (s) => ({
  proposed: '已提出', preparing: '拼桌准备中', approved: '已批准·待同意', consented: '已同意·待移动',
  moving: '移动中', clearing: '源桌待清理', ready: '可入座', seated: '已入座', cancelled: '已取消',
}[s])
const planBadge = (s) => ({
  proposed: 'b-draft', preparing: 'b-cooking', approved: 'b-ready', consented: 'b-ready',
  moving: 'b-serving', clearing: 'b-disposal', ready: 'b-served', seated: 'b-served', cancelled: 'b-cancelled',
}[s])

const adjText = computed(() =>
  (layout.value.adjacencies || []).map((a) => `${a.a}↔${a.b}(${a.prep_seconds}s)`).join('、') || '无')
const freeTables = computed(() => layout.value.tables.filter((t) => t.status === 'free' && !t.combo_code))
const occupiedTables = computed(() => layout.value.tables.filter((t) => t.status === 'occupied' && t.current_session && !t.combo_code))
const combinableTables = computed(() => layout.value.tables.filter((t) => t.status === 'free' && !t.combo_code))

async function load() {
  try {
    const [lay, reqs, ev] = await Promise.all([
      api.get('/seat/layout'), api.get('/seat/requests'), api.get('/events?limit=60'),
    ])
    layout.value = lay
    requests.value = reqs
    events.value = ev.filter((e) => e.kind.startsWith('seat.') || e.kind.startsWith('table.'))
    if (selected.value) {
      const cur = reqs.find((r) => r.id === selected.value.id)
      selected.value = cur || null
    }
  } catch (e) { window.$toast(e.message, 'err') }
}
function select(r) {
  selected.value = r
  combinePick.value = []
  moveFrom.value = ''
  moveTo.value = ''
}
async function createRequest() {
  try {
    const r = await api.post('/seat/requests', { ...draft.value }, uuidKey())
    window.$toast(`已登记 ${r.code}（${r.party_size} 人）`)
    draft.value.note = ''
    await load()
    select(requests.value.find((x) => x.id === r.id))
  } catch (e) { window.$toast(e.message, 'err') }
}
async function proposeCombine() {
  try {
    const p = await api.post(`/seat/requests/${selected.value.id}/plans`,
      { kind: 'combine', table_codes: combinePick.value }, uuidKey())
    window.$toast(`方案 ${p.code} 已提出：拼 ${p.member_tables.join('+')}，预计 ${p.eta_seconds}s`)
    combinePick.value = []
    load()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function proposeMove() {
  try {
    const p = await api.post(`/seat/requests/${selected.value.id}/plans`,
      { kind: 'move', from_table_code: moveFrom.value, to_table_code: moveTo.value }, uuidKey())
    window.$toast(`方案 ${p.code} 已提出：${p.move_from}→${p.move_to}，预计 ${p.eta_seconds}s`)
    moveFrom.value = ''
    moveTo.value = ''
    load()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function act(p, action) {
  const labels = { approve: '已批准并保留目标桌', 'start-move': '移动已开始', arrive: '老客已到目的桌' }
  try {
    await api.post(`/seat/plans/${p.id}/${action}`, {}, uuidKey())
    window.$toast(`${p.code}：${labels[action] || '操作成功'}`)
    load()
  } catch (e) { window.$toast(e.message, 'err'); load() }
}
async function consent(p, agreed) {
  const msg = agreed ? `确认老客同意从 ${p.move_from} 移到 ${p.move_to}？` : `确认老客${p.consent === 'agreed' ? '撤回同意' : '拒绝移桌'}？方案将取消并释放保留。`
  if (!confirm(msg)) return
  try {
    await api.post(`/seat/plans/${p.id}/consent`, { agreed }, uuidKey())
    window.$toast(agreed ? '已记录老客同意' : '同意已撤回，方案取消')
    load()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function cancelPlan(p) {
  if (!confirm(`取消方案 ${p.code}？保留的桌将被释放。`)) return
  try {
    await api.post(`/seat/plans/${p.id}/cancel`, { reason: 'host_cancelled' }, uuidKey())
    window.$toast('方案已取消')
    load()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function seat(p) {
  if (!confirm(`确认 ${selected.value.party_size} 位新客入座 ${p.kind === 'combine' ? p.combo_code : p.target_table}？将开新桌次。`)) return
  try {
    const r = await api.post(`/seat/plans/${p.id}/seat`, {}, uuidKey())
    window.$toast(r.duplicated ? '重复回执：已入座过，未新开桌次' : `已入座，桌次 ${r.session.code}（位置 ${r.session.current_location}）`)
    load()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function cleanDone(t) {
  try {
    await api.post(`/seat/tables/${t.id}/clean-done`, {}, uuidKey())
    window.$toast(`${t.code} 清理完成`)
    load()
  } catch (e) { window.$toast(e.message, 'err') }
}

onMounted(() => { load(); timer = setInterval(load, 4000) })
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.floor { display: flex; gap: 12px; flex-wrap: wrap; }
.table-card {
  border: 2px solid var(--line); border-radius: 12px; padding: 10px 12px;
  min-width: 150px; background: #fff;
}
.table-card.st-free { border-color: #86efac; }
.table-card.st-occupied { border-color: #fbbf24; }
.table-card.st-reserved { border-color: #93c5fd; background: #eff6ff; }
.table-card.st-cleaning { border-color: #fca5a5; background: #fef2f2; }
.table-card.mv-moving_out { box-shadow: 0 0 0 2px var(--purple-soft); }
.table-card.mv-incoming { box-shadow: 0 0 0 2px var(--purple); }
</style>
