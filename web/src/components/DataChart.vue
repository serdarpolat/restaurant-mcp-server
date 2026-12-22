<script setup lang="ts">
import { computed, ref } from 'vue'
import { axis, type Chart } from '@/lib/chart'

const props = defineProps<{ chart: Chart; draw: boolean }>()

const max = computed(() => Math.max(...props.chart.points.map((point) => point.value)))
const ticks = computed(() => axis(max.value))
const top = computed(() => ticks.value.at(-1)!)
const compact = computed(
  () => new Intl.NumberFormat('en-US', top.value >= 10_000 ? { notation: 'compact' } : {}),
)
const heading = computed(() =>
  [props.chart.title, props.chart.unit].filter(Boolean).join(', '),
)

// Days without a row leave a gap as wide as they are.
const xs = computed(() => {
  const { points, kind } = props.chart
  if (kind === 'columns') return points.map((_, index) => ((index + 0.5) / points.length) * 100)
  const [first, last] = [points[0]!.time ?? 0, points.at(-1)!.time ?? 1]
  return points.map((point) => (((point.time ?? 0) - first) / (last - first || 1)) * 100)
})
const y = (value: number) => 100 - (value / top.value) * 100
const line = computed(() =>
  props.chart.points.map((point, index) => `${xs.value[index]},${y(point.value)}`).join(' '),
)

const at = ref<number | null>(null)
const near = computed(() => (at.value === null ? null : props.chart.points[at.value]!))
function point(event: PointerEvent) {
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const x = ((event.clientX - box.left) / box.width) * 100
  at.value = xs.value.reduce((best, one, i) => (Math.abs(one - x) < Math.abs(xs.value[best]! - x) ? i : best), 0)
}
function step(by: number) {
  const last = props.chart.points.length - 1
  at.value = Math.min(last, Math.max(0, (at.value ?? (by > 0 ? -1 : last + 1)) + by))
}

/** As many names as fit under the axis. */
const every = (space: number) => Math.ceil(props.chart.points.length / space)
</script>

<template>
  <figure class="chart relative rounded-[1.625rem] bg-card p-5 sm:p-7" :class="draw && 'draw'">
    <figcaption>
      <p v-if="chart.total" class="mb-5">
        <span class="text-5xl leading-none font-bold tracking-[-0.045em] text-mark sm:text-6xl">{{ chart.total.value }}</span>
        <span class="mt-2 block text-muted-foreground">
          {{ chart.total.label }}, {{ chart.total.detail }}
        </span>
      </p>
      <span class="flex flex-wrap justify-between gap-x-4">
        <span class="font-semibold">{{ heading }}</span>
        <span class="text-sm text-muted-foreground">{{ chart.period }}</span>
      </span>
    </figcaption>

    <!-- Bars: a name and its figure on every row, so there is nothing to look up. -->
    <ul v-if="chart.kind === 'bars'" class="mt-4 space-y-2.5">
      <li
        v-for="(item, index) in chart.points"
        :key="index"
        class="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 text-sm sm:grid-cols-[minmax(0,11rem)_minmax(0,1fr)_auto]"
      >
        <span class="line-clamp-2 [overflow-wrap:anywhere]" :title="item.label">{{ item.label }}</span>
        <span class="order-last col-span-2 h-3 sm:order-none sm:col-span-1 sm:h-4" aria-hidden="true">
          <span
            class="bar block h-full rounded-r bg-chart"
            :class="item.value ? 'min-w-0.5' : ''"
            :style="{ width: `${(item.value / max) * 100}%` }"
          />
        </span>
        <span class="text-right font-medium tabular-nums sm:min-w-16">{{ item.text }}</span>
      </li>
    </ul>

    <template v-else>
      <div class="mt-3 h-6 text-sm" aria-live="polite">
        <template v-if="near">
          <strong class="font-semibold">{{ near.text }}</strong>
          <span class="ml-2 text-muted-foreground">{{ near.label }}</span>
        </template>
      </div>
      <div
        class="mt-2 flex h-52 rounded outline-offset-8"
        tabindex="0"
        role="group"
        :aria-label="`${heading}, chart. Use the arrow keys to read the values.`"
        @keydown.left.prevent="step(-1)"
        @keydown.right.prevent="step(1)"
        @blur="at = null"
      >
        <div class="relative mr-3 w-10 shrink-0 text-xs text-muted-foreground tabular-nums" aria-hidden="true">
          <span
            v-for="tick in ticks"
            :key="tick"
            class="absolute right-0 -translate-y-1/2"
            :style="{ top: `${y(tick)}%` }"
            >{{ compact.format(tick) }}</span
          >
        </div>
        <div class="relative min-w-0 flex-1" @pointermove="point" @pointerdown="point" @pointerleave="at = null">
          <span
            v-for="tick in ticks"
            :key="tick"
            class="absolute inset-x-0 border-t"
            :style="{ top: `${y(tick)}%` }"
          />
          <template v-if="chart.kind === 'columns'">
            <span
              v-for="(item, index) in chart.points"
              :key="index"
              class="column absolute bottom-0 max-w-6 -translate-x-1/2 rounded-t bg-chart"
              :class="at !== null && at !== index && 'opacity-45'"
              :style="{
                left: `${xs[index]}%`,
                width: `calc(${100 / chart.points.length}% - 2px)`,
                height: `${(item.value / top) * 100}%`,
              }"
            />
          </template>
          <template v-else>
            <svg
              class="trace absolute inset-0 size-full overflow-visible"
              viewBox="0 0 100 100"
              preserveAspectRatio="none"
              aria-hidden="true"
            >
              <polygon class="fill-chart opacity-10" :points="`0,100 ${line} 100,100`" />
              <polyline
                class="fill-none stroke-chart"
                stroke-width="2"
                stroke-linejoin="round"
                stroke-linecap="round"
                vector-effect="non-scaling-stroke"
                :points="line"
              />
            </svg>
            <template v-if="near">
              <span
                class="absolute inset-y-0 border-l border-muted-foreground"
                :style="{ left: `${xs[at!]}%` }"
              />
              <span
                class="absolute size-2.5 -translate-1/2 rounded-full bg-chart ring-2 ring-card"
                :style="{ left: `${xs[at!]}%`, top: `${y(near.value)}%` }"
              />
            </template>
          </template>
        </div>
      </div>
      <div class="relative mt-2 ml-13 h-4 text-xs text-muted-foreground" aria-hidden="true">
        <template v-for="(item, index) in chart.points" :key="index">
          <span
            v-if="index % every(8) === 0"
            class="absolute whitespace-nowrap"
            :class="[
              index % (every(8) * 2) === 0 ? '' : 'max-sm:hidden',
              chart.kind === 'line' && index === 0 ? '' : xs[index]! > 94 && chart.kind === 'line' ? '-translate-x-full' : '-translate-x-1/2',
            ]"
            :style="{ left: `${xs[index]}%` }"
            >{{ item.label }}</span
          >
        </template>
      </div>
      <table class="sr-only">
        <caption>{{ heading }}</caption>
        <tr v-for="(item, index) in chart.points" :key="index">
          <th scope="row">{{ item.label }}</th>
          <td>{{ item.text }}</td>
        </tr>
      </table>
    </template>
    <p v-if="chart.more" class="mt-4 text-sm text-muted-foreground">
      The first {{ chart.points.length }} of {{ chart.points.length + chart.more }}. Open the step
      above the answer for the rest.
    </p>
  </figure>
</template>
