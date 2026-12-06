/**
 * 结构资金「全部思路」按股票合并。
 * 单条思路的清单不在这里改；筛选某一思路时仍用该思路自己的行。
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.StructureList = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  function hasZone(row) {
    const zone = row && row.buy_zone;
    return !!(zone && zone.low != null && zone.low !== "");
  }

  function rank(row) {
    const action = row && row.action === "buy" ? 0 : row && row.action === "watch" ? 1 : 2;
    return action * 2 + (hasZone(row) ? 0 : 1);
  }

  function mergeGroup(rows) {
    if (rows.length === 1) return rows[0];
    const ranked = rows.slice().sort(function (a, b) {
      return rank(a) - rank(b);
    });
    const primary = Object.assign({}, ranked[0]);
    const names = [];
    const keys = [];
    rows.forEach(function (row) {
      const name = row.idea_name || "";
      if (name && names.indexOf(name) < 0) names.push(name);
      const key = row.idea_key || "";
      if (key && keys.indexOf(key) < 0) keys.push(key);
    });
    primary.idea_name = names.join("、");
    primary.idea_keys = keys;
    const lead = String(ranked[0].idea_name || "");
    let tail = String(ranked[0].summary || "");
    if (lead && tail.indexOf(lead) === 0) {
      tail = tail.slice(lead.length).replace(/^；/, "");
    }
    primary.summary = tail ? primary.idea_name + "；" + tail : primary.idea_name;
    return primary;
  }

  function collapseStructureItems(items) {
    const order = [];
    const groups = new Map();
    (items || []).forEach(function (it) {
      const code = String((it && it.code) || "");
      if (!groups.has(code)) {
        groups.set(code, []);
        order.push(code);
      }
      groups.get(code).push(it);
    });
    return order.map(function (code) {
      return mergeGroup(groups.get(code));
    });
  }

  return { collapseStructureItems: collapseStructureItems };
});
