<template>
  <div class="page">
    <div class="card spread">
      <div>
        <h3 style="margin:0">🛎️ 传菜屏 · 传菜员 {{ store.staff?.name }}</h3>
        <span class="tiny muted">只确认自己实际接手和送达的份数；一份到了不能关两份的工作，重传回执幂等不重复计数</span>
      </div>
      <span class="clock-badge">当前 <b>{{ fmt(board.now) }}</b></span>
    </div>

    <div class="grid grid-2" style="margin-top:16px">
      <div class="card">
        <h3>可接手的成品（做好待传）<span class="pill-count">{{ board.ready_to_take.length }}</span></h3>
        <p class="tiny muted">齐套暂存中的成品不会出现在这里；被别人抢走的份会自动消失。</p>
        <div class="grid" style="gap:10px">
          <div v-for="i in board.ready_to_take" :key="i.id" class="item-card">
            <div class="spread">
              <span class="code">{{ i.code }}</span>
              <span class="badge b-ready">待传 · 截止 {{ fmt(i.ready_deadline) }}</span>
            </div>
            <div class="kv" style="margin-top:6px">
              <span class="k">菜品</span><span>{{ i.dish_name }}</span>
              <span class="k">规格</span><span>{{ i.spec_text }}</span>
              <span class="k">桌次行</span><span class="mono">L{{ i.line_no }}-{{ i.seq }}</span>
              <span class="k">工位</span><span>{{ stationText(i.station) }}</span>
              <span class="k">送往</span><span><b>{{ i.current_address || '—' }}</b>（桌次当前位置）</span>
            </div>
            <button class="blue" style="width:100%;margin-top:8px" @click="handover([i.id])">我接手这一份</button>
          </div>
          <p v-if="!board.ready_to_take.length" class="muted tiny">暂无可接手成品</p>
        </div>
      </div>

      <div class="card">
        <h3>我在传的份（接手后逐份确认到桌）<span class="pill-count">{{ board.my_serving.length }}</span></h3>
        <div class="grid" style="gap:10px">
          <div v-for="i in board.my_serving" :key="i.id" class="item-card"
               :style="i.address_changed ? 'border-left:4px solid var(--red)' : 'border-left:4px solid var(--purple)'">
            <div class="spread">
              <span class="code">{{ i.code }}</span>
              <span class="badge b-serving">我已接手 {{ fmt(i.handed_at) }}</span>
            </div>
            <div class="kv" style="margin-top:6px">
              <span class="k">菜品</span><span>{{ i.dish_name }}</span>
              <span class="k">规格</span><span>{{ i.spec_text }}</span>
              <span class="k">桌次行</span><span class="mono">L{{ i.line_no }}-{{ i.seq }}</span>
              <span class="k">出餐单地址</span><span><b>{{ i.address_snapshot || '—' }}</b></span>
            </div>
            <div v-if="i.address_changed" class="addr-warn">
              ⚠️ 桌次已移至 <b>{{ i.current_address }}</b>，出餐单地址 {{ i.address_snapshot }} 已过期，须重核新地址后送达
            </div>
            <button :class="i.address_changed ? 'red' : 'green'" style="width:100%;margin-top:8px" @click="serve([i.id])">
              {{ i.address_changed ? `重核新地址 ${i.current_address} 并送达` : '确认这一份送到桌' }}
            </button>
          </div>
          <p v-if="!board.my_serving.length" class="muted tiny">你还没有接手任何份</p>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, onUnmounted, reactive } from 'vue'
import { api, store, uuidKey } from '../api/client'

const board = reactive({ now: 0, ready_to_take: [], my_serving: [] })
let timer = null
const stationMap = { HOT: '热菜', STM: '蒸炖', CLD: '冷菜', STD: '标配' }
const stationText = (s) => stationMap[s] || s
const fmt = (sec) => `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`

async function load() {
  try {
    const r = await api.get('/runner/board')
    Object.assign(board, r)
  } catch (e) { window.$toast(e.message, 'err') }
}
async function handover(ids) {
  try {
    const r = await api.post('/runner/handover', { item_ids: ids }, uuidKey())
    window.$toast(`接手 ${r.taken.length} 份`)
    load()
  } catch (e) { window.$toast(e.message, 'err') }
}
async function serve(ids) {
  try {
    const r = await api.post('/runner/serve', { item_ids: ids }, uuidKey())
    if (r.rejected.length) window.$toast(r.rejected[0].reason)
    else window.$toast(`确认到桌 ${r.served.length} 份`)
    load()
  } catch (e) {
    // 旧地址出餐单须重核：确认新地址后带 expected_addresses 重试
    if (e.status === 409 && e.message.includes('须重核')) {
      const item = board.my_serving.find((i) => i.id === ids[0])
      const cur = item?.current_address
      if (!cur) { window.$toast(e.message, 'err'); return }
      if (!confirm(`${e.message}\n\n确认已现场核对新地址 ${cur} 并送达？`)) return
      try {
        const r = await api.post('/runner/serve',
          { item_ids: ids, expected_addresses: { [ids[0]]: cur } }, uuidKey())
        window.$toast(`已按新地址 ${cur} 送达 ${r.served.length} 份`)
        load()
      } catch (e2) { window.$toast(e2.message, 'err') }
      return
    }
    window.$toast(e.message, 'err')
  }
}

onMounted(() => { load(); timer = setInterval(load, 2500) })
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.addr-warn {
  margin-top: 8px; padding: 6px 10px; border-radius: 8px;
  background: var(--red-soft); color: var(--red); font-size: 12px; font-weight: 600;
}
</style>
