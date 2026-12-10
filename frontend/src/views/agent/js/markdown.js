// 轻量、零依赖、防 XSS 的 Markdown 渲染器，专用于助手气泡内容排版。
// 所有原始文本先做 HTML 转义，再按行解析块级元素（标题、列表、表格、引用、代码块）与行内样式。

function escapeHtml(text) {
  return String(text || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

function safeHref(rawUrl) {
  const url = String(rawUrl || '').trim()
  if (/^https?:\/\/[^\s<>"']+$/i.test(url) || /^\/[^\s<>"']*$/.test(url)) {
    return url
  }
  return ''
}

function renderInline(rawText) {
  const escaped = escapeHtml(rawText)
  const slots = []
  const stash = (html) => {
    const token = `\u0000S${slots.length}\u0000`
    slots.push(html)
    return token
  }

  // 先把行内代码与链接替换成占位符，避免里面的 * / _ 被误解析成加粗或斜体
  let out = escaped.replace(/`([^`\n]+)`/g, (_, code) => {
    return stash(`<code class="md-inline">${code}</code>`)
  })

  out = out.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (full, label, rawUrl) => {
    const href = safeHref(rawUrl.replace(/&amp;/g, '&'))
    if (!href) return label
    return stash(
      `<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${label}</a>`
    )
  })

  // 粗斜体、加粗、斜体、删除线
  out = out.replace(/\*\*\*([^\n*]+?)\*\*\*/g, '<strong><em>$1</em></strong>')
  out = out.replace(/\*\*([^\n]+?)\*\*/g, '<strong>$1</strong>')
  out = out.replace(/(^|[\s(（\[【])\*([^\s*\n][^*\n]*?)\*(?=[\s).,，。；：！？)）\]】]|$)/g, '$1<em>$2</em>')
  out = out.replace(/~~([^\n]+?)~~/g, '<del>$1</del>')

  return out.replace(/\u0000S(\d+)\u0000/g, (_, idx) => slots[Number(idx)] || '')
}

function splitTableRow(line) {
  const trimmed = line.trim().replace(/^\|/, '').replace(/\|$/, '')
  return trimmed.split('|').map((cell) => cell.trim())
}

function parseTableAlignments(line) {
  if (!/^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/.test(line)) {
    return null
  }
  return splitTableRow(line).map((cell) => {
    if (cell.startsWith(':') && cell.endsWith(':')) return 'center'
    if (cell.endsWith(':')) return 'right'
    return 'left'
  })
}

function matchListItem(line) {
  const unordered = line.match(/^(\s*)[-*+]\s+(.*)$/)
  if (unordered) {
    return { indent: unordered[1].length, type: 'ul', text: unordered[2] }
  }
  const ordered = line.match(/^(\s*)\d+[.)]\s+(.*)$/)
  if (ordered) {
    return { indent: ordered[1].length, type: 'ol', text: ordered[2] }
  }
  return null
}

function renderListBlock(lines, startIndex) {
  const first = matchListItem(lines[startIndex])
  if (!first) return { html: '', nextIndex: startIndex }

  const listType = first.type
  const baseIndent = first.indent
  const items = []
  let i = startIndex

  while (i < lines.length) {
    const item = matchListItem(lines[i])
    if (!item || item.indent < baseIndent || (item.indent === baseIndent && item.type !== listType)) {
      break
    }

    if (item.indent > baseIndent) {
      // 嵌套子列表挂到上一条 li 末尾
      const sub = renderListBlock(lines, i)
      if (items.length) {
        items[items.length - 1] += sub.html
      } else {
        items.push(sub.html)
      }
      i = sub.nextIndex
      continue
    }

    let content = renderInline(item.text)
    i += 1
    // 紧跟在列表项后的缩进续行并入当前 li
    while (i < lines.length) {
      const nextLine = lines[i]
      if (!nextLine.trim() || matchListItem(nextLine) || /^\s*(```|#{1,6}\s|>|[-*_]{3,}\s*$)/.test(nextLine)) {
        break
      }
      if (/^\s{2,}/.test(nextLine)) {
        content += `<br />${renderInline(nextLine.trim())}`
        i += 1
      } else {
        break
      }
    }
    items.push(content)
  }

  const body = items.map((item) => `<li>${item}</li>`).join('')
  return { html: `<${listType} class="md-list">${body}</${listType}>`, nextIndex: i }
}

export function renderMarkdown(source) {
  const raw = String(source || '').replace(/\r\n?/g, '\n')
  if (!raw.trim()) return ''

  const lines = raw.split('\n')
  const blocks = []
  let i = 0

  while (i < lines.length) {
    const line = lines[i]

    if (!line.trim()) {
      i += 1
      continue
    }

    // 围栏代码块（流式未闭合时同样按代码块渲染）
    const fence = line.match(/^\s*```([a-zA-Z0-9_+-]*)\s*$/)
    if (fence) {
      const lang = fence[1] || ''
      const codeLines = []
      i += 1
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
        codeLines.push(lines[i])
        i += 1
      }
      if (i < lines.length) i += 1
      const header = lang ? `<div class="md-code-head">${escapeHtml(lang)}</div>` : ''
      blocks.push(
        `<div class="md-code">${header}<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre></div>`
      )
      continue
    }

    // 标题 # ~ ######（统一收敛为气泡内舒适字号层级）
    const heading = line.match(/^\s*(#{1,6})\s+(.+?)\s*#*\s*$/)
    if (heading) {
      const level = Math.min(4, Math.max(2, heading[1].length))
      blocks.push(`<h${level} class="md-h${level}">${renderInline(heading[2])}</h${level}>`)
      i += 1
      continue
    }

    // 分隔线
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
      blocks.push('<hr class="md-hr" />')
      i += 1
      continue
    }

    // 引用块
    if (/^\s*>\s?/.test(line)) {
      const quoteLines = []
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        quoteLines.push(lines[i].replace(/^\s*>\s?/, ''))
        i += 1
      }
      blocks.push(
        `<blockquote class="md-quote">${quoteLines.map(renderInline).join('<br />')}</blockquote>`
      )
      continue
    }

    // 表格（表头行 + 对齐分隔行 + 数据行）
    if (i + 1 < lines.length && line.includes('|')) {
      const aligns = parseTableAlignments(lines[i + 1])
      if (aligns) {
        const headers = splitTableRow(line)
        i += 2
        const rows = []
        while (i < lines.length && lines[i].trim() && lines[i].includes('|')) {
          rows.push(splitTableRow(lines[i]))
          i += 1
        }
        const ths = headers
          .map((cell, idx) => {
            const align = aligns[idx] || 'left'
            return `<th style="text-align:${align}">${renderInline(cell)}</th>`
          })
          .join('')
        const trs = rows
          .map((row) => {
            const tds = headers
              .map((_, idx) => {
                const align = aligns[idx] || 'left'
                return `<td style="text-align:${align}">${renderInline(row[idx] || '')}</td>`
              })
              .join('')
            return `<tr>${tds}</tr>`
          })
          .join('')
        blocks.push(
          `<div class="md-table-wrap"><table class="md-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table></div>`
        )
        continue
      }
    }

    // 有序 / 无序列表（支持嵌套）
    if (matchListItem(line)) {
      const res = renderListBlock(lines, i)
      blocks.push(res.html)
      i = res.nextIndex
      continue
    }

    // 普通段落：连续普通行合并，遇到空行或块级语法结束
    const para = []
    while (i < lines.length) {
      const cur = lines[i]
      if (!cur.trim()) break
      if (
        /^\s*```/.test(cur) ||
        /^\s*#{1,6}\s+/.test(cur) ||
        /^\s*>\s?/.test(cur) ||
        /^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(cur) ||
        matchListItem(cur) ||
        (i + 1 < lines.length && cur.includes('|') && parseTableAlignments(lines[i + 1]))
      ) {
        break
      }
      para.push(renderInline(cur))
      i += 1
    }
    if (para.length) {
      blocks.push(`<p class="md-p">${para.join('<br />')}</p>`)
    }
  }

  return blocks.join('')
}
