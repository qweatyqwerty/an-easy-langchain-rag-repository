"""Bounded local GraphRAG. Edges are retrieval hints, never answer text."""
from collections import defaultdict, deque

from .knowledge import entity_id, match_entities
from .retrieval import identifiers, query_tokens
from .wiki_model import fingerprint


class GraphRecall:
    def __init__(self, index, wiki):
        self.graph = graph = index.knowledge
        chunks = index.chunks
        self.names = dict(graph.names)
        self.links = defaultdict(list)
        self.sources = defaultdict(list)
        for group in graph.outgoing.values():
            for edge in group:
                self.links[edge.head].append((edge.tail, edge.chunk_id, edge.relation))
        if wiki:
            for fact in wiki.relations:
                src = fact["source"]
                if src["id"] not in chunks or src["quote"] not in chunks[src["id"]]["text"]:
                    continue
                a, b = entity_id(fact["head"]), entity_id(fact["tail"])
                self.names.update({a: fact["head"], b: fact["tail"]})
                self.links[a].append((b, src["id"], fact["relation"]))
            for key, topic in wiki.topics.items():
                for src in topic.evidence.values():
                    if src["id"] in chunks and src["quote"] in chunks[src["id"]]["text"]:
                        self.names[key] = topic.title
                        self.sources[key].append((src["id"], src["quote"]))
        self.chunks = chunks
        self.version = fingerprint([self.sources, self.links])

    def __call__(self, query):
        # Do not bring in other product codes through shared documentation.
        codes = identifiers(query)
        seeds = match_entities(query, self.names)
        terms = query_tokens(query)
        queue = deque((s, [self.names[s]]) for s in seeds)
        seen = set(seeds)
        hits = {}

        def add(cid, channel, path, quote):
            if codes and not codes.intersection(identifiers(self.chunks[cid]["text"])):
                return
            row = hits.setdefault(cid, {"id": cid, "channels": [], "path": path, "score": 0})
            if channel not in row["channels"]:
                row["channels"].append(channel)
            score = len(terms & query_tokens(quote)) + 1 / len(path)
            if score > row["score"]:
                row.update(score=score, path=path)

        walk = self.graph.walk(query)
        if walk.intent and walk.paths:
            for edges in walk.paths[:2]:
                path = [self.names[edges[0].head]]
                for edge in edges:
                    path = path + [edge.relation, self.names[edge.tail]]
                    add(edge.chunk_id, "graph", path, edge.quote)
                for cid, quote in self.sources.get(edges[-1].tail, [])[:2]:
                    add(cid, "wiki", path, quote)
            return list(hits.values())[:4]
        if walk.intent and not walk.paths and walk.seeds and walk.intent != "依赖":
            return []
        while queue:
            node, path = queue.popleft()
            for cid, quote in self.sources.get(node, [])[:12]:
                add(cid, "wiki", path, quote)
            if len(path) >= 5:
                continue
            for target, cid, relation in self.links.get(node, [])[:8]:
                if target in seen or len(seen) >= 32:
                    continue
                seen.add(target)
                route = path + [relation, self.names[target]]
                add(cid, "graph", route, self.chunks[cid]["text"])
                queue.append((target, route))
        ranked = sorted(hits.values(), key=lambda h: -h["score"])
        # Reserve one place for a cross-document Wiki citation reached via edges.
        linked = next((h for h in ranked if "wiki" in h["channels"] and len(h["path"]) > 1), None)
        if linked:
            ranked.remove(linked)
            ranked.insert(1, linked)
        return ranked[:3]
