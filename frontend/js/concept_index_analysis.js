/**
 * 概念指数分析薄代理（由 BoardIndexCore 驱动，100% 保持 board_detail.html 契约与 cia* ID）
 */
(function (global) {
    if (!global.BoardIndexCore || typeof global.BoardIndexCore.createBoardIndexController !== 'function') {
        console.error('[ConceptIndexAnalysis] 缺少依赖 BoardIndexCore');
        return;
    }
    global.ConceptIndexAnalysis = global.BoardIndexCore.createBoardIndexController({
        name: 'ConceptIndexAnalysis',
        kind: 'concept',
        prefix: 'cia',
        assetType: 'concept_index',
        catalogEndpoint: '/api/market/concept_board/list',
        bundleEndpoint: '/api/analysis/concept-index-analysis-bundle',
    });
})(typeof window !== 'undefined' ? window : globalThis);
