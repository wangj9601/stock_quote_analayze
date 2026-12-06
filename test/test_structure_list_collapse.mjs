import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { collapseStructureItems } = require("../frontend/js/structure_list.js");

const shenliPullback = {
  code: "603819",
  name: "神力股份",
  idea_key: "trend_pullback",
  idea_name: "主升回踩",
  action: "buy",
  signal_label: "主升确认",
  summary: "主升回踩；主升确认；choch_bullish",
  buy_zone: { low: 13.57, high: 15.87 },
};

const shenliWeekly = {
  code: "603819",
  name: "神力股份",
  idea_key: "weekly_hold",
  idea_name: "周线承接",
  action: "buy",
  signal_label: "主升确认",
  summary: "周线承接；主升确认；choch_bullish",
  buy_zone: { low: 13.57, high: 15.87 },
};

const collapsed = collapseStructureItems([shenliPullback, shenliWeekly, { code: "600663", idea_name: "轮动修复", action: "watch", summary: "轮动修复；左侧潜伏" }]);
assert.equal(collapsed.length, 2);
assert.equal(collapsed[0].code, "603819");
assert.equal(collapsed[0].idea_name, "主升回踩、周线承接");
assert.equal(collapsed[0].summary, "主升回踩、周线承接；主升确认；choch_bullish");
assert.equal(collapsed[0].action, "buy");

const mixed = collapseStructureItems([
  {
    code: "600663",
    idea_key: "rotation_repair",
    idea_name: "轮动修复",
    action: "watch",
    summary: "轮动修复；左侧潜伏；choch_bullish；left_ambush",
    buy_zone: { low: 8.71, high: 9.32 },
  },
  {
    code: "600663",
    idea_key: "weekly_hold",
    idea_name: "周线承接",
    action: "buy",
    summary: "周线承接；左侧潜伏；choch_bullish",
    buy_zone: { low: 8.71, high: 9.32 },
  },
]);
assert.equal(mixed.length, 1);
assert.equal(mixed[0].action, "buy");
assert.equal(mixed[0].idea_name, "轮动修复、周线承接");
assert.equal(mixed[0].summary, "轮动修复、周线承接；左侧潜伏；choch_bullish");

const zoned = collapseStructureItems([
  { code: "002724", idea_key: "structure_turn", idea_name: "结构转折", action: "watch", summary: "结构转折；主升确认", buy_zone: { low: 7.84, high: 10.19 } },
  { code: "002724", idea_key: "trend_pullback", idea_name: "主升回踩", action: "watch", summary: "主升回踩；主升确认", buy_zone: null },
]);
assert.equal(zoned[0].idea_key, "structure_turn");
assert.equal(zoned[0].summary, "结构转折、主升回踩；主升确认");
assert.equal(zoned[0].buy_zone.low, 7.84);
