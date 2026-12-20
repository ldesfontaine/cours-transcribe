"""Rendu HTML sombre d'une transcription Markdown (échappement complet, aucun lien actif)."""
import html
import re
import secrets

INLINE_CODE = re.compile(r"(`[^`]+`)")
TIMESTAMP = re.compile(r"\*\*\[(\d{2}:\d{2}:\d{2})\]\*\*")
BOLD = re.compile(r"\*\*(.+?)\*\*")
ITALIC = re.compile(r"\*(.+?)\*")
HEADING = re.compile(r"^(#{1,4}) +(.*)$")
UNORDERED = re.compile(r"^[-*] +(.*)$")
ORDERED = re.compile(r"^\d+\. +(.*)$")

# Palette du portfolio : encre prune, mauve, orange signal.
CSS = """
:root{--ink:#18131f;--ink-raised:#201927;--ink-high:#2a2132;--mauve:#69407b;--mauve-light:#b999c7;
--orange:#d96542;--orange-hover:#ed7752;--text:#f5f1f4;--text-soft:#ded6e0;--muted:#aaa1ae;
--line:rgb(185 153 199/.16);--line-strong:rgb(185 153 199/.34);
--display:"Bricolage Grotesque Variable","Bricolage Grotesque",ui-sans-serif,system-ui,sans-serif;
--sans:"DM Sans Variable","DM Sans",ui-sans-serif,system-ui,sans-serif;
--mono:"JetBrains Mono",ui-monospace,monospace;color-scheme:dark}
*{box-sizing:border-box}
html{background:var(--ink);color:var(--text);font:1rem/1.7 var(--sans);-webkit-font-smoothing:antialiased}
body{margin:0;padding:3rem clamp(1.25rem,4vw,2.5rem) 5rem}
main{max-width:68ch;margin:0 auto}
:focus-visible{outline:2px solid var(--orange);outline-offset:3px;border-radius:4px}
::selection{background:var(--orange);color:var(--ink)}
.kicker{margin:0 0 .75rem;color:var(--mauve-light);font:500 .75rem/1 var(--mono);letter-spacing:.12em;text-transform:uppercase}
h1,h2,h3,h4{font-family:var(--display);font-weight:700;letter-spacing:-.03em;line-height:1.1;text-wrap:balance;margin:2.2rem 0 .8rem}
h1{font-size:clamp(2rem,5vw,3rem);margin-top:0}
h2{font-size:1.5rem}h3{font-size:1.2rem}h4{font-size:1rem}
.meta{display:grid;grid-template-columns:max-content 1fr;gap:.35rem 1.5rem;margin:1.5rem 0 2rem;padding:1rem 0;
border-block:1px solid var(--line-strong);font:.8125rem/1.5 var(--mono)}
.meta dt{color:var(--muted)}.meta dd{margin:0;color:var(--text-soft)}
.actions{display:flex;flex-wrap:wrap;gap:.6rem;margin-bottom:2.5rem}
button{cursor:pointer;padding:.55rem .95rem;border-radius:8px;border:1px solid var(--line-strong);
background:transparent;color:var(--text);font:500 .8125rem/1 var(--mono);transition:background 200ms,border-color 200ms}
button:hover{background:var(--ink-high);border-color:var(--mauve-light)}
button.primary{background:var(--orange);border-color:var(--orange);color:var(--ink)}
button.primary:hover{background:var(--orange-hover);border-color:var(--orange-hover)}
p{margin:0 0 1.15rem;color:var(--text-soft)}
time{display:block;margin-bottom:.15rem;color:var(--orange);font:500 .75rem/1.4 var(--mono);letter-spacing:.04em}
strong{color:var(--text)}
ul,ol{margin:0 0 1.15rem;padding-left:1.4rem;color:var(--text-soft)}
code{padding:.1em .4em;border-radius:5px;background:var(--ink-high);color:var(--mauve-light);font:.875em var(--mono)}
pre{overflow-x:auto;margin:0 0 1.15rem;padding:1rem;border-radius:10px;background:var(--ink-raised);border:1px solid var(--line)}
pre code{padding:0;background:none;color:var(--text-soft)}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
"""

SCRIPT = """
const label = (btn, text) => { const old = btn.textContent; btn.textContent = text; setTimeout(() => (btn.textContent = old), 1500); };
document.querySelector('[data-copy-path]').onclick = (e) => navigator.clipboard.writeText(e.currentTarget.dataset.copyPath).then(() => label(e.currentTarget, 'Copié'));
document.querySelector('[data-copy-md]').onclick = async (e) => {
  const text = await (await fetch(e.currentTarget.dataset.copyMd)).text();
  await navigator.clipboard.writeText(text);
  label(e.currentTarget, 'Copié');
};
"""


def _inline(text: str) -> str:
    out = []
    for part in INLINE_CODE.split(text):
        if len(part) > 2 and part.startswith("`") and part.endswith("`"):
            out.append(f"<code>{html.escape(part[1:-1])}</code>")
            continue
        escaped = html.escape(part)
        escaped = TIMESTAMP.sub(r"<time>\1</time>", escaped)
        escaped = BOLD.sub(r"<strong>\1</strong>", escaped)
        out.append(ITALIC.sub(r"<em>\1</em>", escaped))
    return "".join(out)


def split_frontmatter(markdown: str):
    lines = markdown.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, markdown
    for end in range(1, len(lines)):
        if lines[end].strip() == "---":
            meta = {}
            for line in lines[1:end]:
                key, sep, value = line.partition(":")
                if sep:
                    meta[key.strip()] = value.strip().strip('"')
            return meta, "\n".join(lines[end + 1:])
    return {}, markdown


def _render_body(body: str) -> str:
    blocks, paragraph, items, code = [], [], None, None

    def flush_paragraph():
        if paragraph:
            blocks.append(f"<p>{_inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    def flush_list():
        nonlocal items
        if items:
            tag, entries = items
            blocks.append(f"<{tag}>{''.join(f'<li>{_inline(e)}</li>' for e in entries)}</{tag}>")
            items = None

    for line in body.splitlines():
        if code is not None:
            if line.strip().startswith("```"):
                blocks.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
                code = None
            else:
                code.append(line)
            continue
        if line.strip().startswith("```"):
            flush_paragraph(), flush_list()
            code = []
            continue
        heading, unordered, ordered = HEADING.match(line), UNORDERED.match(line), ORDERED.match(line)
        if heading:
            flush_paragraph(), flush_list()
            level = len(heading.group(1))
            blocks.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
        elif unordered or ordered:
            flush_paragraph()
            tag, text = ("ul", unordered.group(1)) if unordered else ("ol", ordered.group(1))
            if items and items[0] != tag:
                flush_list()
            items = items or (tag, [])
            items[1].append(text)
        elif not line.strip():
            flush_paragraph(), flush_list()
        else:
            flush_list()
            paragraph.append(line.strip())
    if code is not None:
        blocks.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
    flush_paragraph(), flush_list()
    return "\n".join(blocks)


def render_page(markdown: str, *, filename: str, path: str, raw_url: str):
    """Retourne (page HTML, nonce CSP)."""
    meta, body = split_frontmatter(markdown)
    nonce = secrets.token_urlsafe(16)
    meta_html = "".join(f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in meta.items())
    rendered = _render_body(body)
    title_html, _, rest = rendered.partition("\n") if rendered.startswith("<h1>") else ("", "", rendered)
    page = f"""<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(filename)}</title>
<style nonce="{nonce}">{CSS}</style></head>
<body><main>
<p class="kicker">Transcription</p>
{title_html}
{f'<dl class="meta">{meta_html}</dl>' if meta_html else ''}
<div class="actions">
<button class="primary" data-copy-md="{html.escape(raw_url, quote=True)}">Copier le Markdown</button>
<button data-copy-path="{html.escape(path, quote=True)}">Copier le chemin</button>
</div>
{rest}
</main><script nonce="{nonce}">{SCRIPT}</script></body></html>"""
    return page, nonce
