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
