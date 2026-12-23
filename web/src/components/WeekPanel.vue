<script setup lang="ts">
import { ArrowUpRight } from '@lucide/vue'
import { computed } from 'vue'
import { change, dayMonth, dayName, shortDay, week } from '@/lib/overview'

defineProps<{ disabled: boolean }>()
defineEmits<{ ask: [question: string] }>()

const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 })
const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 0 })

const view = computed(() => {
  if (!week.value) return null
  const { days, top_items, revenue, is_last_week } = week.value
  const best = days.reduce((a, b) => (b.revenue > a.revenue ? b : a))
  const [from, to] = [days[0]!.date, days.at(-1)!.date]
  return {
    ...week.value,
    best,
    share: Math.round((best.revenue / revenue) * 100),
    most: top_items[0]?.quantity ?? 1,
    period: `${dayMonth(from)} to ${dayMonth(to)}`,
    // Imported data can end long ago: then the dates say which week it is.
    title: is_last_week ? ' last week' : '',
    when: is_last_week ? 'last week' : `from ${from} to ${to}`,
  }
})
</script>

<template>
  <!-- The blocks are there before their figures, so nothing moves when these arrive. -->
  <div class="panel">
    <section class="tile revenue-tile" :aria-busy="!view">
      <template v-if="view">
        <header>
          <h2>Revenue{{ view.title }}, TRY</h2>
          <button
            type="button"
            :disabled="disabled"
            aria-label="Ask about revenue per day"
            title="Ask about revenue per day"
            @click="$emit('ask', `What was our revenue per day ${view.when}?`)"
          >
            <ArrowUpRight aria-hidden="true" />
          </button>
        </header>
        <p class="huge">{{ number.format(view.revenue) }}</p>
        <p>{{ [view.period, change(view)].filter(Boolean).join(', ') }}</p>
        <ol class="week">
          <li v-for="day in view.days" :key="day.date" :class="day === view.best && 'best'">
            <span class="column-box">
              <span class="column" :style="{ height: `${(day.revenue / view.best.revenue) * 100}%` }">
                <span class="amount">{{ compact.format(day.revenue) }}</span>
              </span>
            </span>
            <span>{{ shortDay(day.date) }}</span>
          </li>
        </ol>
      </template>
    </section>

    <section class="tile items-tile bg-card" :aria-busy="!view">
      <template v-if="view">
        <header>
          <h2>Best sellers{{ view.title }}</h2>
          <button
            type="button"
            :disabled="disabled"
            aria-label="Ask about the best sellers"
            title="Ask about the best sellers"
            @click="$emit('ask', `What were the top 10 items ${view.when}?`)"
          >
            <ArrowUpRight aria-hidden="true" />
          </button>
        </header>
        <ol class="items">
          <li v-for="item in view.top_items" :key="item.name">
            <span class="truncate" :title="item.name">{{ item.name }}</span>
            <span>
              <span
                class="block h-3 min-w-1 rounded-r bg-chart"
                :style="{ width: `${(item.quantity / view.most) * 100}%` }"
              />
            </span>
            <strong class="text-right tabular-nums">{{ number.format(item.quantity) }}</strong>
          </li>
        </ol>
      </template>
    </section>

    <section class="tile day-tile" :aria-busy="!view">
      <template v-if="view">
        <header>
          <h2>Best day by revenue{{ view.title }}</h2>
          <button
            type="button"
            :disabled="disabled"
            aria-label="Ask what sold best that day"
            title="Ask what sold best that day"
            @click="$emit('ask', `What sold best on ${view.best.date}?`)"
          >
            <ArrowUpRight aria-hidden="true" />
          </button>
        </header>
        <div>
          <p class="big">
            {{ dayName(view.best.date) }},<br />{{ ' ' }}{{ number.format(view.best.revenue) }} TRY
          </p>
          <p>
            {{ dayMonth(view.best.date) }}, {{ number.format(view.best.orders) }} orders,
            {{ view.share }}% of the week's revenue
          </p>
        </div>
      </template>
    </section>

    <section class="tile orders-tile" :aria-busy="!view">
      <template v-if="view">
        <header>
          <h2>Orders{{ view.title }}</h2>
          <button
            type="button"
            :disabled="disabled"
            aria-label="Ask at what hours orders come in"
            title="Ask at what hours orders come in"
            @click="$emit('ask', `At what hours did orders come in ${view.when}?`)"
          >
            <ArrowUpRight aria-hidden="true" />
          </button>
        </header>
        <div>
          <p class="big">
            {{ number.format(view.orders) }} orders,<br />{{ ' ' }}{{ number.format(view.average) }} TRY each
          </p>
          <p>Paid orders and their average bill</p>
        </div>
      </template>
    </section>
  </div>
</template>

<style scoped>
.panel {
  display: flex;
  flex-direction: column;
  gap: 0.875rem;
  min-height: 100%;
}
.tile {
  display: flex;
  flex: none;
  flex-direction: column;
  justify-content: space-between;
  gap: 0.75rem;
  min-width: 0;
  min-height: 8.75rem;
  padding: 1.25rem 1.5rem;
  border-radius: 1.625rem;
}
.huge {
  font-size: clamp(2.5rem, 1.75rem + 1.6vw, 4rem);
  font-weight: 700;
  line-height: 1;
  letter-spacing: -0.045em;
}
.big {
  margin-bottom: 0.25rem;
  font-size: clamp(1.5rem, 1.1rem + 0.8vw, 2rem);
  font-weight: 700;
  line-height: 1.08;
  letter-spacing: -0.03em;
}
/* Takes the height that is left. */
.revenue-tile {
  flex: 1 0 21rem;
  justify-content: flex-start;
  gap: 0.375rem;
  background: var(--yellow);
  color: var(--yellow-ink);
}
.items-tile {
  min-height: 14.5rem;
}
.day-tile {
  background: var(--coral);
  color: var(--coral-ink);
}
.orders-tile {
  background: var(--mint);
  color: var(--mint-ink);
}
.items li {
  display: grid;
  grid-template-columns: minmax(0, 8rem) minmax(0, 1fr) auto;
  align-items: center;
  gap: 0.75rem;
  padding-block: 0.1875rem;
}
.items strong {
  min-width: 3rem;
}
.week {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 0.375rem;
  flex: 1;
  min-height: 10rem;
  margin-top: 0.25rem;
  font-size: 0.875rem;
  text-align: center;
}
.week li {
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
}
h2 {
  font-size: 1.125rem;
  font-weight: 600;
}
header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 1rem;
}
header button {
  display: grid;
  place-items: center;
  width: 2.75rem;
  height: 2.75rem;
  margin: -0.625rem -0.75rem -0.625rem 0;
  border-radius: 0.875rem;
  flex: none;
}
header button:enabled:hover {
  background: color-mix(in srgb, currentcolor 14%, transparent);
}
header button:focus-visible {
  outline-color: currentcolor;
}
header svg {
  width: 1.375rem;
}
.column-box {
  position: relative;
  flex: 1;
  margin-top: 1.75rem; /* the figure on the highest column */
}
.amount {
  position: absolute;
  inset: auto 0 100%;
  padding-bottom: 0.25rem;
  font-weight: 600;
}
.column {
  position: absolute;
  inset: auto 0 0;
  border-radius: 0.375rem 0.375rem 0 0;
  background: var(--yellow-ink);
}
.best .column {
  background: var(--coral);
}
button:disabled {
  opacity: 0.6;
}
/* All four blocks without scrolling, from a laptop's height up. */
@media (width >= 80rem) and (height < 73rem) {
  .panel {
    gap: 0.625rem;
  }
  .tile {
    gap: 0.25rem;
    min-height: 0;
    padding: 0.875rem 1.25rem;
    font-size: 0.9375rem;
  }
  .revenue-tile {
    flex-basis: 14rem;
  }
  .week {
    min-height: 6rem;
  }
  .items li {
    padding-block: 0;
  }
  .huge {
    font-size: 2.5rem;
  }
  .big {
    font-size: 1.5rem;
  }
  .big br {
    display: none;
  }
}
</style>
