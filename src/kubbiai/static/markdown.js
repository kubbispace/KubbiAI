"use strict";
// Markdown from the model is untrusted: build DOM nodes from marked's tokens with
// textContent only. Raw HTML in the text is shown literally, never parsed.
(() => {
  const SAFE_LINK = /^(https?:|mailto:)/i;
  function make(tag, children, fill) {
    const node = document.createElement(tag);
    fill(children, node);
    return node;
  }
  function inline(tokens, parent) {
    for (const t of tokens || []) {
      switch (t.type) {
        case "strong":
          parent.append(make("strong", t.tokens, inline));
          break;
        case "em":
          parent.append(make("em", t.tokens, inline));
          break;
        case "del":
          parent.append(make("del", t.tokens, inline));
          break;
        case "codespan": {
          const code = document.createElement("code");
          code.textContent = t.text;
          parent.append(code);
          break;
        }
        case "br":
          parent.append(document.createElement("br"));
          break;
        case "link": {
          if (!SAFE_LINK.test(t.href)) {
            inline(t.tokens, parent);
            break;
          }
          const a = make("a", t.tokens, inline);
          a.href = t.href;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          parent.append(a);
          break;
        }
        case "image":
          // No remote images: the CSP blocks them and they would leak the viewer's address.
          parent.append(t.text || "");
          break;
        default:
          if (t.tokens) inline(t.tokens, parent);
          else parent.append(t.text ?? t.raw ?? "");
      }
    }
  }
  function cell(c, tag) {
    const node = make(tag, c.tokens, inline);
    if (c.align) node.style.textAlign = c.align;
    return node;
  }
  function row(cells, tag) {
    const tr = document.createElement("tr");
    for (const c of cells) tr.append(cell(c, tag));
    return tr;
  }
  function list(t) {
    const node = document.createElement(t.ordered ? "ol" : "ul");
    if (t.ordered && t.start !== "" && t.start !== 1) node.start = t.start;
    for (const item of t.items) {
      const li = document.createElement("li");
      for (const child of item.tokens) {
        if (child.type === "checkbox") li.append(child.checked ? "☑ " : "☐ ");
        else if (child.type === "text") inline(child.tokens, li);
        else block([child], li);
      }
      node.append(li);
    }
    return node;
  }
  function table(t) {
    const node = document.createElement("table");
    const head = document.createElement("thead");
    const body = document.createElement("tbody");
    head.append(row(t.header, "th"));
    for (const r of t.rows) body.append(row(r, "td"));
    node.append(head, body);
    const wrap = document.createElement("div");
    wrap.className = "table";
    wrap.append(node);
    return wrap;
  }
  function block(tokens, parent) {
    for (const t of tokens) {
      switch (t.type) {
        case "heading":
          parent.append(make("h" + Math.min(Math.max(t.depth, 1), 6), t.tokens, inline));
          break;
        case "paragraph":
          parent.append(make("p", t.tokens, inline));
          break;
        case "text":
          parent.append(make("p", t.tokens, inline));
          break;
        case "blockquote":
          parent.append(make("blockquote", t.tokens, block));
          break;
        case "list":
          parent.append(list(t));
          break;
        case "table":
          parent.append(table(t));
          break;
        case "code": {
          const pre = document.createElement("pre");
          const code = document.createElement("code");
          code.textContent = t.text;
          pre.append(code);
          parent.append(pre);
          break;
        }
        case "hr":
          parent.append(document.createElement("hr"));
          break;
        case "space":
        case "def":
          break;
        default: {
          // html and anything unknown: visible text, never markup.
          const p = document.createElement("p");
          p.textContent = t.text ?? t.raw ?? "";
          parent.append(p);
        }
      }
    }
  }
  globalThis.renderMarkdown = (text) => {
    const root = document.createElement("div");
    root.className = "md";
    block(marked.lexer(text, { gfm: true, breaks: true }), root);
    return root;
  };
})();
