"""人工答案键驱动检索回放；报告不保存查询正文，不调整检索权重。"""
import hashlib
import math


def _rank_metrics(ranked_sources: list[str], expected: set[str]) -> tuple[float, float]:
    """Compute Reciprocal Rank (RR) and NDCG@K for binary relevance."""
    if not expected:
        return 0.0, 0.0
    rr = 0.0
    dcg = 0.0
    seen = set()
    for idx, src in enumerate(ranked_sources, start=1):
        if src in seen or not src:
            continue
        seen.add(src)
        if src in expected:
            if rr == 0.0:
                rr = 1.0 / idx
            dcg += 1.0 / math.log2(idx + 1)
    ideal_hits = min(len(expected), len(ranked_sources))
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, ideal_hits + 1)) or 1.0
    return rr, dcg / idcg


def evaluate(platform, actor, workspace_id, cases, limit=10):
    reports = []
    for case in cases:
        result = platform.lookup(actor, workspace_id, case['query'], case.get('mode', 'hybrid'), limit)
        ranked = [i['source'].get('source_id') or i['source'].get('path') or '' for i in result.get('items', [])]
        found = {s for s in ranked if s}
        expected = set(case['expected_sources'])
        hits = len(expected & found)
        mrr, ndcg = _rank_metrics(ranked, expected)
        reports.append({'query_hash': hashlib.sha256(case['query'].encode()).hexdigest(),
            'expected_count': len(expected), 'retrieved_count': len(found), 'hits': hits,
            'recall': hits / len(expected), 'precision': hits / max(1, len(found)),
            'mrr': round(mrr, 4), 'ndcg': round(ndcg, 4),
            'state': result['state'], 'reranking': result.get('reranking'),
            'vector_enabled': result.get('vector_enabled', False)})
    n = max(1, len(reports))
    return {'cases': reports, 'mean_recall': sum(r['recall'] for r in reports) / n,
            'mean_precision': sum(r['precision'] for r in reports) / n,
            'mean_mrr': round(sum(r['mrr'] for r in reports) / n, 4),
            'mean_ndcg': round(sum(r['ndcg'] for r in reports) / n, 4),
            'answer_source': 'user_supplied', 'automatic_tuning': False}
