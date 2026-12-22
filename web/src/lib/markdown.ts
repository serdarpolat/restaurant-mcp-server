import MarkdownIt from 'markdown-it'
import { toNumber } from './results'

// Text inside the data can steer the model. No raw HTML, and no images: loading one from
// another server would send whatever the model put in its address.
const md = new MarkdownIt({ html: false, linkify: false, breaks: true }).disable('image')

md.renderer.rules.link_open = (tokens, index, options, _env, self) => {
  tokens[index]!.attrSet('target', '_blank')
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  return self.renderToken(tokens, index, options)
}

// Columns of figures line up on the right, with their heading.
const isFigure = (text: string) =>
  toNumber(text.replace(/\*\*|[%₺$€]|\bTRY\b/g, '').trim()) !== null
md.core.ruler.push('figures', ({ tokens }) => {
  let cells: { open: (typeof tokens)[number]; column: number; text: string }[] = []
  let column = 0
  tokens.forEach((token, index) => {
    if (token.type === 'table_open') cells = []
    else if (token.type === 'tr_open') column = 0
    else if (token.type === 'th_open' || token.type === 'td_open')
      cells.push({ open: token, column: column++, text: tokens[index + 1]!.content })
    else if (token.type === 'table_close')
      for (const cell of cells) {
        const filled = cells.filter(
          (c) => c.column === cell.column && c.open.type === 'td_open' && !/^[-–—]?$/.test(c.text),
        )
        if (filled.length && filled.every((c) => isFigure(c.text)))
          cell.open.attrJoin('class', 'figure')
      }
  })
})

export const renderMarkdown = (text: string): string => md.render(text)
