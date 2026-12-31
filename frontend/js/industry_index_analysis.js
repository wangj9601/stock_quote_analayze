/**
 * 行业指数分析薄代理（由 BoardIndexCore 驱动，100% 保持 board_detail.html 契约与 iia* ID）
 */
(function (global) {
    if (!global.BoardIndexCore || typeof global.BoardIndexCore.createBoardIndexController !== 'function') {
        console.error('[IndustryIndexAnalysis] 缺少依赖 BoardIndexCore');
        return;
    }
    global.IndustryIndexAnalysis = global.BoardIndexCore.createBoardIndexController({
        name: 'IndustryIndexAnalysis',
        kind: 'industry',
        prefix: 'iia',
        assetType: 'industry_index',
        catalogEndpoint: '/api/market/industry_board/list',
        bundleEndpoint: '/api/analysis/industry-index-analysis-bundle',
    });
})(typeof window !== 'undefined' ? window : globalThis);
