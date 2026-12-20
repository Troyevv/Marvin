"""Bounded Python port of Jomini 0.39.2 text::TokenReader (JOMINI-LICENSE.txt).

Only the save dialect. No script evaluation, macros, binary token guessing or
dictionary lookup. Preserve quoting, repeated keys and anonymous array items.
"""

import re

BLOCK = 128 * 1024
MAX_TOKEN = 1024 * 1024
# A scalar can contain a quote after the first character. Keep the final
# token across refills, including a split escape, operator or comment.
TOKEN = re.compile(
    rb'#[^\n]*+|"(?:[^"\\]++|\\.)*+"|@\[[^\]]*+\]|[<>=!]=?|[{}]|'
    rb'[^\s;#!<=>{}\[\]"][^\s;#!<=>{}\[\]]*+|[^\s;]',
    re.S,
)


def require(ok, code="unsupported_format"):
    if not ok:
        raise ValueError(code)


def tokens(blocks):
    tail = b""
    for chunk in blocks:
        require(b"\x00" not in chunk)
        data = tail + chunk
        tail = b""
        for match in TOKEN.finditer(data):
            token = match[0]
            if len(token) > MAX_TOKEN:
                raise ValueError("resource_limit")
            if match.end() == len(data) or token == b'"':
                tail = data[match.start() :]
                require(len(tail) <= MAX_TOKEN, "resource_limit")
                break
            if token[0] != 35:
                yield token
    if tail and not tail.startswith(b"#"):
        require(tail != b'"' and not (tail.startswith(b'"') and TOKEN.fullmatch(tail) is None))
        yield tail


class Group(list):
    def many(self, name):
        return [v for k, v in self if k == name]

    def get(self, name, default=None):
        items = self.many(name)
        require(len(items) <= 1)
        return items[0] if items else default

    def need(self, name):
        item = self.get(name)
        require(item is not None, "missing_fields")
        return item

    def at(self, path):
        item = self
        for key in path.split("/"):
            if item is None:
                return None
            require(isinstance(item, Group))
            item = item.get(key)
        return item


def parse(blocks, fields, handlers=None, *, encoding="utf-8", stop=None):
    """Compile trusted paths into a selection tree. Release each record at
    its closing brace, even when the player identity comes last in the file.
    """
    plan = {}

    def branch(root, path):
        for part in path.split("/"):
            root = root.setdefault(part.encode(), {})
        return root

    for path in fields.split():
        branch(plan, path)
    for path, (columns, consume) in (handlers or {}).items():
        node = branch(plan, path)
        node[None] = consume
        for col in columns.split():
            branch(node, col)

    def decode(raw):
        require(len(raw) <= 4096, "resource_limit")
        if raw.startswith(b'"'):
            raw = re.sub(rb"\\(.)", rb"\1", raw[1:-1], flags=re.S)
        value = raw.decode(encoding)
        require(value.isprintable() or all(ord(c) >= 32 for c in value))
        return value

    it = tokens(blocks)

    def skip(depth):
        level = 1
        for token in it:
            if token == b"{":
                level += 1
                require(depth + level <= 128, "resource_limit")
            elif token == b"}":
                level -= 1
                if not level:
                    return
        raise EOFError

    def group(tree, depth):
        require(depth <= 128, "resource_limit")
        result = Group()
        token = next(it, None)
        while token is not None and token != b"}":
            key = b""
            if token != b"{":
                require(token not in (b"=", b"==", b"!", b"[", b"]"))
                following = next(it, None)
                if following == b"{" and not depth:
                    key, token, following = token, following, None
                elif following == b"=":
                    key = token.strip(b'"')
                    token = next(it, None)
                    require(token not in (None, b"=", b"}"))
                    following = None
                else:
                    require(depth)
            else:
                following = None
            child = tree.get(key, tree.get(b"*"))
            if token == b"{":
                if child:
                    value = group(child, depth + 1)
                else:
                    skip(depth)
                    value = Group()
            elif child is not None:
                value = decode(token)
            if child is not None:
                name = decode(key)
                if None in child:
                    child[None](name, value)
                else:
                    result.append((name, value))
                    require(len(result) <= 150000, "resource_limit")
                if not depth and stop == name:
                    return result
            token = following if following is not None else next(it, None)
        if depth and token is None:
            raise EOFError
        require(depth or token is None)
        return result

    return group(plan, 0)
