"""Read-only visualization of support facts and Wiki provenance."""

from collections import defaultdict, deque
from itertools import zip_longest

from .knowledge import Knowledge, entity_id
from .wiki_model import WikiSnapshot

NODE_LIMIT = 36
EDGE_LIMIT = 64


def build_graph(knowledge: Knowledge, wiki: WikiSnapshot, center: str | None, hops: int, kind: str, global_view=False) -> dict:
    node_limit, edge_limit = (350, 800) if global_view and not center else (NODE_LIMIT, EDGE_LIMIT)
    nodes = {key: {"id": key, "title": title, "kind": "topic", "wiki": key in wiki.topics}
             for key, title in knowledge.names.items()}
    groups = {"support": {}, "wiki": {}}

    def add_edge(head, tail, relation, source, category):
        key = (head, tail, relation)
        edge = groups[category].setdefault(key, {
            "from": head, "to": tail, "relation": relation, "kind": category, "sources": [],
        })
        evidence = {field: source[field] for field in ("id", "document_id", "name", "location", "quote")}
        if len(edge["sources"]) < 4 and evidence not in edge["sources"]:
            edge["sources"].append(evidence)

    if kind != "wiki":
        for outgoing in knowledge.outgoing.values():
            for edge in outgoing:
                source = knowledge.chunks[edge.chunk_id]
                add_edge(edge.head, edge.tail, edge.relation, {**source, "quote": edge.quote}, "support")

        for fact in wiki.relations:
            head, tail = fact["head"], fact["tail"]
            for name in (head, tail):
                key = entity_id(name)
                nodes.setdefault(key, {"id": key, "title": name, "kind": "entity", "wiki": key in wiki.topics})
            add_edge(entity_id(head), entity_id(tail), fact["relation"], fact["source"], "support")
            groups["support"][(entity_id(head), entity_id(tail), fact["relation"])]["inferred"] = True

    for key, topic in wiki.topics.items():
        nodes.setdefault(key, {"id": key, "title": topic.title, "kind": "topic", "wiki": True})
        for source in topic.evidence.values():
            doc = source["document_id"]
            node_id = "doc-" + doc
            nodes.setdefault(node_id, {"id": node_id, "title": source["name"], "kind": "document", "document_id": doc})
            if kind != "support":
                add_edge(key, node_id, "引用", source, "wiki")

    if center and center not in nodes:
        raise LookupError("当前知识库找不到此图谱节点。")

    links = [edge for pair in zip_longest(groups["support"].values(), groups["wiki"].values())
             for edge in pair if edge is not None]
    if center:
        neighborhood = defaultdict(list)
        for edge in links:
            neighborhood[edge["from"]].append(edge["to"])
            neighborhood[edge["to"]].append(edge["from"])
        distances = {center: 0}
        pending = deque([center])
        truncated = False
        while pending:
            node = pending.popleft()
            if distances[node] == hops:
                continue
            for neighbor in neighborhood[node]:
                if neighbor not in distances:
                    if len(distances) >= node_limit:
                        truncated = True
                        continue
                    distances[neighbor] = distances[node] + 1
                    pending.append(neighbor)
        nearby = [edge for edge in links if edge["from"] in distances and edge["to"] in distances]
        nearby.sort(key=lambda edge: max(distances[edge["from"]], distances[edge["to"]]))
        selected = nearby[:edge_limit]
        node_ids = distances
        truncated |= len(nearby) > edge_limit
    else:
        node_ids = {}
        selected = []
        truncated = False
        for edge in links:
            endpoints = (edge["from"], edge["to"])
            if len(selected) == edge_limit:
                truncated = True
                break
            if len(node_ids) + sum(key not in node_ids for key in endpoints) > node_limit:
                truncated = True
                continue
            node_ids.update(dict.fromkeys(endpoints))
            selected.append(edge)

    return {"center": center, "nodes": [nodes[key] for key in node_ids], "edges": selected, "truncated": truncated}
