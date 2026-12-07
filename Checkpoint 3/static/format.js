/**
 * Pure-DOM Markdown and LaTeX math formatter for YouTutor messages and practice panels.
 * Uses only createElement and textContent (no innerHTML) to stay XSS-safe under strict CSP.
 */
"use strict";

const LATEX_SYMBOLS = {
  alpha: "α", beta: "β", gamma: "γ", delta: "δ", epsilon: "ε", varepsilon: "ε",
  zeta: "ζ", eta: "η", theta: "θ", vartheta: "ϑ", iota: "ι", kappa: "κ",
  lambda: "λ", mu: "μ", nu: "ν", xi: "ξ", pi: "π", varpi: "ϖ", rho: "ρ",
  sigma: "σ", varsigma: "ς", tau: "τ", upsilon: "υ", phi: "φ", varphi: "φ",
  chi: "χ", psi: "ψ", omega: "ω", Gamma: "Γ", Delta: "Δ", Theta: "Θ",
  Lambda: "Λ", Xi: "Ξ", Pi: "Π", Sigma: "Σ", Upsilon: "Υ", Phi: "Φ",
  Psi: "Ψ", Omega: "Ω",
  to: "→", rightarrow: "→", leftarrow: "←", Rightarrow: "⇒", Leftarrow: "⇐",
  leftrightarrow: "↔", Leftrightarrow: "⇔", iff: "⇔", mapsto: "↦",
  le: "≤", leq: "≤", ge: "≥", geq: "≥", ne: "≠", neq: "≠", approx: "≈",
  equiv: "≡", sim: "∼", simeq: "≃", cong: "≅", propto: "∝",
  times: "×", cdot: "·", div: "÷", pm: "±", mp: "∓", ast: "∗", star: "⋆",
  circ: "∘", bullet: "•", oplus: "⊕", otimes: "⊗",
  sum: "∑", prod: "∏", int: "∫", iint: "∬", oint: "∮",
  partial: "∂", nabla: "∇", infty: "∞",
  in: "∈", notin: "∉", ni: "∋", subset: "⊂", subseteq: "⊆",
  supset: "⊃", supseteq: "⊇", cup: "∪", cap: "∩", setminus: "∖",
  emptyset: "∅", varnothing: "∅",
  forall: "∀", exists: "∃", nexists: "∄", neg: "¬", lnot: "¬",
  land: "∧", wedge: "∧", lor: "∨", vee: "∨", top: "⊤", bot: "⊥",
  vdash: "⊢", models: "⊨", therefore: "∴", because: "∵",
  bowtie: "⋈", Join: "⋈", lfloor: "⌊", rfloor: "⌋", lceil: "⌈", rceil: "⌉",
  langle: "⟨", rangle: "⟩", mid: "|", ldots: "…", cdots: "⋯", vdots: "⋮", ddots: "⋱",
  prime: "′", deg: "°", angle: "∠", triangle: "△",
};

const LATEX_SPACED_SYMBOLS = new Set([
  "to", "rightarrow", "leftarrow", "Rightarrow", "Leftarrow", "leftrightarrow",
  "Leftrightarrow", "iff", "mapsto", "le", "leq", "ge", "geq", "ne", "neq",
  "approx", "equiv", "sim", "simeq", "cong", "propto", "times", "cdot", "div",
  "pm", "mp", "oplus", "otimes", "in", "notin", "subset", "subseteq", "supset",
  "supseteq", "cup", "cap", "bowtie", "Join", "land", "wedge", "lor", "vee",
]);

const LATEX_FUNCTIONS = new Set([
  "lim", "log", "ln", "lg", "exp", "sin", "cos", "tan", "sec", "csc", "cot",
  "arcsin", "arccos", "arctan", "sinh", "cosh", "tanh", "min", "max", "sup",
  "inf", "det", "gcd", "lcm", "dim", "ker", "deg", "arg", "Pr", "mod",
]);

const LATEX_TEXT_CMDS = new Set([
  "text", "textrm", "textup", "mathrm", "mathbf", "textbf", "textit", "mathsf", "mathtt", "operatorname",
]);

/** Create a DOM element with optional CSS class and text content. */
function makeEl(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

/** Read a braced `{...}` group, single LaTeX command, or single token from `tex`. */
function readBalancedGroup(tex, index) {
  while (index < tex.length && /\s/.test(tex[index])) index += 1;
  if (index >= tex.length) return ["", index];
  if (tex[index] === "{") {
    let depth = 1;
    let i = index + 1;
    while (i < tex.length && depth > 0) {
      if (tex[i] === "\\") {
        i += 2;
        continue;
      }
      if (tex[i] === "{") depth += 1;
      else if (tex[i] === "}") depth -= 1;
      i += 1;
    }
    return [tex.slice(index + 1, depth === 0 ? i - 1 : i), i];
  }
  if (tex[index] === "\\") {
    const match = tex.slice(index).match(/^\\([A-Za-z]+|.)/);
    if (match) return [match[0], index + match[0].length];
  }
  return [tex[index], index + 1];
}

/** Parse and render a superscript or subscript expression into `container`. */
function appendScript(container, tag, className, tex, index) {
  const [arg, nextIndex] = readBalancedGroup(tex, index);
  const el = makeEl(tag, className);
  renderMathFragment(arg, el, false);
  container.append(el);
  return nextIndex;
}

/** Recursively parse a LaTeX math fragment into styled DOM nodes inside `parent`. */
function renderMathFragment(tex, parent, plainTextMode) {
  let i = 0;
  let lastAtom = null;

  while (i < tex.length) {
    const ch = tex[i];

    if (/\s/.test(ch)) {
      if (plainTextMode) parent.append(document.createTextNode(" "));
      while (i < tex.length && /\s/.test(tex[i])) i += 1;
      continue;
    }

    if (ch === "{") {
      const [group, next] = readBalancedGroup(tex, i);
      const span = makeEl("span");
      renderMathFragment(group, span, plainTextMode);
      parent.append(span);
      lastAtom = span;
      i = next;
      continue;
    }

    if (ch === "^" || ch === "_") {
      const isSup = ch === "^";
      const next = appendScript(
        parent,
        isSup ? "sup" : "sub",
        isSup ? "math-sup" : "math-sub",
        tex,
        i + 1
      );
      lastAtom = parent.lastChild;
      i = next;
      continue;
    }

    if (ch === "\\") {
      if (tex.slice(i, i + 2) === "\\\\") {
        parent.append(document.createElement("br"));
        lastAtom = null;
        i += 2;
        continue;
      }
      const esc = tex.slice(i).match(/^\\([{},%_$&#|\\!;:\s])/);
      if (esc) {
        const sym = esc[1];
        const out = (",;:!".includes(sym) || /\s/.test(sym)) ? " " : sym;
        const textNode = document.createTextNode(out);
        parent.append(textNode);
        lastAtom = textNode;
        i += esc[0].length;
        continue;
      }
      const cmdMatch = tex.slice(i).match(/^\\([A-Za-z]+)/);
      if (cmdMatch) {
        const cmd = cmdMatch[1];
        i += cmdMatch[0].length;

        if (cmd === "left" || cmd === "right") continue;
        if (cmd === "quad" || cmd === "qquad") {
          parent.append(makeEl("span", "math-space"));
          lastAtom = null;
          continue;
        }
        if (cmd === "frac" || cmd === "dfrac" || cmd === "tfrac") {
          const [num, i1] = readBalancedGroup(tex, i);
          const [den, i2] = readBalancedGroup(tex, i1);
          const frac = makeEl("span", "math-frac");
          const numEl = makeEl("span", "math-num");
          const denEl = makeEl("span", "math-den");
          renderMathFragment(num, numEl, false);
          renderMathFragment(den, denEl, false);
          frac.append(numEl, denEl);
          parent.append(frac);
          lastAtom = frac;
          i = i2;
          continue;
        }
        if (cmd === "sqrt") {
          let indexArg = "";
          let cur = i;
          while (cur < tex.length && /\s/.test(tex[cur])) cur += 1;
          if (tex[cur] === "[") {
            const closeBracket = tex.indexOf("]", cur + 1);
            if (closeBracket !== -1) {
              indexArg = tex.slice(cur + 1, closeBracket);
              cur = closeBracket + 1;
            }
          }
          const [body, next] = readBalancedGroup(tex, cur);
          const wrap = makeEl("span", "math-sqrt");
          if (indexArg) {
            const sup = makeEl("sup", "math-root-index");
            renderMathFragment(indexArg, sup, false);
            wrap.append(sup);
          }
          wrap.append(makeEl("span", "math-rad", "√"));
          const radicand = makeEl("span", "math-radicand");
          renderMathFragment(body, radicand, false);
          wrap.append(radicand);
          parent.append(wrap);
          lastAtom = wrap;
          i = next;
          continue;
        }
        if (LATEX_TEXT_CMDS.has(cmd)) {
          const [body, next] = readBalancedGroup(tex, i);
          const span = makeEl("span", cmd === "mathbf" || cmd === "textbf" ? "math-bold" : "math-text");
          renderMathFragment(body, span, true);
          parent.append(span);
          lastAtom = span;
          i = next;
          continue;
        }
        if (cmd === "pmod") {
          const [body, next] = readBalancedGroup(tex, i);
          const span = makeEl("span", "math-fn", " (mod ");
          renderMathFragment(body, span, false);
          span.append(document.createTextNode(")"));
          parent.append(span);
          i = next;
          continue;
        }
        if (LATEX_FUNCTIONS.has(cmd)) {
          const fn = makeEl("span", "math-fn", cmd);
          parent.append(fn);
          lastAtom = fn;
          continue;
        }
        if (LATEX_SYMBOLS[cmd]) {
          const text = LATEX_SPACED_SYMBOLS.has(cmd) ? ` ${LATEX_SYMBOLS[cmd]} ` : LATEX_SYMBOLS[cmd];
          const sym = makeEl("span", "math-sym", text);
          parent.append(sym);
          lastAtom = LATEX_SPACED_SYMBOLS.has(cmd) ? null : sym;
          continue;
        }
        const fallback = makeEl("span", "math-fn", cmd);
        parent.append(fallback);
        lastAtom = fallback;
        continue;
      }
      parent.append(document.createTextNode(ch));
      i += 1;
      continue;
    }

    if (!plainTextMode && /[A-Za-z]/.test(ch)) {
      const v = makeEl("var", "math-var", ch);
      parent.append(v);
      lastAtom = v;
      i += 1;
      continue;
    }

    if (!plainTextMode && "+-=<>".includes(ch)) {
      const op = ch === "-" && (lastAtom === null) ? "−" : ` ${ch === "-" ? "−" : ch} `;
      parent.append(makeEl("span", "math-op", op));
      lastAtom = null;
      i += 1;
      continue;
    }

    const txt = document.createTextNode(ch);
    parent.append(txt);
    lastAtom = ch === "(" || ch === "[" ? null : txt;
    i += 1;
  }
}

/** Wrap a LaTeX expression in an inline or display math span. */
function renderMathNode(tex, displayMode) {
  const el = makeEl("span", displayMode ? "math math-display" : "math");
  renderMathFragment(tex.trim(), el, false);
  return el;
}

/** Locate the closing `$` delimiter for inline LaTeX math, or -1 if unmatched. */
function findClosingInlineMath(text, start) {
  for (let i = start; i < text.length; i += 1) {
    if (text[i] === "\\") {
      i += 1;
      continue;
    }
    if (text[i] === "$" && text[i + 1] !== "$") {
      if (i > start && !/\s/.test(text[i - 1])) return i;
    }
  }
  return -1;
}

/** Render inline code, math (`$...$`, `\\(...\\)`), bold, and italic spans into `parent`. */
function appendInline(parent, text) {
  let i = 0;
  let buffer = "";

  const flush = () => {
    if (buffer) {
      parent.append(document.createTextNode(buffer));
      buffer = "";
    }
  };

  while (i < text.length) {
    // Inline code
    if (text[i] === "`") {
      const end = text.indexOf("`", i + 1);
      if (end !== -1) {
        flush();
        parent.append(makeEl("code", "inline-code", text.slice(i + 1, end)));
        i = end + 1;
        continue;
      }
    }

    // \( ... \) inline math
    if (text.startsWith("\\(", i)) {
      const end = text.indexOf("\\)", i + 2);
      if (end !== -1) {
        flush();
        parent.append(renderMathNode(text.slice(i + 2, end), false));
        i = end + 2;
        continue;
      }
    }

    // \[ ... \] inline display math
    if (text.startsWith("\\[", i)) {
      const end = text.indexOf("\\]", i + 2);
      if (end !== -1) {
        flush();
        const wrap = makeEl("div", "math-block");
        wrap.append(renderMathNode(text.slice(i + 2, end), true));
        parent.append(wrap);
        i = end + 2;
        continue;
      }
    }

    // $$ ... $$ inline display math
    if (text.startsWith("$$", i)) {
      const end = text.indexOf("$$", i + 2);
      if (end !== -1) {
        flush();
        const wrap = makeEl("div", "math-block");
        wrap.append(renderMathNode(text.slice(i + 2, end), true));
        parent.append(wrap);
        i = end + 2;
        continue;
      }
    }

    // $ ... $ inline math
    if (text[i] === "$" && (i === 0 || text[i - 1] !== "\\") && i + 1 < text.length && !/\s/.test(text[i + 1])) {
      const end = findClosingInlineMath(text, i + 1);
      if (end !== -1) {
        flush();
        parent.append(renderMathNode(text.slice(i + 1, end), false));
        i = end + 1;
        continue;
      }
    }

    // Bold **...**
    if (text.startsWith("**", i)) {
      const end = text.indexOf("**", i + 2);
      if (end > i + 2 && !/\s/.test(text[i + 2]) && !/\s/.test(text[end - 1])) {
        flush();
        const strong = document.createElement("strong");
        appendInline(strong, text.slice(i + 2, end));
        parent.append(strong);
        i = end + 2;
        continue;
      }
    }

    // Italic *...*
    if (text[i] === "*" && text[i + 1] !== "*" && i + 1 < text.length && !/\s/.test(text[i + 1])) {
      const end = text.indexOf("*", i + 1);
      if (end > i + 1 && !/\s/.test(text[end - 1])) {
        flush();
        const em = document.createElement("em");
        appendInline(em, text.slice(i + 1, end));
        parent.append(em);
        i = end + 1;
        continue;
      }
    }

    buffer += text[i];
    i += 1;
  }

  flush();
}

/** Render block-level Markdown (code blocks, display math, lists, headings, paragraphs). */
function renderFormattedText(container, text) {
  container.replaceChildren();
  const lines = String(text ?? "").replace(/\r\n?/g, "\n").split("\n");
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Fenced code block ```
    if (trimmed.startsWith("```")) {
      const codeLines = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      const pre = makeEl("pre", "code-block");
      pre.append(makeEl("code", undefined, codeLines.join("\n")));
      container.append(pre);
      continue;
    }

    // Display math block $$...$$ or \[...\]
    if (trimmed.startsWith("$$") || trimmed.startsWith("\\[")) {
      const isBracket = trimmed.startsWith("\\[");
      const open = isBracket ? "\\[" : "$$";
      const close = isBracket ? "\\]" : "$$";
      const rest = trimmed.slice(open.length);
      if (rest.includes(close)) {
        const end = rest.indexOf(close);
        const box = makeEl("div", "math-block");
        box.append(renderMathNode(rest.slice(0, end), true));
        container.append(box);
        const trailing = rest.slice(end + close.length).trim();
        if (trailing) {
          const p = makeEl("p", "md-p");
          appendInline(p, trailing);
          container.append(p);
        }
        i += 1;
        continue;
      }
      const mathLines = [rest];
      i += 1;
      while (i < lines.length && !lines[i].includes(close)) {
        mathLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) {
        const end = lines[i].indexOf(close);
        mathLines.push(lines[i].slice(0, end));
        i += 1;
      }
      const box = makeEl("div", "math-block");
      box.append(renderMathNode(mathLines.join("\n"), true));
      container.append(box);
      continue;
    }

    // Markdown heading
    const headingMatch = trimmed.match(/^(#{1,3})\s+(.+)$/);
    if (headingMatch) {
      const h = makeEl("h3", "md-heading");
      appendInline(h, headingMatch[2]);
      container.append(h);
      i += 1;
      continue;
    }

    // Bullet list
    if (/^[-*•]\s+/.test(trimmed)) {
      const ul = makeEl("ul", "md-list");
      while (i < lines.length && /^[-*•]\s+/.test(lines[i].trim())) {
        const li = document.createElement("li");
        appendInline(li, lines[i].trim().replace(/^[-*•]\s+/, ""));
        ul.append(li);
        i += 1;
      }
      container.append(ul);
      continue;
    }

    // Numbered list
    if (/^\d+[.)]\s+/.test(trimmed)) {
      const ol = makeEl("ol", "md-list");
      while (i < lines.length && /^\d+[.)]\s+/.test(lines[i].trim())) {
        const li = document.createElement("li");
        appendInline(li, lines[i].trim().replace(/^\d+[.)]\s+/, ""));
        ol.append(li);
        i += 1;
      }
      container.append(ol);
      continue;
    }

    // Paragraph
    const paraLines = [];
    while (i < lines.length) {
      const t = lines[i].trim();
      if (!t || t.startsWith("```") || t.startsWith("$$") || t.startsWith("\\[") ||
          /^#{1,3}\s+/.test(t) || /^[-*•]\s+/.test(t) || /^\d+[.)]\s+/.test(t)) {
        break;
      }
      paraLines.push(lines[i]);
      i += 1;
    }
    const p = makeEl("p", "md-p");
    paraLines.forEach((pl, idx) => {
      if (idx > 0) p.append(document.createElement("br"));
      appendInline(p, pl);
    });
    container.append(p);
  }
}
