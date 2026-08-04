import re

_PUNCTUATION_PATTERN = re.compile(r'[^\w\s]')
_WHITESPACE_PATTERN = re.compile(r'\s+')


def normalize_text(text: str) -> str:
    """规范化题目文本，用于精确匹配去重：小写、去标点、合并空白"""
    if not text:
        return ""
    text = text.lower().strip()
    text = _PUNCTUATION_PATTERN.sub('', text)
    text = _WHITESPACE_PATTERN.sub(' ', text)
    return text
