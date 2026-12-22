import MarkdownIt from 'markdown-it'

// Text inside the data can steer the model. No raw HTML, and no images: loading one from
// another server would send whatever the model put in its address.
const md = new MarkdownIt({ html: false, linkify: false, breaks: true }).disable('image')

md.renderer.rules.link_open = (tokens, index, options, _env, self) => {
  tokens[index]!.attrSet('target', '_blank')
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  return self.renderToken(tokens, index, options)
}

export const renderMarkdown = (text: string): string => md.render(text)
