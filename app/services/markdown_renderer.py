import re
import bleach
import markdown as md
from markdown.inlinepatterns import SimpleTagInlineProcessor
from markupsafe import Markup

ALLOWED_TAGS = bleach.sanitizer.ALLOWED_TAGS.union({
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "code", "br", "hr",
    "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption",
    "colgroup", "col", "span", "del", "s", "blockquote", "details", "summary", "img",
    "div"
})

ALLOWED_ATTRIBUTES = {
    **bleach.sanitizer.ALLOWED_ATTRIBUTES,
    "img": ["src", "alt", "title", "class", "loading", "width", "height"],
    "a": ["href", "title", "target", "rel"],
    "th": ["scope", "colspan", "rowspan", "align"],
    "td": ["colspan", "rowspan", "align"],
    "ol": ["start", "type"],
    "li": ["class", "value"],
    "col": ["span"],
    "code": ["class"],
    "span": ["class"],
    "blockquote": ["class"],
    "p": ["class"],
    "details": ["class", "open"],
    "summary": ["class"],
    "div": ["class", "id"],
}

CALLOUT_REGEX = re.compile(
    r'>\s*\[\!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\][ \t]*\n((?:>.*(?:\n|$))*)',
    re.IGNORECASE
)


class StrikethroughExtension(md.Extension):
    """Adds ~~strikethrough~~ support rendered as <del>."""

    def extendMarkdown(self, md_instance: md.Markdown) -> None:
        pattern = r'(~~)(.*?)(~~)'
        md_instance.inlinePatterns.register(
            SimpleTagInlineProcessor(pattern, 'del'), 'strikethrough', 175
        )


def preconvert_callouts(text: str) -> str:
    """Converts multi-line GitHub-style callout blockquotes before markdown parsing."""
    def replace_callout(match: re.Match) -> str:
        c_type = match.group(1).lower()
        c_title = match.group(1).upper()
        clean_lines = [
            line[2:] if line.startswith("> ") else line[1:] if line.startswith(">") else line
            for line in match.group(2).splitlines()
        ]
        body = "\n".join(clean_lines)
        return (
            f'<blockquote class="callout callout-{c_type}" markdown="1">\n'
            f'<p class="callout-title callout-title-{c_type}">{c_title}</p>\n\n'
            f'{body}\n</blockquote>\n'
        )

    return CALLOUT_REGEX.sub(replace_callout, text)


_FENCE_OPEN_RE = re.compile(r'^[ ]{0,3}(`{3,}|~{3,})')


def _strip_blockquote_prefix(line: str) -> str:
    stripped = line.lstrip(' ')
    if len(line) - len(stripped) <= 3 and stripped.startswith('>'):
        rest = stripped[1:]
        return rest[1:] if rest.startswith(' ') else rest
    return line


def _is_blockquote_line(line: str) -> bool:
    stripped = line.lstrip(' ')
    return len(line) - len(stripped) <= 3 and stripped.startswith('>')


def _contains_fenced_code(lines: list[str]) -> bool:
    return any(_FENCE_OPEN_RE.match(line) for line in lines)


def preconvert_blockquote_fences(text: str) -> str:
    """Wrap blockquotes containing fenced code blocks in <blockquote markdown="1">.

    Python-Markdown's fenced_code preprocessor runs before BlockQuoteProcessor,
    so ``` fences inside `>` blockquotes are otherwise left as plain paragraphs.
    """
    lines = text.splitlines()
    out: list[str] = []
    i = 0
    fence_char: str | None = None
    fence_len = 0

    while i < len(lines):
        line = lines[i]
        if fence_char is not None:
            out.append(line)
            close_match = _FENCE_OPEN_RE.match(line)
            if (
                close_match
                and close_match.group(1)[0] == fence_char
                and len(close_match.group(1)) >= fence_len
                and line.strip() == close_match.group(1)
            ):
                fence_char = None
                fence_len = 0
            i += 1
            continue

        open_match = _FENCE_OPEN_RE.match(line)
        if open_match:
            fence_char = open_match.group(1)[0]
            fence_len = len(open_match.group(1))
            out.append(line)
            i += 1
            continue

        if _is_blockquote_line(line):
            block_lines: list[str] = []
            while i < len(lines) and _is_blockquote_line(lines[i]):
                block_lines.append(lines[i])
                i += 1
            inner_lines = [_strip_blockquote_prefix(bl) for bl in block_lines]
            if _contains_fenced_code(inner_lines):
                inner_text = preconvert_blockquote_fences("\n".join(inner_lines))
                out.append('<blockquote markdown="1">')
                out.append(inner_text)
                out.append('</blockquote>')
            else:
                out.extend(block_lines)
            continue

        out.append(line)
        i += 1

    result = "\n".join(out)
    if text.endswith("\n"):
        result += "\n"
    return result


def ensure_details_markdown(text: str) -> str:
    """Ensures <details> blocks enable markdown parsing inside HTML."""
    return re.sub(
        r'<details(?![^>]*\bmarkdown=)([^>]*)>',
        r'<details markdown="1"\1>',
        text,
        flags=re.IGNORECASE
    )


def convert_callouts(html: str) -> str:
    """Fallback conversion for single-line callouts emitted inside blockquotes."""
    html = re.sub(
        r'<blockquote>\s*<p>\s*\[\!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*</p>',
        lambda m: (
            f'<blockquote class="callout callout-{m.group(1).lower()}">'
            f'<p class="callout-title callout-title-{m.group(1).lower()}">{m.group(1).upper()}</p>'
        ),
        html,
        flags=re.IGNORECASE
    )
    return re.sub(
        r'<blockquote>\s*<p>\s*\[\!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*(?:<br\s*/?>)?',
        lambda m: (
            f'<blockquote class="callout callout-{m.group(1).lower()}">'
            f'<p class="callout-title callout-title-{m.group(1).lower()}">{m.group(1).upper()}</p><p>'
        ),
        html,
        flags=re.IGNORECASE
    )


def convert_task_lists(html: str) -> str:
    """Styles markdown task list items cleanly."""
    html = re.sub(
        r'<li>\s*\[x\]\s*',
        r'<li class="task-list-item task-list-item-checked"><span class="task-list-icon task-list-icon-checked"></span>',
        html,
        flags=re.IGNORECASE
    )
    return re.sub(
        r'<li>\s*\[ \]\s*',
        r'<li class="task-list-item task-list-item-unchecked"><span class="task-list-icon task-list-icon-unchecked"></span>',
        html,
        flags=re.IGNORECASE
    )


def preserve_table_alignment(html: str) -> str:
    """Keep only safe, supported table alignment values through sanitization."""
    return re.sub(
        r'(<(?:th|td)\b[^>]*?)\sstyle=["\']text-align:\s*(left|center|right);?["\']',
        r'\1 align="\2"',
        html,
        flags=re.IGNORECASE,
    )


def render_markdown(value: str) -> Markup:
    """Converts markdown source (with callouts and details blocks) to sanitized HTML."""
    if value is None:
        raise ValueError("Markdown source cannot be None.")

    text = preconvert_callouts(value)
    text = preconvert_blockquote_fences(text)
    text = ensure_details_markdown(text)
    html = md.markdown(
        text,
        extensions=["extra", "nl2br", "fenced_code", "md_in_html", StrikethroughExtension()]
    )
    html = convert_callouts(html)
    html = convert_task_lists(html)
    html = preserve_table_alignment(html)
    cleaned = bleach.clean(html, tags=ALLOWED_TAGS, attributes=ALLOWED_ATTRIBUTES)
    return Markup(cleaned)
