"""Compile traceable support relationships from original document fragments."""

from collections import defaultdict, deque
from dataclasses import dataclass
import hashlib
from itertools import islice
import json
import re
import unicodedata

RELATIONS = ("别名指向", "表示", "属于", "依赖", "升级至", "联系渠道", "响应目标")
DECLARATION = re.compile(r"(?<!\w)支持关系\s*[:：]\s*([^|｜。！？;；]{2,64})[|｜]\s*"
                         r"([^|｜。！？;；]{2,12})[|｜]\s*([^|｜。！？;；]{2,64})(?=[。！？;；]|$)")
DEFINITION = re.compile(r"(?<![\w-])([A-Z][A-Z0-9]{1,19}[-_]\d{2,})\s*(?:表示|是指)\s*"
                        r"([^，,。！？;；|｜]{2,58})(?=[，,。！？;；]|$)")
INTENTS = (
    (re.compile(r"联系渠道|哪里联系|怎么联系|哪个频道|在哪联系|通知哪里|发到哪里"), "联系渠道"),
    (re.compile(r"响应目标|多久响应|首次响应"), "响应目标"),
    (re.compile(r"升级路径|升级给|升级到|升级至|谁负责|找谁|通知哪个团队"), "升级至"),
    (re.compile(r"依赖链|依赖"), "依赖"),
    (re.compile(r"含义|表示什么|指什么"), "表示"),
)
INTERMEDIATE = {
    "联系渠道": {"别名指向", "属于", "升级至"},
    "响应目标": {"别名指向", "属于", "升级至"},
    "升级至": {"别名指向", "属于"},
    "依赖": {"别名指向", "依赖"},
    "表示": {"别名指向"},
}
MAX_HOPS = 3
COMPILER_VERSION = 1
ASCII_WORD = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_-")


def normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def compile_facts(text: str) -> str:
    facts = []
    for match in DECLARATION.finditer(text):
        left, verb, right = (part.strip() for part in match.groups())
        if verb in RELATIONS and len(left) >= 2 and len(right) >= 2 and normalize(left) != normalize(right):
            facts.append((left, verb, right, match[0]))
    for match in DEFINITION.finditer(text):
        meaning = match[2].strip()
        if len(meaning) >= 2:
            facts.append((match[1], "表示", meaning, match[0]))
    return json.dumps(list(dict.fromkeys(facts))[:16], ensure_ascii=False, separators=(",", ":"))


def entity_id(name: str) -> str:
    return hashlib.sha256(normalize(name).encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Edge:
    head: str
    relation: str
    tail: str
    chunk_id: str
    quote: str


@dataclass(frozen=True)
class Walk:
    seeds: tuple[str, ...]
    intent: str | None
    paths: tuple[tuple[Edge, ...], ...]
    truncated: bool


class Knowledge:
    def __init__(self, chunks: dict[str, dict]):
        self.chunks = chunks
        self.names: dict[str, str] = {}
        self.outgoing: dict[str, list[Edge]] = defaultdict(list)
        self.incoming: dict[str, list[Edge]] = defaultdict(list)
        self.adjacency: dict[str, dict[tuple[str, str], Edge]] = defaultdict(dict)
        for chunk in chunks.values():
            for head, relation, tail, quote in json.loads(chunk.get("knowledge") or "[]"):
                if not quote or quote not in chunk["text"]:
                    continue
                left, right = entity_id(head), entity_id(tail)
                if left == right or relation not in RELATIONS:
                    continue
                self.names.setdefault(left, head)
                self.names.setdefault(right, tail)
                edge = Edge(left, relation, right, chunk["id"], quote)
                self.outgoing[left].append(edge)
                self.incoming[right].append(edge)
                self.adjacency[left].setdefault((relation, right), edge)

    def matches(self, query: str) -> tuple[str, ...]:
        query = normalize(query)
        found = []
        for key, name in self.names.items():
            name = normalize(name)
            start = query.find(name)
            while start >= 0 and name.isascii():
                end = start + len(name)
                if (not start or query[start - 1] not in ASCII_WORD) and (
                    end == len(query) or query[end] not in ASCII_WORD
                ):
                    break
                start = query.find(name, start + 1)
            if start >= 0:
                found.append((start, -len(name), key))
        # Prefer a full entity over a shorter name within the same mention.
        selected = []
        end = -1
        for start, negative_length, key in sorted(found):
            if start >= end:
                selected.append(key)
                end = start - negative_length
        return tuple(selected[:3])

    def walk(self, query: str) -> Walk:
        seeds = self.matches(query)
        intent = next((relation for pattern, relation in INTENTS if pattern.search(query)), None)
        if not intent:
            paths = list(islice(((edge,) for seed in seeds for edge in self.adjacency.get(seed, {}).values()), 7))
            return Walk(seeds, None, tuple(paths[:6]), len(paths) > 6)
        todo = deque((seed, (), {seed}) for seed in seeds)
        paths, endings, visited = [], set(), 0
        while todo and len(paths) < 6 and visited < 128:
            node, path, seen = todo.popleft()
            for edge in self.adjacency.get(node, {}).values():
                if visited >= 128 or len(paths) >= 6:
                    break
                visited += 1
                if edge.tail in seen:
                    continue
                next_path = (*path, edge)
                ending = (path[0].head if path else node, node, edge.tail)
                if edge.relation == intent and ending not in endings:
                    paths.append(next_path)
                    endings.add(ending)
                if len(next_path) < MAX_HOPS and edge.relation in INTERMEDIATE[intent]:
                    todo.append((edge.tail, next_path, seen | {edge.tail}))
        return Walk(seeds, intent, tuple(paths), bool(todo) or visited >= 128 or len(paths) >= 6)

    def describe(self, edge: Edge) -> dict:
        chunk = self.chunks[edge.chunk_id]
        return {"from": {"id": edge.head, "title": self.names[edge.head]},
                "relation": edge.relation,
                "to": {"id": edge.tail, "title": self.names[edge.tail]},
                "source": {key: chunk[key] for key in ("id", "document_id", "name", "location", "text")}
                | {"quote": edge.quote}}

    def page(self, key: str, *, offset: int = 0, limit: int = 40) -> dict:
        if key not in self.names:
            raise LookupError("找不到有生效来源的 Wiki 主题。")
        relations = [*self.outgoing.get(key, []), *self.incoming.get(key, [])]
        candidates: dict[str, set[str]] = defaultdict(set)
        for edge in self.outgoing.get(key, []):
            if edge.relation in {"表示", "响应目标"}:
                candidates[edge.relation].add(self.names[edge.tail])
        return {"id": key, "title": self.names[key], "total": len(relations),
                "documents": len({self.chunks[edge.chunk_id]["document_id"] for edge in relations}),
                "relations": [self.describe(edge) for edge in relations[offset:offset + limit]],
                "alternatives": {kind: sorted(targets) for kind, targets in candidates.items() if len(targets) > 1}}

    def pages(self, query: str, offset: int, limit: int) -> dict:
        term = normalize(query)
        matches = sorted((key for key, name in self.names.items() if term in normalize(name)),
                         key=lambda key: (normalize(self.names[key]), key))
        return {"topics": [{"id": key, "title": self.names[key],
                            "relations": len(self.outgoing.get(key, [])) + len(self.incoming.get(key, []))}
                           for key in matches[offset:offset + limit]],
                "total": len(matches), "more": offset + limit < len(matches)}
