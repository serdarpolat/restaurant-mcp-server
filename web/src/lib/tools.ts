import { humanize } from './results'

/** What each MCP tool does, in the user's words: [while it runs, when it is done]. */
const LABELS: Record<string, [string, string]> = {
  analyze: ['Analyzing the data', 'Analyzed the data'],
  query_data: ['Querying the data', 'Queried the data'],
  describe_data: ['Checking what is recorded', 'Checked what is recorded'],
  create_order: ['Opening the order', 'Order'],
  add_items_to_order: ['Adding to the order', 'Order'],
  cancel_order: ['Cancelling the order', 'Cancellation'],
  void_order_item: ['Voiding the item', 'Void'],
  pay_order: ['Taking the payment', 'Payment'],
  record_stock_purchase: ['Recording the purchase', 'Stock purchase'],
  set_table_status: ['Changing the table', 'Table status'],
  update_order_progress: ['Updating the order', 'Order progress'],
  search_menu: ['Searching the menu', 'Searched the menu'],
}

export function toolLabel(name: string, running: boolean): string {
  const label = LABELS[name]
  if (label) return label[running ? 0 : 1]
  const subject = humanize(name.replace(/^(get|list)_/, '')).toLowerCase()
  return `${running ? 'Reading' : 'Read'} ${subject}`
}

/** The arguments worth showing next to the label. The user knows their own message. */
export function toolDetail(args: Record<string, unknown>): string {
  const shown: string[] = []
  for (const [key, value] of Object.entries(args)) {
    if (typeof value === 'string' && key !== 'user_message') shown.push(value.replaceAll('_', ' '))
    if (typeof value !== 'number' || value === 0) continue
    // A number says nothing without its name.
    const [, name = key, unit] = /^(.*?)_(id|percent)$/.exec(key) ?? []
    if (unit === 'id' && args[`${name}_name`]) continue
    shown.push(`${name.replaceAll('_', ' ')} ${value}${unit === 'percent' ? '%' : ''}`)
  }
  return shown.join(', ')
}
